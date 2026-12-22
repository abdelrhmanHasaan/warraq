# -*- coding: utf-8 -*-
"""The refusal threshold is a choice, so the choice is measured and recorded.

    python3 eval/tune.py > eval/tuning.txt

A strict gate keeps the refusal honest and answers less; a loose gate answers
more and starts answering questions the corpus cannot support.
"""
import json
import os
import sys

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
sys.path.insert(0, ROOT)

from warraq.index import Index      # noqa: E402
from warraq.answer import ask       # noqa: E402
from warraq.normalize import normalize  # noqa: E402


def main():
    index = Index(os.path.join(ROOT, "data", "warraq.db"))
    qs = json.load(open(os.path.join(HERE, "questions.json"), encoding="utf-8"))["questions"]
    print("gate  min_cov  answered  correct  refused_ok  false_answers")
    for gate in (0.65, 0.72, 0.78, 0.85, 0.92, 1.01):
        for mc in (0.5, 0.6):
            answered = correct = refused_ok = false_answers = 0
            for q in qs:
                r = ask(index, q["q"], min_coverage=mc, gate=gate)
                if q["type"] == "answerable":
                    if r["answered"]:
                        answered += 1
                        gold = normalize(q["gold"])
                        if gold and (gold in normalize(r.get("answer", ""))
                                     or any(gold in normalize(c["text"]) for c in r["citations"])):
                            correct += 1
                else:
                    if r["answered"]:
                        false_answers += 1
                    else:
                        refused_ok += 1
            print("%.2f  %.2f     %2d        %2d       %d/4          %d" % (
                gate, mc, answered, correct, refused_ok, false_answers))
    return 0


if __name__ == "__main__":
    sys.exit(main())
