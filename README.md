<p align="center">
  <img src="assets/icon.svg" width="104" height="104" alt="Warraq: a page standing on the line it cites">
</p>

<h1 align="center">&#1608;&#1585;&#1617;&#1575;&#1602; &mdash; Warraq</h1>

<p align="center"><strong>A local Arabic document server: point it at a folder of Arabic PDFs, scans and phone photos, ask in Arabic, and every answer carries the page and line it came from, or it refuses.</strong></p>

<p align="center"><code>22/26</code> right page cited first &middot; <code>7/26</code> answers correct &middot; <code>4/4</code> unanswerable questions refused, <code>0</code> invented &nbsp;|&nbsp; the gap between the first two is OCR reading Arabic-Indic numerals, measured and written down below.</p>

<p align="center"><sub>Nothing needs installing to read this: the screenshots in <code>docs/</code> are captures of this repository running, and <code>eval/results.json</code> holds the numbers above. To use it, one command, <code>./run.sh</code>, checks for Tesseract and the Arabic model, then serves the app on <code>127.0.0.1:8765</code> and indexes <code>corpus/</code> on first start. Nothing leaves the machine.</sub></p>

---


A local Arabic document server. Point it at a folder of Arabic PDFs, scans and phone photographs; it reads them, indexes them, and answers questions with a citation to the exact page and line it took the answer from — or refuses, when the page does not say it.

Everything runs on one machine. No API key, no cloud call, no model download beyond two Tesseract language files that ship in this repository.

```
./run.sh                 # http://127.0.0.1:8765
```

![the app](docs/ui.png)

## What it is

- **Ingestion** that survives real files: 200-page scans, rotated phone photos, ruled tables, mixed Arabic/Latin lines, Arabic-Indic numerals, files that are truncated or password-locked. Every file gets a report of what was read, by which method, at what confidence, and what was given up on.
- **An Arabic index** on SQLite FTS5, one row per *line*, so a hit is a place on a page, not a document. Normalisation runs on both sides of the index (below).
- **Extractive answers** with citations. No language model is involved: the answer is the passage the index found, quoted with document, page, line numbers and the line's bounding box, which is what the UI highlights when you click a citation.
- **A refusal path** that is part of the product, not a fallback: when the retrieved passage does not carry the question's words, the system says so, names the words it could not find, and shows the nearest passage marked as *not* supporting an answer.
- **An evaluation** over a 10-document, 12-page corpus with 30 questions, including the questions it gets wrong (see the table below).
- **A showcase page** at `/showcase` that animates one page through the pipeline — scan, OCR boxes, index, question, narrowing, citation landing on the line — with every number on it read live from the running index.

## One-command run

Requirements: Linux, Python 3.10+, `tesseract` 4.x, `pymupdf`, `pillow`, `numpy`, `google-chrome` only if you want to regenerate the corpus.

```bash
./run.sh                                  # serves the app and indexes corpus/ on first start
./run.sh --port 9000 --folder ~/docs      # another port, another folder
python3 -m warraq ingest ~/docs --report reports.json
python3 -m warraq ask "ما مدة عقد الصيانة؟"
python3 -m unittest discover -s tests     # 64 tests
python3 eval/run_eval.py                  # the numbers in this README
```

`run.sh` checks for Tesseract and the Arabic model, then starts the server. On first start it indexes `corpus/` in the background; the UI shows per-page progress while it works. Ingestion is idempotent (files are deduplicated by SHA-1), so restarting is free.

## What it guarantees, and what it does not

**It guarantees**

- Every answer carries a document, a page, a line range and a bounding box that resolves to a real rectangle on that page. There is no answer without a citation.
- The system refuses when the passage does not contain the question's words (measured: 4/4 refusals on questions the corpus cannot answer, 0 false answers).
- Every file produces a report: pages read, method (`native` text layer or `ocr`), mean confidence per page, warnings for blank pages, low confidence, rotation and deskew.
- Nothing leaves the machine. There is no network call in the ingest, index, answer or serve path.
- The index is a file you can delete. `data/warraq.db` plus the source files are the whole state.

**It does not guarantee**

