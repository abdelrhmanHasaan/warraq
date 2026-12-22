'use strict';
const $ = (s, r = document) => r.querySelector(s);
const $$ = (s, r = document) => Array.from(r.querySelectorAll(s));
const api = (p, o) => fetch(p, o).then(r => r.json());
const esc = s => (s || '').replace(/[&<>"]/g, c => ({ '&': '&amp;', '<': '&lt;', '>': '&gt;', '"': '&quot;' }[c]));
const ar = n => (n === null || n === undefined) ? '—' : Number(n).toLocaleString('ar-EG');
const fa = n => (n === null || n === undefined) ? '—' : Number(n).toLocaleString('fa-AF');

const state = {
  docs: [], stats: {}, polling: null,
  viewer: { docId: null, page: 1, pages: 1, zoom: 1, lines: [], mark: [], title: '' }
};

/* ------------------------------------------------------------------ chrome */
async function loadStats() {
  const s = await api('/api/stats');
  state.stats = s;
  const chip = (label, value) => `<span class="chip">${label} <b>${value}</b></span>`;
  $('#stats').innerHTML = [
    chip('مستندات', ar(s.documents)),
    chip('صفحات', ar(s.pages)),
    chip('أسطر', ar(s.lines)),
    chip('كلمات', ar(s.tokens)),
    chip('ثقة القراءة', (s.mean_ocr_conf || 0) + '%')
  ].join('');
  $('#footStats').textContent =
    `${s.documents} مستندًا · ${s.pages} صفحة · ${s.lines} سطرًا · ${s.tokens} كلمة · ${s.ocr_pages} صفحة بالتصوير الضوئي · ${s.native_pages} بطبقة نص · محرك ${s.ocr_engine || ''}`;
}

async function loadDocs() {
  const d = await api('/api/docs');
  state.docs = d.documents || [];
  $('#docCount').textContent = ar(state.docs.length);
  $('#docsEmpty').classList.toggle('hidden', state.docs.length > 0);
  const ul = $('#docs');
  ul.innerHTML = state.docs.map(doc => {
    const warn = (doc.warnings || []).length ? `<span class="warn">${ar(doc.warnings.length)} ملاحظة</span>` : '';
    const conf = doc.ocr_pages ? `${doc.mean_conf}%` : 'طبقة نص';
    return `<li class="doc" data-id="${doc.id}">
      <div class="t">${esc(doc.title || doc.name)}</div>
      <div class="m"><span>${ar(doc.pages)} صفحة</span><span>${conf}</span>
        <span>${doc.ocr_pages} OCR</span>${warn}</div>
      <div class="detail hidden"></div>
    </li>`;
  }).join('');
  $$('.doc').forEach(el => el.addEventListener('click', () => toggleDoc(el)));
}

function toggleDoc(el) {
  const id = Number(el.dataset.id);
  const doc = state.docs.find(d => d.id === id);
  const box = $('.detail', el);
  if (!box.classList.contains('hidden')) { box.classList.add('hidden'); return; }
  const pages = (doc.page_reports || []).map(p =>
    `<div class="m"><span>ص${p.page_no}</span><span>${p.method}</span><span>${p.conf}%</span>
      <span>${p.lines} سطر</span><span>${p.ms}ms</span></div>
     ${p.note ? `<div class="m warn">${esc(p.note)}</div>` : ''}`).join('');
  const warns = (doc.warnings || []).map(w => `<div class="m warn">${esc(w)}</div>`).join('');
  const layer = doc.layer ? `<div class="m">طبقة النص: تطابق ${(doc.layer.agreement * 100).toFixed(0)}% ·
      ${doc.layer.trusted ? 'مقبولة' : 'مرفوضة → OCR'}</div>` : '';
  box.innerHTML = layer + warns + pages +
    `<button class="ghost" style="margin-top:8px" data-open="${doc.id}">افتح الصفحة الأولى</button>`;
  box.classList.remove('hidden');
  const b = $(`[data-open="${doc.id}"]`, box);
  if (b) b.addEventListener('click', e => { e.stopPropagation(); openViewer(doc.id, 1, []); });
}

/* ------------------------------------------------------------------- jobs */
function renderJobs(snap) {
  const items = [];
  if (snap.active) items.push(snap.active);
  (snap.recent || []).forEach(j => { if (!snap.active || j.id !== snap.active.id) items.push(j); });
  const seen = new Set();
  $('#jobs').innerHTML = items.filter(j => (seen.has(j.id) ? false : seen.add(j.id))).slice(0, 5).map(j => {
    const total = j.pages_total || 0, done = j.pages_done || 0;
    const pct = total ? Math.round(done / total * 100) : (j.status === 'done' ? 100 : 12);
    const label = j.status === 'running' ? (j.stage || 'يعمل') :
      j.status === 'queued' ? 'في الانتظار' :
        j.status === 'indexed' || j.status === 'done' ? 'تم' :
          j.status === 'duplicate' ? 'مكرر' : j.status;
    const extra = j.status === 'running' && total ? ` · ص ${done}/${total}` : '';
    return `<div class="job ${j.status}">
      <div class="row"><span class="nm">${esc(j.name)}</span><span class="st">${esc(label)}${extra}</span></div>
      <div class="bar"><i style="width:${pct}%"></i></div></div>`;
  }).join('');
}

async function poll() {
  const snap = await api('/api/jobs');
  renderJobs(snap);
  const busy = snap.active || (snap.recent || []).some(j => j.status === 'queued');
  if (busy) {
    clearTimeout(state.polling);
    state.polling = setTimeout(poll, 600);
  } else {
    clearTimeout(state.polling);
    state.polling = null;
    await Promise.all([loadStats(), loadDocs()]);
  }
}
function kickPoll() { if (!state.polling) { state.polling = setTimeout(poll, 400); } }

/* ----------------------------------------------------------------- upload */
async function upload(files) {
  for (const f of files) {
    await fetch('/api/upload?name=' + encodeURIComponent(f.name), { method: 'POST', body: f });
  }
  kickPoll();
}
const drop = $('#drop'), fileInput = $('#file');
drop.addEventListener('click', () => fileInput.click());
fileInput.addEventListener('change', () => { upload(fileInput.files); fileInput.value = ''; });
['dragenter', 'dragover'].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.add('over');
}));
['dragleave', 'drop'].forEach(ev => drop.addEventListener(ev, e => {
  e.preventDefault(); drop.classList.remove('over');
}));
drop.addEventListener('drop', e => { if (e.dataTransfer.files.length) upload(e.dataTransfer.files); });
$('#rescan').addEventListener('click', async () => {
  const r = await api('/api/ingest', { method: 'POST' });
  if (r.queued !== undefined) kickPoll();
});

