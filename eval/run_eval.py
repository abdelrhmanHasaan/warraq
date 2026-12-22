# -*- coding: utf-8 -*-
"""Run the evaluation: retrieval, citation, answer, refusal, and normalisation.

    python3 eval/run_eval.py --db data/warraq.db --out eval/results.json

Every number in README.md comes from this file. The corpus is small (10
documents, 13 pages) and the questions were written by hand against the
authored ground truth, so read the percentages as a description of this corpus,
not as a benchmark of Arabic QA.
"""
import argparse
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from warraq.index import Index                       # noqa: E402
from warraq.answer import ask                        # noqa: E402
from warraq.normalize import content_terms, normalize, words, variants  # noqa: E402


def doc_index(index):
    """id -> (file name, title) and a helper that maps a file name to its id."""
    by_id = {}
    for d in index.docs():
        by_id[d["id"]] = dict(d)
    name_to_id = {d["name"]: d["id"] for d in index.docs()}
    return by_id, name_to_id


def expected_doc_id(name_to_id, wanted):
    for fname, did in name_to_id.items():
        if fname.rsplit(".", 1)[0] == wanted:
            return did
    return None


def retrieval_rank(index, question, table="lines_fts", column="norm", do_normalise=True):
    """Rank of the first line that comes from the expected page (1 = top hit)."""
    terms = content_terms(question) if do_normalise else words(question)
    groups = {t: variants(t) for t in terms}
    expr = " OR ".join('"%s"' % v for vs in groups.values() for v in sorted(vs))
    rows = index.search(expr, limit=200, table=table, column=column)
    return rows


def evaluate(index, questions, max_passages=5):
    by_id, name_to_id = doc_index(index)
    items = []
    for q in questions:
        res = ask(index, q["q"], max_passages=max_passages)
        want_id = expected_doc_id(name_to_id, q["doc"]) if q.get("doc") else None
        cites = res.get("citations") or []
        pages = [(c["doc_id"], c["page"]) for c in cites]
        top = pages[0] if pages else (None, None)
        hit1 = bool(q.get("doc")) and top == (want_id, q["page"])
        hit5 = bool(q.get("doc")) and any(p == (want_id, q["page"]) for p in pages)
        answer_ok = False
        if q["type"] == "answerable" and res.get("answered"):
            gold = normalize(q["gold"])
            if gold and gold in normalize(res.get("answer", "")):
                answer_ok = True
            elif gold and any(gold in normalize(c["text"]) for c in cites):
                answer_ok = True
        refused = not res.get("answered")
        items.append({
            "id": q["id"], "q": q["q"], "type": q["type"], "numeric": bool(q.get("numeric")),
            "expected": {"doc": q["doc"], "page": q["page"], "gold": q["gold"]},
            "answered": bool(res.get("answered")), "refused": refused,
            "reason": res.get("reason"), "confidence": res.get("confidence"),
            "hit1": hit1, "hit5": hit5, "answer_ok": answer_ok,
            "coverage": res.get("coverage") or (res.get("best") or {}).get("coverage"),
            "top": {"doc": top[0], "page": top[1],
                    "title": (by_id.get(top[0]) or {}).get("title") if top[0] else None},
            "answer": res.get("answer") or (res.get("best") or {}).get("text"),
            "missing": res.get("missing") or [],
        })
    return items