- That the OCR is right. On this corpus, mean OCR confidence is 82.1, and Arabic-Indic numerals are read badly: ٢٠٢٦ comes back as `٠١71`, ٤٨٠٠٠ as `66٠٠١`. Nine of ten numeric questions are therefore answered with the wrong number, even when the citation points at the right line. This is the single biggest limitation and it is measured, not hidden.
- That the cited passage answers the question. The answer is a quotation, not a synthesis. If the question needs two pages added together, or a number computed from a table, Warraq will quote one line and stop.
- Handwriting. Tesseract's Arabic model is trained on print. Handwritten Arabic comes back as confident-looking nonsense, or as nothing; there is no handwriting detector, only a low-confidence warning.
- That a text layer is honest. PDF text layers lie often enough that we verify them against the pixels before trusting them (below).
- Scale. This is built for a folder, not an archive: single-threaded OCR at ~2.8 s/page, one SQLite file, no sharding.

## How it reads a page

1. **Text layer, if it can be trusted.** The page's own text is extracted from glyph positions: characters sorted left-to-right, cut into words on gaps, and every word containing Arabic letters reversed back into logical order. Arabic-Indic numerals are kept in their left-to-right order, which is how they are laid out on the page even though the sentence runs right to left.
2. **A trust check.** The extracted text is compared with an OCR pass of the same page (token overlap, Jaccard). Below 0.75 the layer is rejected and the page is OCR'd instead. In this corpus *every* PDF failed that check — Chrome/Skia exports lose ligature glyphs (`وسُجلت` becomes `و جلت`) and LibreOffice exports emit numerals in visual order — which is exactly why the check exists.
3. **Rules removed, then OCR.** Table rules are erased before OCR: runs of ink longer than a third of the page in either direction are painted white. Tesseract treats a ruled table as a graphic and drops its contents; with the rules gone, a 3-row table goes from 3 recognised lines to 11.
4. **Orientation and deskew.** The ink profile decides whether text lines run horizontally or vertically (0° or 90°), a ±6° sweep finds the skew, and a low-confidence result is retried upside down. The rotated phone photo in the corpus is corrected automatically (`rotated 90 deg (lines ran vertically); rotated 180 deg (upside down)`).
5. **Lines become rows.** Each recognised line keeps its text, confidence and normalised bounding box; the box is what the viewer paints over the page image.

## Arabic normalisation

The same function runs over indexed lines and over the query, in this order: Unicode NFKC → drop bidi controls and soft hyphen → drop tatweel → drop harakat and Quranic marks → unify `أ إ آ ٱ` to `ا` → unify `ى` to `ي` → drop hamza and its seats (`ء ؤ ئ`) → collapse doubled Arabic letters → unify ta marbuta `ة` to `ه` → Arabic-Indic digits to ASCII → unify punctuation → collapse whitespace.

Two decisions are worth naming because they are trade-offs, not conventions:

- **Dropping the hamza seat** is what makes `مسؤول`, `مسئول` and the common keyboard spelling `مسوول` all meet at `مسول`. It also merges words that differ only by a seat, e.g. `بئر` and `بر`.
- **Collapsing doubled letters** is what lets a writer who dropped the hamza but kept the seat (`مسوول`) meet the text. It merges `جدّة` and `جدة`.

**The difference it makes, as a number:** with normalisation, 22 of 26 answerable questions retrieve the right page as the top hit; against a parallel index of the raw text, 18 do. That is +4 questions, +15 percentage points. Two spot checks: `ما مدة عقد الصيانه؟` (no hamza, ta marbuta as ه) returns 8 lines with normalisation and 5 without; `كم يوم اجازه سنويه؟` returns 8 and 7.

Query-side expansion is deliberately dumb and bounded: for each term, at most 10 surface forms (article `ال`/`لل`, attached prepositions, common suffixes, and the bare stem). The ranking still has to earn the match.

## Evaluation

30 hand-written questions over the 12-page corpus: 26 answerable (10 of them needing a number), 4 that the corpus cannot answer at all. Gold answers are the authored ground truth; a match is a substring match after normalisation.

| Metric | Result |
| --- | --- |
| Retrieval hit@1 (right document *and* page first) | **22/26 — 84.6%** |
| Retrieval hit@5 | 22/26 — 84.6% |
| Answered at all | 11/26 |
| Answer contains the gold fact | **7/26 — 26.9%** |
| Of the 16 non-numeric questions | 6/16 correct |
| Of the 10 numeric questions | 1/10 correct |
| Refusal on unanswerable questions | **4/4 — 100%** |
| False answers on unanswerable questions | **0** |

The gap between 84.6% retrieval and 26.9% answers is the honest shape of this system: it usually finds the right line, and then either refuses because the question's words are not literally there, or quotes a number that OCR mangled.

The failures, by cause:

