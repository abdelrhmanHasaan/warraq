# -*- coding: utf-8 -*-
"""The local HTTP app: upload, ingest progress, search, ask, page viewer."""
import json
import mimetypes
import os
import posixpath
import queue
import re
import shutil
import threading
import time
import traceback
import urllib.parse
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pymupdf
from PIL import Image, ImageOps

from . import ocr
from .answer import ask
from .index import Index
from .ingest import Ingestor
from .normalize import STEP_ORDER, content_terms, normalize

WEB_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "web")
BASE_DPI = 150


class Jobs:
    """One worker thread; progress is read straight off the running report."""

    def __init__(self, ingestor):
        self.ingestor = ingestor
        self.q = queue.Queue()
        self.lock = threading.Lock()
        self.active = None
        self.recent = []
        self.thread = threading.Thread(target=self._run, daemon=True)
        self.thread.start()

    def submit(self, path):
        job = {"id": "%d-%s" % (int(time.time() * 1000), os.path.basename(path)),
               "name": os.path.basename(path), "path": path, "status": "queued",
               "stage": "queued", "pages_total": 0, "pages_done": 0, "started": time.time(),
               "ms": 0, "warnings": [], "doc_id": None, "error": None}
        with self.lock:
            self.recent.insert(0, job)
            del self.recent[40:]
        self.q.put(job)
        return job

    def snapshot(self):
        with self.lock:
            return {"active": dict(self.active) if self.active else None,
                    "recent": [dict(j) for j in self.recent[:12]]}

    def _run(self):
        while True:
            job = self.q.get()
            with self.lock:
                self.active = job
            job["status"] = "running"
            job["stage"] = "open"
            try:
                report = self.ingestor.ingest_file(job["path"], progress=self._progress(job))
                job.update(status=report["status"], error=report.get("error"),
                           warnings=report.get("warnings", []), doc_id=report.get("doc_id"),
                           pages_total=report.get("pages_total", 0),
                           pages_done=report.get("pages_total", 0), ms=report.get("ms", 0),
                           mean_conf=report.get("mean_conf"), title=report.get("title"),
                           ocr_pages=report.get("ocr_pages", 0),
                           native_pages=report.get("native_pages", 0), stage="done")
            except Exception as e:
                job.update(status="failed", stage="done", error="%s: %s" % (type(e).__name__, e),
                           warnings=[traceback.format_exc().splitlines()[-1]])
            with self.lock:
                self.active = None
            self.q.task_done()

    def _progress(self, job):
        def cb(ev):
            if ev.get("stage") == "page":
                job["pages_total"] = ev.get("pages_total") or job["pages_total"]
                job["pages_done"] = max(0, (ev.get("page") or 1) - 1)
                job["stage"] = "reading page %s" % ev.get("page")
            elif ev.get("stage") == "indexed":
                job["stage"] = "writing index"
        return cb


class App:
    def __init__(self, index, ingestor, jobs, folder, data_dir, eval_path=None):
        self.index = index
        self.ingestor = ingestor
        self.jobs = jobs
        self.folder = folder
        self.data_dir = data_dir
        self.eval_path = eval_path or os.path.join(os.path.dirname(WEB_DIR), "eval", "results.json")
        self.cache = os.path.join(data_dir, "cache")
        os.makedirs(self.cache, exist_ok=True)
        os.makedirs(os.path.join(data_dir, "inbox"), exist_ok=True)

    # ------------------------------------------------------------------ views
    def docs(self):
        out = []
        for d in self.index.docs():
            rep = json.loads(d["report"] or "{}")
            out.append({"id": d["id"], "name": d["name"], "title": d["title"],
                        "kind": d["kind"], "pages": d["pages"], "status": d["status"],
                        "ocr_pages": rep.get("ocr_pages", 0), "native_pages": rep.get("native_pages", 0),
                        "mean_conf": rep.get("mean_conf", 0), "chars": rep.get("chars", 0),
                        "warnings": rep.get("warnings", []), "layer": rep.get("layer"),
                        "ms": rep.get("ms", 0), "bytes": rep.get("bytes", 0),
                        "page_reports": rep.get("page_reports", [])})
        return out

    def stats(self):
        s = self.index.stats()
        s["normalization"] = STEP_ORDER
        s["ocr_engine"] = ocr.tesseract_version()
        ev = None
        if os.path.exists(self.eval_path):
            try:
                ev = json.load(open(self.eval_path, encoding="utf-8"))
            except Exception:
                ev = None
        if ev:
            s["evaluation"] = ev.get("summary")
            s["normalisation_delta"] = ev.get("normalisation")
        return s

    def page_png(self, doc_id, page_no, scale=1.4):
        doc = self.index.doc(doc_id)
        if not doc:
            return None
        key = "%s_%s_%s.png" % (doc["sha1"][:12], page_no, str(scale).replace(".", "_"))
        path = os.path.join(self.cache, key)
        if os.path.exists(path):
            return path
        src = doc["path"]
        if src.lower().endswith(".pdf"):
            pdf = pymupdf.open(src)
            if page_no < 1 or page_no > len(pdf):
                pdf.close()
                return None
            pix = pdf[page_no - 1].get_pixmap(matrix=pymupdf.Matrix(BASE_DPI * scale / 72,
                                                                    BASE_DPI * scale / 72),
                                              alpha=False)
            pix.save(path)
            pdf.close()
        else:
            img = ImageOps.exif_transpose(Image.open(src)).convert("RGB")
            w = int(img.width * min(1.0, 1800.0 / img.width) * max(0.3, scale))
            img.resize((w, int(img.height * w / img.width)), Image.LANCZOS).save(path, "PNG")
        return path


