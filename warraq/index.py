# -*- coding: utf-8 -*-
"""SQLite + FTS5 index: one row per line, so a hit is a place on a page."""
import json
import math
import os
import sqlite3
import threading

from .normalize import normalize, words, variants

SCHEMA = """
PRAGMA journal_mode=WAL;
CREATE TABLE IF NOT EXISTS docs(
  id INTEGER PRIMARY KEY,
  path TEXT UNIQUE, sha1 TEXT, name TEXT, title TEXT, kind TEXT,
  pages INTEGER, status TEXT, report TEXT, added_at REAL, updated_at REAL);
CREATE TABLE IF NOT EXISTS pages(
  doc_id INTEGER, page_no INTEGER, method TEXT, conf REAL, width INTEGER,
  height INTEGER, lines INTEGER, ms INTEGER, note TEXT,
  PRIMARY KEY(doc_id, page_no));
CREATE TABLE IF NOT EXISTS lines(
  id INTEGER PRIMARY KEY, doc_id INTEGER, page_no INTEGER, line_no INTEGER,
  text TEXT, norm TEXT, x0 REAL, y0 REAL, x1 REAL, y1 REAL, conf REAL);
CREATE INDEX IF NOT EXISTS idx_lines_doc ON lines(doc_id, page_no, line_no);
CREATE VIRTUAL TABLE IF NOT EXISTS lines_fts USING fts5(norm, content='lines', content_rowid='id');
CREATE VIRTUAL TABLE IF NOT EXISTS lines_raw USING fts5(text, content='lines', content_rowid='id');
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


class Index:
    def __init__(self, path):
        self.path = path
        os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
        self._local = threading.local()
        with self.conn() as c:
            c.executescript(SCHEMA)

    def conn(self):
        c = getattr(self._local, "conn", None)
        if c is None:
            c = sqlite3.connect(self.path, timeout=30, check_same_thread=False)
            c.row_factory = sqlite3.Row
            c.execute("PRAGMA foreign_keys=ON")
            self._local.conn = c
        return c

    # ---------------------------------------------------------------- writing
    def add_document(self, meta, pages, lines):
        c = self.conn()
        cur = c.execute(
            "INSERT INTO docs(path, sha1, name, title, kind, pages, status, report, added_at, updated_at)"
            " VALUES(?,?,?,?,?,?,?,?,?,?)",
            (meta["path"], meta["sha1"], meta["name"], meta["title"], meta["kind"],
             meta["pages"], meta["status"], json.dumps(meta.get("report", {}), ensure_ascii=False),
             meta["added_at"], meta["added_at"]))
        doc_id = cur.lastrowid
        for p in pages:
            c.execute("INSERT INTO pages(doc_id,page_no,method,conf,width,height,lines,ms,note)"
                      " VALUES(?,?,?,?,?,?,?,?,?)",
                      (doc_id, p["page_no"], p["method"], p["conf"], p["width"], p["height"],
                       p["lines"], p["ms"], p.get("note", "")))
        for l in lines:
            c.execute("INSERT INTO lines(doc_id,page_no,line_no,text,norm,x0,y0,x1,y1,conf)"
                      " VALUES(?,?,?,?,?,?,?,?,?,?)",
                      (doc_id, l["page_no"], l["line_no"], l["text"], normalize(l["text"]),
                       l["x0"], l["y0"], l["x1"], l["y1"], l["conf"]))
        c.execute("INSERT INTO lines_fts(rowid, norm) SELECT id, norm FROM lines WHERE doc_id=?", (doc_id,))
        c.execute("INSERT INTO lines_raw(rowid, text) SELECT id, text FROM lines WHERE doc_id=?", (doc_id,))
        c.commit()
        return doc_id

    def delete_document(self, doc_id):
        c = self.conn()
        c.execute("DELETE FROM lines_fts WHERE rowid IN (SELECT id FROM lines WHERE doc_id=?)", (doc_id,))
        c.execute("DELETE FROM lines_raw WHERE rowid IN (SELECT id FROM lines WHERE doc_id=?)", (doc_id,))
        c.execute("DELETE FROM lines WHERE doc_id=?", (doc_id,))
        c.execute("DELETE FROM pages WHERE doc_id=?", (doc_id,))
        c.execute("DELETE FROM docs WHERE id=?", (doc_id,))
        c.commit()

    # ---------------------------------------------------------------- reading
    def doc_by_sha(self, sha1):
        return self.conn().execute("SELECT * FROM docs WHERE sha1=?", (sha1,)).fetchone()

    def doc(self, doc_id):
        return self.conn().execute("SELECT * FROM docs WHERE id=?", (doc_id,)).fetchone()

    def doc_by_path(self, path):
        return self.conn().execute("SELECT * FROM docs WHERE path=?", (path,)).fetchone()

    def docs(self):
        return self.conn().execute("SELECT * FROM docs ORDER BY id").fetchall()

    def pages(self, doc_id):
        return self.conn().execute("SELECT * FROM pages WHERE doc_id=? ORDER BY page_no", (doc_id,)).fetchall()

    def page_lines(self, doc_id, page_no):
        return self.conn().execute(
            "SELECT * FROM lines WHERE doc_id=? AND page_no=? ORDER BY line_no", (doc_id, page_no)).fetchall()

    def line(self, line_id):
        return self.conn().execute("SELECT * FROM lines WHERE id=?", (line_id,)).fetchone()

    def line_count(self):
        return self.conn().execute("SELECT count(*) c FROM lines").fetchone()["c"]

    def token_count(self):
        row = self.conn().execute("SELECT sum(length(norm)-length(replace(norm,' ',''))+1) t FROM lines").fetchone()
        return int(row["t"] or 0)

    def search(self, match_expr, limit=80, table="lines_fts", column="norm"):
        sql = ("SELECT l.id, l.doc_id, l.page_no, l.line_no, l.text, l.norm,"
               " l.x0, l.y0, l.x1, l.y1, l.conf, -bm25(%s) AS score"
               " FROM %s JOIN lines l ON l.id = %s.rowid"
               " WHERE %s MATCH ? ORDER BY score DESC LIMIT ?" % (table, table, table, table))
        try:
            rows = self.conn().execute(sql, (match_expr, limit)).fetchall()
        except sqlite3.OperationalError:
            return []
        return rows

    def df(self, terms):
        """Document frequency (in lines) for a set of surface variants."""
        c = self.conn()
        out = {}
        for t in terms:
            expr = '"%s"' % t.replace('"', "")
            try:
                n = c.execute("SELECT count(*) c FROM lines_fts WHERE lines_fts MATCH ?", (expr,)).fetchone()["c"]
            except sqlite3.OperationalError:
                n = 0
            out[t] = n
        return out

    def stats(self):
        c = self.conn()
        docs = c.execute("SELECT count(*) c FROM docs").fetchone()["c"]
        pages = c.execute("SELECT count(*) c FROM pages").fetchone()["c"]
        lines = c.execute("SELECT count(*) c FROM lines").fetchone()["c"]
        ocr = c.execute("SELECT count(*) c FROM pages WHERE method='ocr'").fetchone()["c"]
        native = c.execute("SELECT count(*) c FROM pages WHERE method='native'").fetchone()["c"]
        conf = c.execute("SELECT avg(conf) a FROM pages WHERE method='ocr'").fetchone()["a"]
        failed = c.execute("SELECT count(*) c FROM docs WHERE status!='indexed'").fetchone()["c"]
        return {"documents": docs, "pages": pages, "lines": lines, "ocr_pages": ocr,
                "native_pages": native, "mean_ocr_conf": round(conf or 0, 1),
                "tokens": self.token_count(), "failed_documents": failed,
                "db_bytes": os.path.getsize(self.path) if os.path.exists(self.path) else 0}

    def set_meta(self, k, v):
        c = self.conn()
        c.execute("INSERT INTO meta(k,v) VALUES(?,?) ON CONFLICT(k) DO UPDATE SET v=excluded.v", (k, json.dumps(v, ensure_ascii=False)))
        c.commit()

    def get_meta(self, k, default=None):
        row = self.conn().execute("SELECT v FROM meta WHERE k=?", (k,)).fetchone()
        return json.loads(row["v"]) if row else default