| Question | What happened |
| --- | --- |
| كم قيمة عقد الصيانة؟ | Cited the budget report's "review the maintenance contract" line, not the contract's price clause: both share `عقد` + `صيانة`, and the amount word (`قيمة`) is the tiebreaker the scorer did not weigh enough. |
| ما نسبة غرامة التأخير في العقد؟ | Refused: the document writes `٢٪` but never the word `نسبة`. Correct behaviour by the rule, a miss by the reader's standard. |
| كم يوم إجازة سنوية يستحق الموظف؟ | Right line cited, answer says `7١ يوم` where the page says `٢١ يوم` — OCR read ٢ as 7. |
| متى يبدأ العمل ومتى ينتهي؟ | Right line, wrong digits (`8:1١` for `٨:٣٠`). |
| لماذا أُجّل قرار تجديد عقد الطباعة؟ | Refused: the page has `تأجيل`, the question `أُجّل`. Light affix variants do not bridge Arabic verb patterns. |
| من كلّفت اللجنة بمراجعة شرط غرامة التأخير؟ | Refused: `تكليف` vs `كلّفت`. Same cause. |
| ما اسم العميل في الفاتورة رقم ١٠٤٢؟ | The invoice number itself OCR'd as `٠١237`, so the number in the question matches nothing. |
| متى تأسست شركة النيل للصناعات الغذائية؟ (unanswerable) | Correctly refused — but only because the rarest word (`تأسست`) is absent. At a looser threshold it is answered from the contract's date line, which is the plausible-but-wrong answer this design is built to avoid. |

That last row is why the refusal threshold is set where it is. `eval/tune.py` measures the trade-off instead of asserting it:

| gate (coverage needed when the rarest word is missing) | answered | correct | refused on unanswerable | false answers |
| --- | --- | --- | --- | --- |
| 0.65 | 16 | 9 | 3/4 | 1 |
| 0.72 | 14 | 9 | 3/4 | 1 |
| 0.78 | 11 | 7 | 4/4 | 0 |
| 0.85 (shipped) | 11 | 7 | 4/4 | 0 |
| 1.01 (never) | 11 | 7 | 4/4 | 0 |

Above 0.78 the answers stop changing, and below 0.72 the system starts answering the founding-date question. 0.85 sits in the middle of that plateau. The cost is visible in the table: two more correct answers are available at 0.72, and they are bought with one confident wrong answer.

**What the corpus size means.** Ten documents and twelve pages, all authored for this project, all in Modern Standard Arabic, all typeset rather than truly scanned (rendered, then rasterised to 200 dpi JPEG). A 26-question set on 12 pages is a description of this corpus, not a benchmark. The retrieval figure will not survive contact with a real archive: the vocabulary is small enough that most questions match a handful of lines, and the unanswerable questions are unanswerable because a topic is absent, not because the phrasing is hard. The number I trust least is hit@1 — it is measured on questions I wrote while looking at the documents.

## The 200-page run