def make_handler(app):
    class Handler(BaseHTTPRequestHandler):
        server_version = "warraq/1.0"

        def log_message(self, fmt, *args):
            pass

        # ------------------------------------------------------------ helpers
        def _send(self, code, body, ctype="application/json; charset=utf-8", extra=None):
            if isinstance(body, str):
                body = body.encode("utf-8")
            self.send_response(code)
            self.send_header("Content-Type", ctype)
            self.send_header("Content-Length", str(len(body)))
            self.send_header("Cache-Control", "no-store")
            for k, v in (extra or {}).items():
                self.send_header(k, v)
            self.end_headers()
            try:
                self.wfile.write(body)
            except BrokenPipeError:
                pass

        def _json(self, obj, code=200):
            self._send(code, json.dumps(obj, ensure_ascii=False))

        def _file(self, path, ctype=None):
            if not os.path.exists(path):
                return self._send(404, "not found", "text/plain; charset=utf-8")
            ctype = ctype or mimetypes.guess_type(path)[0] or "application/octet-stream"
            with open(path, "rb") as f:
                data = f.read()
            self._send(200, data, ctype)

        # -------------------------------------------------------------- verbs
        def do_GET(self):
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                if path in ("/", "/index.html"):
                    return self._file(os.path.join(WEB_DIR, "index.html"), "text/html; charset=utf-8")
                if path in ("/showcase", "/showcase.html"):
                    return self._file(os.path.join(WEB_DIR, "showcase.html"), "text/html; charset=utf-8")
                if path.startswith("/static/"):
                    name = posixpath.basename(path)
                    return self._file(os.path.join(WEB_DIR, name))
                if path == "/api/stats":
                    return self._json(app.stats())
                if path == "/api/docs":
                    return self._json({"documents": app.docs()})
                if path == "/api/jobs":
                    return self._json(app.jobs.snapshot())
                if path == "/api/search":
                    q = (qs.get("q") or [""])[0]
                    limit = int((qs.get("limit") or ["25"])[0])
                    return self._json(search(app.index, q, limit))
                if path.startswith("/api/page/") and path.endswith(".png"):
                    parts = path[len("/api/page/"):-4].split("/")
                    doc_id, page_no = int(parts[0]), int(parts[1])
                    scale = float((qs.get("scale") or ["1.4"])[0])
                    p = app.page_png(doc_id, page_no, scale)
                    if not p:
                        return self._send(404, "no page", "text/plain; charset=utf-8")
                    return self._file(p, "image/png")
                if path.startswith("/api/page/") and path.endswith("/lines"):
                    parts = path[len("/api/page/"):-len("/lines")].split("/")
                    doc_id, page_no = int(parts[0]), int(parts[1])
                    rows = app.index.page_lines(doc_id, page_no)
                    return self._json({"page": page_no, "lines": [
                        {"line_no": r["line_no"], "text": r["text"], "conf": r["conf"],
                         "bbox": [r["x0"], r["y0"], r["x1"], r["y1"]]} for r in rows]})
                if path == "/api/normalization":
                    return self._json(normalisation_demo(app.index))
                if path.startswith("/api/doc/"):
                    doc_id = int(path[len("/api/doc/"):])
                    doc = app.index.doc(doc_id)
                    if not doc:
                        return self._json({"error": "not found"}, 404)
                    return self._json({"document": dict(doc),
                                       "pages": [dict(p) for p in app.index.pages(doc_id)]})
                return self._send(404, "not found", "text/plain; charset=utf-8")
            except Exception as e:
                return self._json({"error": "%s: %s" % (type(e).__name__, e)}, 500)

        def do_POST(self):
            parsed = urllib.parse.urlparse(self.path)
            path = urllib.parse.unquote(parsed.path)
            qs = urllib.parse.parse_qs(parsed.query)
            try:
                length = int(self.headers.get("Content-Length") or 0)
                raw = self.rfile.read(length) if length else b""
                if path == "/api/ask":
                    data = json.loads(raw or b"{}")
                    q = (data.get("question") or "").strip()
                    if not q:
                        return self._json({"error": "empty question"}, 400)
                    return self._json(ask(app.index, q))
                if path == "/api/upload":
                    name = os.path.basename((qs.get("name") or ["upload"])[0])
                    name = re.sub(r"[^\w\u0600-\u06FF.\- ]", "_", name) or "upload"
                    dest = os.path.join(app.data_dir, "inbox", name)
                    with open(dest, "wb") as f:
                        f.write(raw)
                    job = app.jobs.submit(dest)
                    return self._json({"job": job})
                if path == "/api/ingest":
                    if not os.path.isdir(app.folder):
                        return self._json({"error": "folder missing"}, 400)
                    n = 0
                    for p in app.ingestor.discover(app.folder):
                        app.jobs.submit(p)
                        n += 1
                    return self._json({"queued": n})
                return self._json({"error": "not found"}, 404)
            except Exception as e:
                return self._json({"error": "%s: %s" % (type(e).__name__, e)}, 500)

    return Handler