/* ------------------------------------------------------------------ tabs */
$$('.tab').forEach(t => t.addEventListener('click', () => {
  $$('.tab').forEach(x => x.classList.toggle('active', x === t));
  $('#pane-ask').classList.toggle('hidden', t.dataset.tab !== 'ask');
  $('#pane-search').classList.toggle('hidden', t.dataset.tab !== 'search');
  (t.dataset.tab === 'ask' ? $('#askInput') : $('#searchInput')).focus();
}));

/* -------------------------------------------------------------------- ask */
const SUGGEST = ['ما مدة عقد الصيانة؟', 'من هو المورد المعتمد للورق؟',
  'ما هو تشخيص المريض؟', 'كم يوم إجازة سنوية للموظف؟'];
$('#suggest').innerHTML = SUGGEST.map(q => `<button data-q="${esc(q)}">${esc(q)}</button>`).join('');
$$('#suggest button').forEach(b => b.addEventListener('click', () => {
  $('#askInput').value = b.dataset.q; $('#askForm').dispatchEvent(new Event('submit'));
}));

$('#askForm').addEventListener('submit', async e => {
  e.preventDefault();
  const q = $('#askInput').value.trim();
  if (!q) return;
  $('#answer').innerHTML = `<div class="card"><span class="badge">أبحث…</span></div>`;
  const res = await api('/api/ask', {
    method: 'POST', headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ question: q })
  });
  renderAnswer(res);
});

function confLabel(c) { return c === 'high' ? 'ثقة عالية' : c === 'medium' ? 'ثقة متوسطة' : 'ثقة منخفضة'; }

function citeHtml(c, i, supports) {
  const where = `${esc(c.title || c.doc)} · صفحة ${ar(c.page)} · سطر ${c.lines.map(l => ar(l.line_no)).join('، ')}`;
  return `<div class="cite ${supports ? 'supports' : ''}" data-doc="${c.doc_id}" data-page="${c.page}"
      data-lines="${c.lines.map(l => l.line_no).join(',')}" data-supports="${supports ? 1 : 0}">
      <span class="n">${i + 1}</span>
      <div style="flex:1"><div class="txt">${esc(c.text).slice(0, 260)}</div>
        <div class="where">${where} · تطابق ${(c.coverage * 100).toFixed(0)}%</div></div>
    </div>`;
}

