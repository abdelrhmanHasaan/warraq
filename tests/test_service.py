# -*- coding: utf-8 -*-
"""Ingestion reports, the HTTP surface and the evaluation arithmetic."""
import json
import os
import sys
import tempfile
import threading
import unittest
import urllib.error
import urllib.request

import pymupdf
from PIL import Image, ImageDraw

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from warraq.index import Index
from warraq.ingest import Ingestor, _title_from
from warraq.server import App, Jobs, make_handler, search
from warraq import server as server_mod


def make_pdf(path, text=None):
    doc = pymupdf.open()
    page = doc.new_page(width=420, height=300)
    page.insert_text((40, 70), "Invoice 1042 - Delta Trading Company", fontsize=13)
    page.insert_text((40, 100), "Paper 20 reams at 95 = 1900 EGP", fontsize=13)
    page.insert_text((40, 130), "Total before tax 3600 EGP, tax 14 percent, due 4104 EGP", fontsize=13)
    doc.save(path)
    doc.close()


def make_image(path):
    img = Image.new("L", (900, 500), 255)
    d = ImageDraw.Draw(img)
    for i in range(6):
        d.rectangle((60, 80 + i * 60, 840, 110 + i * 60), fill=30)
    img.save(path)


class IngestTest(unittest.TestCase):
    def setUp(self):
        self.tmp = tempfile.mkdtemp()
        self.index = Index(os.path.join(self.tmp, "i.db"))
        self.ing = Ingestor(self.index, data_dir=self.tmp)

    def test_unsupported_file_is_reported_not_raised(self):
        p = os.path.join(self.tmp, "notes.txt")
        open(p, "w").write("hello")
        rep = self.ing.ingest_file(p)
        self.assertEqual(rep["status"], "unsupported")
        self.assertIn("نوع الملف غير مدعوم", rep["warnings"][0])

    def test_corrupt_pdf_is_reported_not_raised(self):
        p = os.path.join(self.tmp, "broken.pdf")
        open(p, "wb").write(b"%PDF-1.4 truncated")
        rep = self.ing.ingest_file(p)
        self.assertEqual(rep["status"], "failed")
        self.assertTrue(rep["error"])
        self.assertEqual(self.index.docs(), [])

    def test_text_layer_is_used_when_it_agrees_with_the_page(self):
        p = os.path.join(self.tmp, "invoice.pdf")
        make_pdf(p)
        rep = self.ing.ingest_file(p)
        self.assertEqual(rep["status"], "indexed")
        self.assertEqual(rep["pages_total"], 1)
        self.assertIsNotNone(rep["layer"])
        self.assertTrue(self.index.page_lines(rep["doc_id"], 1))

    def test_second_copy_is_reported_as_duplicate(self):
        p = os.path.join(self.tmp, "invoice.pdf")
        make_pdf(p)
        self.ing.ingest_file(p)
        again = self.ing.ingest_file(p)
        self.assertEqual(again["status"], "duplicate")
        self.assertEqual(len(self.index.docs()), 1)

    def test_photo_without_words_is_reported_as_a_failure(self):
        p = os.path.join(self.tmp, "photo.png")
        make_image(p)
        rep = self.ing.ingest_file(p)
        self.assertEqual(rep["status"], "failed")
        self.assertEqual(rep["error"], "no_readable_text")
        self.assertTrue(rep["warnings"])
        self.assertEqual(self.index.docs(), [])

    def test_title_prefers_the_first_line(self):
        lines = [{"page_no": 1, "text": "عقد صيانة معدات", "y0": 0.1, "y1": 0.12},
                 {"page_no": 1, "text": "المادة الأولى: نص طويل", "y0": 0.2, "y1": 0.24}]
        self.assertEqual(_title_from(lines, "fallback"), "عقد صيانة معدات")

    def test_title_falls_back_to_the_file_name(self):
        self.assertEqual(_title_from([], "contract"), "contract")


class SearchTest(unittest.TestCase):
    def test_search_returns_located_hits(self):
        tmp = tempfile.mkdtemp()
        index = Index(os.path.join(tmp, "s.db"))
        lines = [{"page_no": 1, "line_no": 1, "text": "غرامة تأخير قدرها ٢٪",
                  "x0": 0.1, "y0": 0.1, "x1": 0.8, "y1": 0.12, "conf": 90.0}]
        index.add_document({"path": "/x.pdf", "sha1": "s1", "name": "x.pdf", "title": "x",
                            "kind": "pdf", "pages": 1, "status": "indexed", "added_at": 1.0,
                            "report": {}},
                           [{"page_no": 1, "method": "ocr", "conf": 90.0, "width": 10,
                             "height": 10, "lines": 1, "ms": 1, "note": ""}], lines)
        res = search(index, "غرامة", limit=5)
        self.assertEqual(len(res["hits"]), 1)
        self.assertEqual(res["hits"][0]["page"], 1)
        self.assertEqual(len(res["hits"][0]["bbox"]), 4)

    def test_empty_query_returns_nothing(self):
        tmp = tempfile.mkdtemp()
        index = Index(os.path.join(tmp, "e.db"))
        self.assertEqual(search(index, "من في")["hits"], [])


