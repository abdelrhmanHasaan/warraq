# -*- coding: utf-8 -*-
"""Turning a folder of files into indexed pages, with a report per file."""
import hashlib
import os
import time

import pymupdf

from . import ocr
from .index import Index
from .normalize import normalize

PDF_EXT = {".pdf"}
IMAGE_EXT = {".jpg", ".jpeg", ".png", ".tif", ".tiff", ".bmp", ".webp"}
LAYER_TRUST = 0.75          # token agreement a text layer needs before we use it
MIN_PAGE_WORDS = 3
LOW_CONF = 55.0


def sha1_of(path, limit=64 * 1024 * 1024):
    h = hashlib.sha1()
    with open(path, "rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def _title_from(lines, fallback):
    """The first readable line of page one is almost always the title."""
    head = [l for l in lines if l["page_no"] == 1][:4]
    head = [l for l in head if 3 <= len(l["text"].strip()) <= 90
            and ocr.arabic_letter_count(l["text"]) >= 3]
    if not head:
        return fallback
    first = head[0]["text"].strip()
    if first.count(":") == 0:
        return first
    head.sort(key=lambda l: -(l["y1"] - l["y0"]))
    return head[0]["text"].strip()


class Ingestor:
    def __init__(self, index, data_dir="data", dpi=ocr.OCR_DPI):
        self.index = index
        self.data_dir = data_dir
        self.dpi = dpi
        os.makedirs(os.path.join(data_dir, "cache"), exist_ok=True)

    # ------------------------------------------------------------------ files
    def discover(self, folder):
        found = []
        for root, _dirs, files in os.walk(folder):
            for name in sorted(files):
                if name.startswith("."):
                    continue
                found.append(os.path.join(root, name))
        return sorted(found)

    def ingest_folder(self, folder, progress=None):
        reports = []
        files = self.discover(folder)
        for i, path in enumerate(files):
            if progress:
                progress({"stage": "file", "file": os.path.basename(path), "index": i,
                          "total": len(files), "done": i})
            reports.append(self.ingest_file(path, progress=progress))
        return reports

    def ingest_file(self, path, progress=None):
        started = time.time()
        name = os.path.basename(path)
        ext = os.path.splitext(name)[1].lower()
        report = {"name": name, "path": path, "kind": ext.lstrip("."), "status": "failed",
                  "pages_total": 0, "pages_ok": 0, "pages_failed": 0, "native_pages": 0,
                  "ocr_pages": 0, "mean_conf": 0.0, "chars": 0, "ms": 0,
                  "warnings": [], "page_reports": [], "error": None, "doc_id": None,
                  "layer": None, "bytes": 0}

        if ext not in PDF_EXT | IMAGE_EXT:
            report.update(status="unsupported", error="unsupported_file_type")
            report["warnings"].append("نوع الملف غير مدعوم (%s)." % (ext or "بلا امتداد"))
            report["ms"] = int((time.time() - started) * 1000)
            return report

        try:
            report["bytes"] = os.path.getsize(path)
            sha1 = sha1_of(path)
            report["sha1"] = sha1
        except OSError as e:
            report.update(status="failed", error="unreadable: %s" % e)
            return report

        existing = self.index.doc_by_sha(sha1)
        if existing:
            report.update(status="duplicate", doc_id=existing["id"], error=None)
            report["warnings"].append("الملف موجود بالفعل في المكتبة (نفس البصمة).")
            return report

        old = self.index.doc_by_path(os.path.abspath(path))
        if old:
            self.index.delete_document(old["id"])

        try:
            if ext in PDF_EXT:
                pages, lines, report = self._read_pdf(path, report, progress)
            else:
                pages, lines, report = self._read_image(path, report, progress)
        except Exception as e:                       # a damaged file must not stop the run
            report.update(status="failed", error="%s: %s" % (type(e).__name__, e))
            report["ms"] = int((time.time() - started) * 1000)
            report["warnings"].append("تعذر فتح الملف أو قراءته.")
            return report

        words_total = sum(len(normalize(l["text"]).split()) for l in lines)
        report["chars"] = sum(len(l["text"]) for l in lines)
        if not pages or words_total < 3:
            report.update(status="failed", error="no_readable_text")
            report["warnings"].append("لم يُقرأ نص كافٍ من الملف (%d كلمة)." % words_total)
            report["ms"] = int((time.time() - started) * 1000)
            return report

        report["pages_total"] = len(pages)
        report["pages_ok"] = sum(1 for p in pages if p["lines"] > 0)
        report["pages_failed"] = len(pages) - report["pages_ok"]
        report["native_pages"] = sum(1 for p in pages if p["method"] == "native")
        report["ocr_pages"] = sum(1 for p in pages if p["method"] == "ocr")
        confs = [p["conf"] for p in pages if p["method"] == "ocr" and p["conf"]]
        report["mean_conf"] = round(sum(confs) / len(confs), 1) if confs else 0.0
        report["status"] = "indexed"

        title = _title_from(lines, os.path.splitext(name)[0])
        meta = {"path": os.path.abspath(path), "sha1": sha1, "name": name, "title": title,
                "kind": report["kind"], "pages": len(pages), "status": "indexed",
                "added_at": time.time(), "report": report}
        report["doc_id"] = self.index.add_document(meta, pages, lines)
        report["title"] = title
        report["ms"] = int((time.time() - started) * 1000)
        if progress:
            progress({"stage": "indexed", "file": name, "pages": len(pages)})
        return report

    # ------------------------------------------------------------------- pdfs
    def _read_pdf(self, path, report, progress):
        doc = pymupdf.open(path)
        if doc.needs_pass:
            doc.close()
            raise RuntimeError("ملف محمي بكلمة سر")
        pages, lines = [], []
        layer_trust = None
        for i, page in enumerate(doc):
            page_no = i + 1
            if progress:
                progress({"stage": "page", "page": page_no, "pages_total": len(doc)})
            entry = {"page_no": page_no, "method": "ocr", "conf": 0.0, "width": 0,
                     "height": 0, "lines": 0, "ms": 0, "note": ""}
            page_lines = []
            text = page.get_text("text")
            if ocr.has_usable_text(text):
                if layer_trust is None:
                    probe = ocr.native_lines(page)
                    agreement = ocr.layer_agreement(page, probe)
                    layer_trust = agreement >= LAYER_TRUST
                    report["layer"] = {"agreement": agreement, "trusted": layer_trust}
                    if not layer_trust:
                        report["warnings"].append(
                            "طبقة النص في الملف لا تطابق الصفحة (تطابق %.0f%%)، فقُرئت الصفحات بالتصوير الضوئي."
                            % (agreement * 100))
                if layer_trust:
                    page_lines = ocr.native_lines(page)
                    entry["method"] = "native"
                    entry["conf"] = 99.0
                    entry["width"] = int(page.rect.width)
                    entry["height"] = int(page.rect.height)
            if not page_lines:
                t0 = time.time()
                img = ocr.render_pdf_page(page, dpi=self.dpi)
                res = ocr.ocr_image(img)
                entry.update(method="ocr", conf=res["mean_conf"], width=res["width"],
                             height=res["height"], ms=int((time.time() - t0) * 1000))
                page_lines = res["lines"]
                if res["notes"]:
                    entry["note"] = "; ".join(res["notes"])
                    report["warnings"].append("صفحة %d: %s." % (page_no, entry["note"]))
                if res["mean_conf"] and res["mean_conf"] < LOW_CONF and page_lines:
                    report["warnings"].append(
                        "صفحة %d: ثقة القراءة منخفضة (%.0f)." % (page_no, res["mean_conf"]))
            entry["lines"] = len(page_lines)
            if len(page_lines) == 0 or sum(len(l["text"].split()) for l in page_lines) < MIN_PAGE_WORDS:
                report["warnings"].append("صفحة %d: لم يُقرأ منها نص يُذكر." % page_no)
            for k, l in enumerate(page_lines, start=1):
                nb = l["norm_bbox"]
                lines.append({"page_no": page_no, "line_no": k, "text": l["text"],
                              "x0": nb[0], "y0": nb[1], "x1": nb[2], "y1": nb[3],
                              "conf": l["conf"]})
            report["page_reports"].append(entry)
            pages.append(entry)
        doc.close()
        return pages, lines, report

    # ----------------------------------------------------------------- images
    def _read_image(self, path, report, progress):
        if progress:
            progress({"stage": "page", "page": 1, "pages_total": 1})
        img, exif = ocr.load_image(path)
        t0 = time.time()
        res = ocr.ocr_image(img)
        entry = {"page_no": 1, "method": "ocr", "conf": res["mean_conf"], "width": res["width"],
                 "height": res["height"], "lines": len(res["lines"]), "ms": int((time.time() - t0) * 1000),
                 "note": "; ".join(res["notes"])}
        if exif and exif != 1:
            entry["note"] = ("; ".join(filter(None, [entry["note"],
                          "EXIF orientation %s applied" % exif])))
            report["warnings"].append("صورة ملتقطة بالهاتف: طُبِّق اتجاه EXIF (%s)." % exif)
        if res["notes"]:
            report["warnings"].append("صفحة 1: %s." % "; ".join(res["notes"]))
        if res["mean_conf"] and res["mean_conf"] < LOW_CONF:
            report["warnings"].append("صفحة 1: ثقة القراءة منخفضة (%.0f)." % res["mean_conf"])
        lines = []
        for k, l in enumerate(res["lines"], start=1):
            nb = l["norm_bbox"]
            lines.append({"page_no": 1, "line_no": k, "text": l["text"],
                          "x0": nb[0], "y0": nb[1], "x1": nb[2], "y1": nb[3], "conf": l["conf"]})
        if not lines:
            report["warnings"].append("صفحة 1: لم يُقرأ منها نص يُذكر.")
        report["page_reports"].append(entry)
        return [entry], lines, report
