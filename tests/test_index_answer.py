# -*- coding: utf-8 -*-
"""The index, retrieval and the refusal path, on a small hand-built corpus."""
import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from warraq.answer import ask
from warraq.index import Index
from warraq.normalize import normalize

PAGES = [
    # (page, line, text)
    (1, 1, "عقد صيانة معدات دورية"),
    (1, 2, "المادة الثانية: مدة العقد ثمانية عشر شهرًا تبدأ من تاريخ التوقيع"),
    (1, 3, "المادة الثالثة: قيمة العقد ٤٨٠٠٠ جنيه تُسدد على أربع دفعات"),
    (2, 1, "المادة الرابعة: تُفرض غرامة تأخير قدرها ٢٪ من قيمة الدفعة"),
    (2, 2, "المادة الخامسة: يجوز لأي طرف إنهاء العقد بإشعار كتابي قبل ثلاثين يومًا"),
]


def build_index():
    tmp = tempfile.mkdtemp()
    index = Index(os.path.join(tmp, "t.db"))
    lines = []
    for page, line_no, text in PAGES:
        lines.append({"page_no": page, "line_no": line_no, "text": text,
                      "x0": 0.1, "y0": 0.1 * line_no, "x1": 0.9, "y1": 0.1 * line_no + 0.03,
                      "conf": 90.0})
    pages = [{"page_no": 1, "method": "ocr", "conf": 90.0, "width": 1000, "height": 1400,
              "lines": 3, "ms": 10, "note": ""},
             {"page_no": 2, "method": "ocr", "conf": 88.0, "width": 1000, "height": 1400,
              "lines": 2, "ms": 9, "note": ""}]
    meta = {"path": "/tmp/aqd.pdf", "sha1": "abc123", "name": "aqd.pdf",
            "title": "عقد صيانة معدات دورية", "kind": "pdf", "pages": 2,
            "status": "indexed", "added_at": 1.0, "report": {"ocr_pages": 2, "mean_conf": 89.0}}
    doc_id = index.add_document(meta, pages, lines)
    return index, doc_id


class IndexTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index, cls.doc_id = build_index()

    def test_documents_and_pages(self):
        self.assertEqual(len(self.index.docs()), 1)
        self.assertEqual(len(self.index.pages(self.doc_id)), 2)
        self.assertEqual(len(self.index.page_lines(self.doc_id, 1)), 3)

    def test_search_finds_a_line(self):
        hits = self.index.search('"غرامه"')
        self.assertEqual(len(hits), 1)
        self.assertEqual(hits[0]["page_no"], 2)
        self.assertEqual(hits[0]["line_no"], 1)

    def test_normalised_and_raw_tables_disagree(self):
        norm_hits = self.index.search('"غرامه"', table="lines_fts", column="norm")
        raw_hits = self.index.search('"غرامه"', table="lines_raw", column="text")
        self.assertTrue(norm_hits)
        self.assertEqual(raw_hits, [])

    def test_bm25_ranks_the_specific_line_first(self):
        hits = self.index.search('"العقد" OR "صيانه"')
        self.assertTrue(hits)
        self.assertGreaterEqual(hits[0]["score"], hits[-1]["score"])

    def test_df_counts_lines(self):
        df = self.index.df(["العقد", "غرامه"])
        self.assertGreaterEqual(df["العقد"], 2)
        self.assertEqual(df["غرامه"], 1)

    def test_stats(self):
        s = self.index.stats()
        self.assertEqual(s["documents"], 1)
        self.assertEqual(s["pages"], 2)
        self.assertEqual(s["lines"], 5)
        self.assertGreater(s["tokens"], 10)

    def test_delete_document_removes_its_lines(self):
        index, doc_id = build_index()
        self.assertEqual(len(index.docs()), 1)
        index.delete_document(doc_id)
        self.assertEqual(index.docs(), [])
        self.assertEqual(index.search('"غرامه"'), [])

    def test_duplicate_sha_is_found(self):
        self.assertIsNotNone(self.index.doc_by_sha("abc123"))
        self.assertIsNone(self.index.doc_by_sha("nope"))


class AnswerTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.index, cls.doc_id = build_index()

    def test_answers_a_supported_question_with_a_citation(self):
        res = ask(self.index, "ما مدة العقد؟")
        self.assertTrue(res["answered"])
        self.assertEqual(res["page"], 1)
        self.assertIn("ثمانية عشر", res["answer"])
        self.assertTrue(res["citations"])
        self.assertTrue(res["citations"][0]["supports"])
        self.assertEqual(res["citations"][0]["doc"], "aqd.pdf")

    def test_citation_carries_page_line_and_bbox(self):
        res = ask(self.index, "كم قيمة العقد؟")
        cite = res["citations"][0]
        self.assertEqual(cite["page"], 1)
        self.assertTrue(cite["lines"])
        line = cite["lines"][0]
        self.assertEqual(len(line["bbox"]), 4)
        self.assertGreaterEqual(line["bbox"][0], 0.0)
        self.assertLessEqual(line["bbox"][2], 1.0)

    def test_refuses_a_question_the_corpus_cannot_support(self):
        res = ask(self.index, "ما هو رقم هاتف المورد في الإسكندرية؟")
        self.assertFalse(res["answered"])
        self.assertIn(res["reason"], ("insufficient_evidence", "rarest_term_missing",
                                      "nothing_retrieved"))
        self.assertTrue(res["missing"])
        self.assertTrue(res["message"])

    def test_refuses_a_question_with_no_searchable_words(self):
        res = ask(self.index, "من ما في على")
        self.assertFalse(res["answered"])
        self.assertEqual(res["reason"], "no_searchable_terms")

    def test_answer_window_is_short(self):
        res = ask(self.index, "غرامة التأخير")
        self.assertTrue(res["answered"])
        self.assertLessEqual(len(res["lines"]), 3)

    def test_coverage_is_reported(self):
        res = ask(self.index, "مدة العقد")
        self.assertGreater(res["coverage"], 0.5)
        self.assertIn(res["confidence"], ("low", "medium", "high"))

    def test_hamza_free_spelling_still_finds_the_line(self):
        res = ask(self.index, "قيمه العقد")     # قيمه without hamza/alef form
        self.assertTrue(res["answered"])
        self.assertIn("قيمة", res["answer"])


if __name__ == "__main__":
    unittest.main()