def search(index, q, limit=25):
    terms = content_terms(q)
    if not terms:
        return {"query": q, "terms": [], "hits": []}
    from .normalize import variants
    groups = {t: variants(t) for t in terms}
    expr = " OR ".join('"%s"' % v for vs in groups.values() for v in sorted(vs))
    rows = index.search(expr, limit=limit)
    docs = {d["id"]: d for d in index.docs()}
    hits = []
    for r in rows:
        d = docs.get(r["doc_id"])
        if not d:
            continue
        hits.append({"doc_id": r["doc_id"], "doc": d["name"], "title": d["title"],
                     "page": r["page_no"], "line_no": r["line_no"], "text": r["text"],
                     "conf": r["conf"], "score": round(r["score"], 3),
                     "bbox": [r["x0"], r["y0"], r["x1"], r["y1"]]})
    return {"query": q, "terms": terms, "hits": hits}


def normalisation_demo(index):
    """A few real pairs from the corpus, shown raw and normalised."""
    samples = []
    rows = index.conn().execute(
        "SELECT text, norm FROM lines WHERE norm != text LIMIT 200").fetchall()
    for r in rows:
        if len(samples) >= 6:
            break
        if any(ch in r["text"] for ch in "\u064b\u064c\u064d\u064e\u064f\u0650\u0651\u0652\u0623\u0625\u0622\u0629\u0649\u0624\u0626\u0621"):
            samples.append({"raw": r["text"][:90], "norm": r["norm"][:90]})
    return {"steps": STEP_ORDER, "samples": samples}


def serve(args):
    data_dir = args.data
    os.makedirs(data_dir, exist_ok=True)
    index = Index(args.db)
    ingestor = Ingestor(index, data_dir=data_dir)
    jobs = Jobs(ingestor)
    app = App(index, ingestor, jobs, args.folder, data_dir)
    httpd = ThreadingHTTPServer((args.host, args.port), make_handler(app))
    print("ورّاق — http://%s:%d" % (args.host, args.port))
    print("corpus: %s   index: %s   documents: %d" % (args.folder, args.db, len(index.docs())))
    if not args.no_ingest and os.path.isdir(args.folder):
        threading.Thread(target=lambda: [jobs.submit(p) for p in ingestor.discover(args.folder)],
                         daemon=True).start()
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nbye")
    return 0