`scripts/make_stress_pdf.py` builds a 200-page, image-only PDF (no text layer, so every page must be OCR'd); `scripts/stress_test.py` reads it in time-boxed chunks so the run can be stopped and continued.

| | |
| --- | --- |
| Pages | 200 |
| Lines indexed | 1,179 |
| Words | 11,786 |
| Wall clock, one CPU | 519 s |
| Per page | median 2.78 s, p95 3.58 s |
| Mean confidence | 82.3 |
| Pages under 60 confidence | 19 |

No page crashed the run, and no page was silently skipped: the 19 low-confidence pages are listed in the report. At this rate a 10,000-page archive is about eight hours of one core, which is the honest answer to "can I point this at my filing cabinet".

## Challenges and trade-offs

**Choosing an OCR engine that actually reads Arabic, locally.** The realistic candidates were Tesseract, EasyOCR, PaddleOCR and cloud OCR. Cloud is out by requirement. EasyOCR and PaddleOCR both pull PyTorch, which is 800 MB+ before a model, and neither ships a small Arabic model that runs comfortably on one CPU. Tesseract 4 with `tessdata_fast/ara` is 1.4 MB, installs as a system binary, and reads this corpus's printed Arabic at ~82 mean confidence. The cost is that it is the weakest of the three on numerals and on handwriting — which is exactly where the evaluation bleeds. I shipped Tesseract and wrote the limitation down rather than shipping a 1 GB download.

**Arabic text layers are usually wrong, and I only found that by measuring.** My first extraction used PyMuPDF's plain text and produced sentences with the beginning at the end. Sorting words by x descending fixed the order for Arabic and broke nothing — until numerals: `٢٠٢٦` came out `٦٢٠٢`, because a numeral is laid out left-to-right inside a right-to-left line. Rebuilding words from glyph positions (group characters by box, reverse the box order, keep ligature glyphs intact) fixed both, and then LibreOffice's lam-alef ligature (`لا` as one glyph mapping to two characters) broke it again in a different way. The trust check exists because I stopped believing any of it: rather than guess whether a layer is good, OCR one page and compare tokens. On this corpus the answer was "never trust it", which made the OCR path the main path — a worse outcome for speed, and the right one for correctness.

**Tables are invisible to OCR until you remove the ruling.** A three-row table with borders produced three recognised lines: the prose above and below it. Tesseract's layout analysis classifies a ruled block as a graphic. Erasing long ink runs first recovered the cell text (`ورق طباعة A4`, `حبر أزرق`, `الصنف`, `الكمية`) though not the numbers. The rule is deliberately crude — anything longer than a third of the page — and it will erase a full-width horizontal rule that is part of a form's design. That is a price I took; a proper table extractor (detect cells, read each cell, rebuild the grid) is the next real piece of work.

**Rotation detection without a model.** The obvious approach is Tesseract's orientation-and-script-detection model, which needs another 10 MB and fails on sparse pages. Instead: compute the variance of the horizontal ink profile at 0° and 90° — text lines make that profile spiky, vertical text makes it flat — then settle 0° versus 180° with two OCR passes and pick the better confidence. It cost 0.1 s and one extra OCR pass on a rotated page, and it fixed both the sideways photo and the upside-down one in the corpus. It will not distinguish a page of vertical Arabic poetry from a rotated page; nothing here does.

**Refusal is a threshold, and thresholds are political.** Coverage (the IDF-weighted share of the question's words the passage contains) separates the corpus well, but not cleanly: the unanswerable "when was the company founded?" scores 0.77 because the contract mentions the company four times. The rule that saves it is "the rarest word must be present, unless the passage is nearly verbatim". That rule also throws away questions where the document expresses the question's verb differently (`تكليف` vs `كلّفت`). I chose the strict side and measured both, because a system that says "I don't know" eleven times out of twenty-six is more useful than one that invents an answer about a founding date. Users will disagree with that trade at least once a day.

**Extractive answers are the honest ceiling without a model.** A generated answer would read better and would also be unverifiable. Quoting the passage means the citation is always true to the text, and it means the answer often looks like a fragment: `يستحق الموظف 7١ يوم عمل إجازة سنوية…` with the comma of the next clause attached, because the line is the unit. Choosing the line as the citation unit was a deliberate trade: paragraphs are too coarse to highlight on a page, sentences are not reliably recoverable from OCR (which loses full stops and invents commas), and lines are exactly what a reader points at.

**The 200-page run took nine minutes, and that is a design constraint.** Single-threaded, one page at a time, no batching of Tesseract calls. I could have parallelised across cores, but the target machine is a laptop, and I would rather report 2.8 s/page honestly than report a number that only holds on a build server. The stress harness exists because a nine-minute run does not fit inside one shell call — which is also why ingestion is resumable by file.

**The UI's one job.** Click a citation, see the page with the passage highlighted. That works because the index stores normalised bounding boxes per line and the server renders the page at a chosen scale on demand, so the overlay is plain percentages over the image. The version I threw away drew highlights from PDF coordinates and was off by the page's crop box on every scan. What is still imperfect: on a rotated phone photo the boxes follow the corrected orientation, so the highlight sits on the right line but the image is the upright version of the photograph, not the file's bytes.

**What I would do next, in order.** A numeral-aware second pass (crop digit runs, re-read them with a whitelist, and only accept when the re-read is consistent) — it is the cheapest large win, worth most of the 9 wrong numeric answers. Then a real table extractor. Then root-level Arabic matching instead of affix variants, which is what the `تكليف`/`كلّفت` failures need. Then pagination in the viewer for long documents, which currently renders one page at a time on demand.

## Layout

```
warraq/            the package: normalize, ocr, index, answer, ingest, server, cli
warraq/web/        index.html + app.js + style.css (the app), showcase.html (the animation)
models/tessdata/   ara.traineddata, eng.traineddata (tessdata_fast, ~5 MB)
corpus/            the 10 authored documents as real files + manifest
eval/              questions.json, run_eval.py, tune.py, results.json, tuning.txt, stress.json
scripts/           make_corpus.py, corpus_source.py, make_stress_pdf.py, stress_test.py
tests/             64 unittest cases
docs/              screenshots
```

## Licence

MIT — see `LICENSE`. The Tesseract model files in `models/tessdata/` are Apache-2.0, from the `tessdata_fast` repository.