def summarise(items):
    ans = [i for i in items if i["type"] == "answerable"]
    una = [i for i in items if i["type"] == "unanswerable"]
    num = [i for i in ans if i["numeric"]]
    txt = [i for i in ans if not i["numeric"]]
    s = {
        "questions": len(items), "answerable": len(ans), "unanswerable": len(una),
        "hit1": sum(1 for i in ans if i["hit1"]),
        "hit5": sum(1 for i in ans if i["hit5"]),
        "answer_correct": sum(1 for i in ans if i["answer_ok"]),
        "answered_on_answerable": sum(1 for i in ans if i["answered"]),
        "refused_on_answerable": sum(1 for i in ans if i["refused"]),
        "refused_unanswerable": sum(1 for i in una if i["refused"]),
        "false_answers": sum(1 for i in una if not i["refused"]),
        "numeric_answerable": len(num),
        "numeric_correct": sum(1 for i in num if i["answer_ok"]),
        "text_answerable": len(txt),
        "text_correct": sum(1 for i in txt if i["answer_ok"]),
    }
    s["hit1_pct"] = round(100.0 * s["hit1"] / max(1, len(ans)), 1)
    s["hit5_pct"] = round(100.0 * s["hit5"] / max(1, len(ans)), 1)
    s["answer_pct"] = round(100.0 * s["answer_correct"] / max(1, len(ans)), 1)
    s["refusal_pct"] = round(100.0 * s["refused_unanswerable"] / max(1, len(una)), 1)
    return s


def normalisation_study(index, questions):
    """Same questions, same tokens, with and without Arabic normalisation."""
    by_id, name_to_id = doc_index(index)
    ans = [q for q in questions if q["type"] == "answerable"]
    out = {"answerable": len(ans), "with": {"hit1": 0, "hit5": 0}, "without": {"hit1": 0, "hit5": 0}}
    examples = []
    for q in ans:
        want_id = expected_doc_id(name_to_id, q["doc"])
        for key, table, column, norm in (("with", "lines_fts", "norm", True),
                                         ("without", "lines_raw", "text", False)):
            rows = retrieval_rank(index, q["q"], table=table, column=column, do_normalise=norm)
            rank = None
            for pos, r in enumerate(rows, start=1):
                if r["doc_id"] == want_id and r["page_no"] == q["page"]:
                    rank = pos
                    break
            if rank == 1:
                out[key]["hit1"] += 1
            if rank and rank <= 5:
                out[key]["hit5"] += 1
    for label, q in (("hamza-free spelling", "ما مدة عقد الصيانه؟"),
                     ("ta marbuta as ه", "كم يوم اجازه سنويه؟")):
        rows_n = retrieval_rank(index, q, "lines_fts", "norm", True)
        rows_r = retrieval_rank(index, q, "lines_raw", "text", False)
        examples.append({"query": q, "with_normalisation": len(rows_n), "without": len(rows_r)})
    out["examples"] = examples
    out["summary_ar"] = "بالتطبيع %d/%d · بدونه %d/%d" % (
        out["with"]["hit1"], len(ans), out["without"]["hit1"], len(ans))
    return out


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--db", default=os.path.join(ROOT, "data", "warraq.db"))
    ap.add_argument("--questions", default=os.path.join(HERE, "questions.json"))
    ap.add_argument("--out", default=os.path.join(HERE, "results.json"))
    args = ap.parse_args()

    index = Index(args.db)
    data = json.load(open(args.questions, encoding="utf-8"))
    questions = data["questions"]
    items = evaluate(index, questions)
    summary = summarise(items)
    norm = normalisation_study(index, questions)
    stats = index.stats()
    result = {"summary": summary, "normalisation": norm, "corpus": stats, "items": items}
    with open(args.out, "w", encoding="utf-8") as f:
        json.dump(result, f, ensure_ascii=False, indent=1)

    print(json.dumps(summary, indent=1))
    print("normalisation:", json.dumps(norm["with"]), "vs", json.dumps(norm["without"]))
    print("\nfailures:")
    for i in items:
        bad = (i["type"] == "answerable" and not (i["hit1"] and i["answer_ok"])) or \
              (i["type"] == "unanswerable" and not i["refused"])
        if bad:
            print("  %-4s %-42s hit1=%-5s answer=%-5s  %s" % (
                i["id"], i["q"][:42], i["hit1"], i["answer_ok"],
                (i["answer"] or "")[:70]))
    print("\nwrote %s" % args.out)
    return 0


if __name__ == "__main__":
    sys.exit(main())