function renderAnswer(res) {
  const box = $('#answer');
  if (res.error) { box.innerHTML = `<div class="card refused"><span class="badge no">خطأ</span><p>${esc(res.error)}</p></div>`; return; }
  if (res.answered) {
    const cites = (res.citations || []).map((c, i) => citeHtml(c, i, c.supports)).join('');
    box.innerHTML = `<div class="card answered">
      <span class="badge ok">إجابة مسندة · ${confLabel(res.confidence)}</span>
      <div class="quote">${esc(res.answer)}</div>
      <div class="meta"><span>${esc(res.title || res.doc)}</span><span>صفحة ${ar(res.page)}</span>
        <span>أسطر ${res.lines.map(ar).join('، ')}</span><span>تطابق ${(res.coverage * 100).toFixed(0)}%</span></div>
      <div class="cites">${cites}</div></div>`;
  } else {
    const miss = (res.missing || []).map(t => `<span>${esc(t)}</span>`).join('');
    const near = res.best ? `<div class="cite" data-doc="${res.passages && res.passages[0] ? res.passages[0].doc_id : ''}"
        data-page="${res.best.page}" data-lines="${res.passages && res.passages[0] ? res.passages[0].lines.map(l => l.line_no).join(',') : ''}">
        <span class="n">؟</span><div style="flex:1">
        <div class="txt">${esc(res.best.text).slice(0, 240)}</div>
        <div class="where">أقرب مقطع · ${esc(res.best.title || res.best.doc)} · صفحة ${ar(res.best.page)} ·
          تطابق ${(res.best.coverage * 100).toFixed(0)}% — لا يسند إجابة</div></div></div>` : '';
    box.innerHTML = `<div class="card refused">
      <span class="badge no">امتناع · الدليل غير كافٍ</span>
      <div class="quote">${esc(res.message || 'لا أستطيع الإجابة بثقة.')}</div>
      <div class="meta"><span>السبب: ${esc(res.reason || '')}</span>
        <span>كلمات السؤال: ${(res.terms || []).length}</span></div>
      ${miss ? `<div class="missing">${miss}</div>
        <div class="meta" style="margin-top:10px">الكلمات التي لم أجد لها سندًا في المكتبة</div>` : ''}
      ${near}</div>`;
  }
  wireCites(box);
}

function wireCites(box) {
  $$('.cite', box).forEach(el => el.addEventListener('click', () => {
    const docId = Number(el.dataset.doc), page = Number(el.dataset.page);
    const lines = (el.dataset.lines || '').split(',').filter(Boolean).map(Number);
    if (docId) openViewer(docId, page, lines, el.dataset.supports === '1');
  }));
}

/* ----------------------------------------------------------------- search */
$('#searchForm').addEventListener('submit', async e => {
  e.preventDefault();
  const q = $('#searchInput').value.trim();
  if (!q) return;
  $('#results').innerHTML = `<div class="hit"><span class="where">أبحث…</span></div>`;
  const res = await api('/api/search?q=' + encodeURIComponent(q) + '&limit=25');
  renderResults(res);
});

function markTerms(text, terms) {
  let out = esc(text);
  terms.filter(t => t.length > 2).forEach(t => {
    try {
      const re = new RegExp('(' + t.replace(/[.*+?^${}()|[\]\\]/g, '\\$&') + ')', 'g');
      out = out.replace(re, '<mark>$1</mark>');
    } catch (e) { }
  });
  return out;
}

function renderResults(res) {
  const box = $('#results');
  if (!res.hits || !res.hits.length) {
    box.innerHTML = `<div class="card"><span class="badge warn">لا نتائج</span>
      <p class="hint">لم أجد هذه الكلمات في الفهرس. جرّب صيغة أخرى أو بدون همزات.</p></div>`;
    return;
  }
  box.innerHTML = res.hits.map(h => `<div class="hit" data-doc="${h.doc_id}" data-page="${h.page}" data-line="${h.line_no}">
      <div class="txt">${markTerms(h.text, res.terms)}</div>
      <div class="where"><span>${esc(h.title || h.doc)}</span><span>صفحة ${ar(h.page)}</span>
        <span>سطر ${ar(h.line_no)}</span><span>ثقة ${h.conf}%</span></div>
    </div>`).join('');
  $$('.hit', box).forEach(el => el.addEventListener('click', () =>
    openViewer(Number(el.dataset.doc), Number(el.dataset.page), [Number(el.dataset.line)])));
}