class HttpTest(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.tmp = tempfile.mkdtemp()
        index = Index(os.path.join(cls.tmp, "h.db"))
        ing = Ingestor(index, data_dir=cls.tmp)
        jobs = Jobs(ing)
        cls.app = App(index, ing, jobs, folder=cls.tmp, data_dir=cls.tmp)
        cls.httpd = server_mod.ThreadingHTTPServer(("127.0.0.1", 0), make_handler(cls.app))
        cls.port = cls.httpd.server_address[1]
        cls.thread = threading.Thread(target=cls.httpd.serve_forever, daemon=True)
        cls.thread.start()

    @classmethod
    def tearDownClass(cls):
        cls.httpd.shutdown()

    def get(self, path):
        with urllib.request.urlopen("http://127.0.0.1:%d%s" % (self.port, path)) as r:
            return r.status, r.read().decode("utf-8")

    def post(self, path, payload):
        req = urllib.request.Request("http://127.0.0.1:%d%s" % (self.port, path),
                                     data=json.dumps(payload).encode(),
                                     headers={"Content-Type": "application/json"})
        with urllib.request.urlopen(req) as r:
            return r.status, json.loads(r.read().decode("utf-8"))

    def test_index_page_is_served(self):
        status, body = self.get("/")
        self.assertEqual(status, 200)
        self.assertIn("ورّاق", body)

    def test_showcase_page_is_served(self):
        status, body = self.get("/showcase")
        self.assertEqual(status, 200)
        self.assertIn("canvas", body)

    def test_stats_endpoint(self):
        status, body = self.get("/api/stats")
        data = json.loads(body)
        self.assertEqual(status, 200)
        self.assertIn("documents", data)
        self.assertIn("normalization", data)

    def test_docs_endpoint(self):
        status, body = self.get("/api/docs")
        self.assertEqual(json.loads(body)["documents"], [])

    def test_ask_endpoint_refuses_on_an_empty_index(self):
        status, data = self.post("/api/ask", {"question": "ما مدة العقد؟"})
        self.assertEqual(status, 200)
        self.assertFalse(data["answered"])

    def test_empty_question_is_rejected(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.post("/api/ask", {"question": ""})
        self.assertEqual(ctx.exception.code, 400)

    def test_unknown_route(self):
        with self.assertRaises(urllib.error.HTTPError) as ctx:
            self.get("/api/nope")
        self.assertEqual(ctx.exception.code, 404)


class EvalTest(unittest.TestCase):
    def _mod(self):
        sys.path.insert(0, os.path.join(os.path.dirname(os.path.dirname(
            os.path.abspath(__file__))), "eval"))
        import run_eval
        return run_eval

    def test_summary_arithmetic(self):
        run_eval = self._mod()
        items = [
            {"type": "answerable", "hit1": True, "hit5": True, "answer_ok": True,
             "answered": True, "refused": False, "numeric": False},
            {"type": "answerable", "hit1": False, "hit5": True, "answer_ok": False,
             "answered": True, "refused": False, "numeric": True},
            {"type": "answerable", "hit1": False, "hit5": False, "answer_ok": False,
             "answered": False, "refused": True, "numeric": False},
            {"type": "unanswerable", "hit1": False, "hit5": False, "answer_ok": False,
             "answered": False, "refused": True},
        ]
        s = run_eval.summarise(items)
        self.assertEqual(s["answerable"], 3)
        self.assertEqual(s["unanswerable"], 1)
        self.assertEqual(s["hit1"], 1)
        self.assertEqual(s["hit5"], 2)
        self.assertEqual(s["answer_correct"], 1)
        self.assertEqual(s["refused_unanswerable"], 1)
        self.assertEqual(s["false_answers"], 0)
        self.assertEqual(s["numeric_correct"], 0)
        self.assertAlmostEqual(s["answer_pct"], 33.3, places=1)

    def test_expected_doc_id_matches_the_file_stem(self):
        run_eval = self._mod()
        self.assertEqual(run_eval.expected_doc_id({"aqd-siyana.pdf": 4}, "aqd-siyana"), 4)
        self.assertIsNone(run_eval.expected_doc_id({"aqd-siyana.pdf": 4}, "other"))

    def test_questions_file_is_well_formed(self):
        path = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "eval", "questions.json")
        data = json.load(open(path, encoding="utf-8"))
        qs = data["questions"]
        self.assertGreaterEqual(len(qs), 25)
        ids = [q["id"] for q in qs]
        self.assertEqual(len(ids), len(set(ids)))
        for q in qs:
            if q["type"] == "answerable":
                self.assertTrue(q["doc"] and q["gold"])
            else:
                self.assertEqual(q["doc"], "")


if __name__ == "__main__":
    unittest.main()
