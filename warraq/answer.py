# -*- coding: utf-8 -*-
"""Extractive answering with citations, and the refusal that goes with it.

No language model runs here. The answer is a short window of lines the index
found, quoted with its document, page and line numbers. When those lines do not
carry the question's words, the system refuses: that refusal is part of the
product, because a confident answer built on the wrong passage is worse than
saying nothing.
"""
import math

from .normalize import content_terms, normalize, words, variants

MIN_COVERAGE = 0.60        # share of the question's weight the window must carry
GATE_COVERAGE = 0.85       # ... or this much when the rarest word is missing
MAX_WINDOW = 3             # lines quoted as one answer
MAX_ANSWER_CHARS = 420
MAX_HITS = 60


def _match_expression(groups):
    parts = []
    for base, vs in groups.items():
        for v in sorted(vs):
            if v:
                parts.append('"%s"' % v.replace('"', ""))
    return " OR ".join(parts) if parts else ""


def _window_score(seq_tokens, matched, idf, total_idf, bm, size, rarest=None):
    coverage = sum(idf.get(t, 0.0) for t in matched) / total_idf if total_idf else 0.0
    run = best = 0
    for tok in seq_tokens:
        if tok in matched:
            run += 1
            best = max(best, run)
        else:
            run = 0
    score = coverage + (0.25 if rarest and rarest in matched else 0.0) \
        + 0.03 * min(2.0, bm) + 0.02 * max(0, best - 1) - 0.01 * size
    return round(coverage, 3), round(score, 4)


def _windows(index, hits, tok2base, idf, total_idf, rarest=None):
    """Every short window of lines around a hit, scored as a candidate answer."""
    page_cache = {}
    seen = set()
    out = []
    for h in hits[:MAX_HITS]:
        key = (h["doc_id"], h["page_no"])
        if key not in page_cache:
            page_cache[key] = list(index.page_lines(h["doc_id"], h["page_no"]))
        rows = page_cache[key]
        pos = next((i for i, r in enumerate(rows) if r["id"] == h["id"]), None)
        if pos is None:
            continue
        for start in range(max(0, pos - 1), min(pos, len(rows) - 1) + 1):
            for size in (1, 2, 3):
                if size > MAX_WINDOW:
                    continue
                block = rows[start:start + size]
                if len(block) < size:
                    continue
                ids = tuple(r["id"] for r in block)
                if ids in seen:
                    continue
                seen.add(ids)
                seq = []
                matched = set()
                for r in block:
                    for tok in words(r["norm"]):
                        seq.append(tok)
                        base = tok2base.get(tok)
                        if base:
                            matched.add(base)
                bm = float(h["score"])
                coverage, score = _window_score(seq, matched, idf, total_idf, bm, size, rarest)
                out.append({"doc_id": h["doc_id"], "page_no": h["page_no"], "rows": block,
                            "matched": sorted(matched), "coverage": coverage, "score": score,
                            "bm": bm, "ids": ids})
    out.sort(key=lambda w: (-w["score"], len(w["rows"]), -w["bm"]))
    return out


def _answer_text(rows):
    text = " ".join(" ".join(r["text"].split()) for r in rows)
    if len(text) <= MAX_ANSWER_CHARS:
        return text
    cut = text[:MAX_ANSWER_CHARS]
    if " " in cut:
        cut = cut[: cut.rfind(" ")]
    return cut + " …"


def _citations(windows, docs, best, limit=3):
    out, used = [], set()
    for w in windows:
        if len(out) >= limit:
            break
        if w["ids"] in used:
            continue
        doc = docs.get(w["doc_id"])
        if not doc:
            continue
        used.add(w["ids"])
        out.append({
            "doc_id": w["doc_id"], "doc": doc["name"], "title": doc["title"],
            "page": w["page_no"],
            "lines": [{"line_no": r["line_no"], "text": r["text"], "id": r["id"],
                       "bbox": [round(r["x0"], 5), round(r["y0"], 5), round(r["x1"], 5), round(r["y1"], 5)]}
                      for r in w["rows"]],
            "text": _answer_text(w["rows"]),
            "coverage": w["coverage"],
            "matched": w["matched"],
            "supports": bool(best is not None and w["ids"] == best["ids"]),
        })
    return out


def ask(index, question, max_passages=3, min_coverage=MIN_COVERAGE, gate=GATE_COVERAGE):
    terms = content_terms(question)
    if not terms:
        return {"answered": False, "reason": "no_searchable_terms", "question": question,
                "terms": [], "missing": [], "passages": [], "citations": [],
                "message": "السؤال لا يحتوي كلمات قابلة للبحث."}

    groups = {t: variants(t) for t in terms}
    tok2base = {}
    for base, vs in groups.items():
        for v in vs:
            tok2base[v] = base

    df = index.df([v for vs in groups.values() for v in vs])
    n_lines = max(1, index.line_count())
    idf = {}
    for base, vs in groups.items():
        d = sum(df.get(v, 0) for v in vs)
        idf[base] = math.log(1.0 + n_lines / (1.0 + d))
    total_idf = sum(idf.values()) or 1.0

    rarest = max(terms, key=lambda t: idf.get(t, 0.0))
    hits = index.search(_match_expression(groups), limit=150)
    docs = {d["id"]: d for d in index.docs()}
    if not hits:
        return {"answered": False, "reason": "nothing_retrieved", "question": question,
                "terms": terms, "missing": terms, "passages": [], "citations": [],
                "message": "لم أجد في المكتبة أي سطر يحتمل أن يحتوي هذه الكلمات."}

    windows = _windows(index, hits, tok2base, idf, total_idf, rarest)
    best = windows[0]

    # Answer only when the passage carries the question. The rarest word is the
    # one that decides what the question is about, so a passage that misses it
    # has to be almost a verbatim match to be trusted.
    matched = set(best["matched"])
    missing = [t for t in terms if t not in matched]
    enough = (best["coverage"] >= min_coverage
              and len(matched) >= (2 if len(terms) > 1 else 1)
              and (rarest in matched or best["coverage"] >= gate))
    citations = _citations(windows, docs, best if enough else None, limit=max_passages)

    if not enough:
        reason = "rarest_term_missing" if rarest not in matched else "insufficient_evidence"
        doc = docs.get(best["doc_id"])
        return {
            "answered": False, "reason": reason, "question": question,
            "terms": terms, "missing": missing, "rarest": rarest,
            "best": {"doc": doc["name"] if doc else "", "title": doc["title"] if doc else "",
                     "page": best["page_no"], "coverage": best["coverage"],
                     "matched": best["matched"], "text": _answer_text(best["rows"])},
            "passages": citations, "citations": citations,
            "message": "أقرب مقطع وجدته لا يحمل ما يكفي من كلمات السؤال، فلا أجيب بدلًا من أن أخمّن.",
        }

    confidence = "high" if best["coverage"] >= 0.9 else ("medium" if best["coverage"] >= 0.8 else "low")
    doc = docs.get(best["doc_id"])
    return {
        "answered": True, "question": question, "answer": _answer_text(best["rows"]),
        "doc_id": best["doc_id"], "doc": doc["name"] if doc else "",
        "title": doc["title"] if doc else "", "page": best["page_no"],
        "lines": [r["line_no"] for r in best["rows"]],
        "coverage": best["coverage"], "matched": best["matched"], "terms": terms,
        "confidence": confidence, "citations": citations,
    }