/* ----------------------------------------------------------------- viewer */
async function openViewer(docId, page, lines, passage) {
  const doc = state.docs.find(d => d.id === docId);
  const v = state.viewer;
  v.docId = docId; v.page = page; v.pages = doc ? doc.pages : 1; v.mark = lines || [];
  v.passage = !!passage;
  v.title = doc ? (doc.title || doc.name) : '';
  $('#viewerTitle').textContent = v.title;
  $('#viewer').hidden = false;
  await renderPage();
}

async function renderPage() {
  const v = state.viewer;
  if (!v.docId) return;
  $('#pageLabel').textContent = `صفحة ${ar(v.page)} / ${ar(v.pages)}`;
  const img = $('#pageImg');
  img.src = `/api/page/${v.docId}/${v.page}.png?scale=${(1.4 * v.zoom).toFixed(2)}`;
  const data = await api(`/api/page/${v.docId}/${v.page}/lines`);
  v.lines = data.lines || [];
  await new Promise(r => { if (img.complete) r(); else img.onload = r; });
  layoutOverlay();
  renderSide();
  const first = $('.hl.passage') || $('.hl');
  if (first) first.scrollIntoView({ block: 'center', behavior: 'smooth' });
}

function layoutOverlay() {
  const img = $('#pageImg'), wrap = $('#pageWrap'), ov = $('#overlay'), v = state.viewer;
  const ir = img.getBoundingClientRect(), wr = wrap.getBoundingClientRect();
  ov.style.left = (ir.left - wr.left + wrap.scrollLeft) + 'px';
  ov.style.top = (ir.top - wr.top + wrap.scrollTop) + 'px';
  ov.style.width = ir.width + 'px';
  ov.style.height = ir.height + 'px';
  ov.innerHTML = v.lines.filter(l => v.mark.includes(l.line_no)).map(l => {
    const [x0, y0, x1, y1] = l.bbox;
    const cls = v.passage ? 'hl passage' : 'hl';
    return `<div class="${cls}" style="left:${x0 * 100}%;top:${y0 * 100}%;
      width:${(x1 - x0) * 100}%;height:${(y1 - y0) * 100}%"></div>`;
  }).join('');
}

function renderSide() {
  const v = state.viewer;
  const on = new Set(v.mark);
  $('#viewerSide').innerHTML = `<h3>أسطر الصفحة المقروءة (${v.lines.length})</h3>` +
    v.lines.map(l => `<div class="vline ${on.has(l.line_no) ? 'on' : ''}">
      <span class="ln">${l.line_no}</span>${esc(l.text)}</div>`).join('');
}

$('#closeViewer').addEventListener('click', () => { $('#viewer').hidden = true; });
$('#zoomIn').addEventListener('click', () => { state.viewer.zoom = Math.min(2.6, state.viewer.zoom + 0.25); zoomLabel(); renderPage(); });
$('#zoomOut').addEventListener('click', () => { state.viewer.zoom = Math.max(0.5, state.viewer.zoom - 0.25); zoomLabel(); renderPage(); });
$('#prevPage').addEventListener('click', () => { if (state.viewer.page > 1) { state.viewer.page--; state.viewer.mark = []; renderPage(); } });
$('#nextPage').addEventListener('click', () => { if (state.viewer.page < state.viewer.pages) { state.viewer.page++; state.viewer.mark = []; renderPage(); } });
function zoomLabel() { $('#zoomLabel').textContent = Math.round(state.viewer.zoom * 100) + '%'; }
window.addEventListener('resize', () => { if (!$('#viewer').hidden) layoutOverlay(); });
document.addEventListener('keydown', e => {
  if (e.key === 'Escape') $('#viewer').hidden = true;
  if (e.key === '/' && document.activeElement.tagName !== 'INPUT') { e.preventDefault(); $('#askInput').focus(); }
});

/* ------------------------------------------------------------------- boot */
(async function boot() {
  await Promise.all([loadStats(), loadDocs()]);
  poll();
  const h = await api('/api/stats');
  if (h.documents === 0) { $('#rescan').click(); }
  // deep link: /?doc=3&page=2&lines=4,5 opens the viewer on that passage
  const q = new URLSearchParams(location.search);
  const doc = Number(q.get('doc')), page = Number(q.get('page'));
  if (doc && page) {
    const lines = (q.get('lines') || '').split(',').filter(Boolean).map(Number);
    openViewer(doc, page, lines, q.get('passage') !== '0');
  }
})();
