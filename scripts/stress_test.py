# -*- coding: utf-8 -*-
"""Ingest a long scanned PDF in time-boxed chunks and report what it cost.

    python3 scripts/make_stress_pdf.py --pages 200 --out /tmp/stress-200.pdf
    python3 scripts/stress_test.py --budget 100      # repeat until it finishes

The reader is single-threaded on purpose: one CPU, one page at a time, which is
what a small local machine actually gives you. State lives in a JSON file so a
run can be stopped and continued.
"""
import argparse
import json
import os
import statistics
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

import pymupdf  # noqa: E402

from warraq import ocr  # noqa: E402
from warraq.index import Index  # noqa: E402
from warraq.normalize import normalize  # noqa: E402


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pdf", default="/tmp/stress-200.pdf")
    ap.add_argument("--state", default="/tmp/stress_state.json")
    ap.add_argument("--db", default="/tmp/stress.db")
    ap.add_argument("--budget", type=float, default=100.0)
    args = ap.parse_args()

    state = {"pdf": args.pdf, "done": 0, "pages": 0, "lines": 0, "words": 0,
             "confs": [], "ms": [], "notes": [], "started": None, "elapsed": 0.0}
    if os.path.exists(args.state):
        state = json.load(open(args.state, encoding="utf-8"))
    if state["started"] is None:
        state["started"] = time.time()

    doc = pymupdf.open(args.pdf)
    state["pages"] = len(doc)
    Index(args.db)                      # the database is created, not filled, per chunk
    started = time.time()
    page_no = state["done"]
    while page_no < len(doc) and time.time() - started < args.budget:
        page_no += 1
        t0 = time.time()
        img = ocr.render_pdf_page(doc[page_no - 1])
        res = ocr.ocr_image(img)
        ms = int((time.time() - t0) * 1000)
        state["done"] = page_no
        state["ms"].append(ms)
        state["confs"].append(res["mean_conf"])
        state["lines"] += len(res["lines"])
        state["words"] += sum(len(normalize(l["text"]).split()) for l in res["lines"])
        if res["notes"]:
            state["notes"].append({"page": page_no, "notes": res["notes"]})
        state["elapsed"] += ms / 1000.0
        if page_no % 20 == 0:
            json.dump(state, open(args.state, "w"))
            print("page %d/%d  %.1fs  last %dms" % (page_no, len(doc), state["elapsed"], ms), flush=True)

    json.dump(state, open(args.state, "w"))
    print("chunk done: %d/%d pages" % (state["done"], state["pages"]))

    if state["done"] >= state["pages"]:
        confs = [c for c in state["confs"] if c]
        ms = state["ms"]
        summary = {
            "pages": state["pages"],
            "lines": state["lines"],
            "words": state["words"],
            "seconds": round(sum(ms) / 1000.0, 1),
            "ms_per_page_median": int(statistics.median(ms)),
            "ms_per_page_p95": int(sorted(ms)[int(len(ms) * 0.95) - 1]),
            "mean_conf": round(sum(confs) / len(confs), 1) if confs else 0,
            "pages_below_60_conf": sum(1 for c in confs if c < 60),
            "notes": state["notes"][:5],
        }
        json.dump(summary, open(os.path.join(ROOT, "eval", "stress.json"), "w"),
                  ensure_ascii=False, indent=1)
        print(json.dumps(summary, ensure_ascii=False, indent=1))
    doc.close()
    return 0


if __name__ == "__main__":
    sys.exit(main())
