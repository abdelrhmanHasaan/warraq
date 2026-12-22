# -*- coding: utf-8 -*-
"""Command line entry points: serve, ingest, ask, stats."""
import argparse
import json
import os
import sys

from .index import Index


def _index(args):
    return Index(args.db)


def cmd_ingest(args):
    from .ingest import Ingestor
    index = _index(args)
    ing = Ingestor(index, data_dir=args.data)
    def progress(ev):
        if ev.get("stage") == "file":
            print("[%d/%d] %s" % (ev["index"] + 1, ev["total"], ev["file"]), flush=True)
        elif ev.get("stage") == "page":
            print("      page %s/%s" % (ev.get("page"), ev.get("pages_total")), flush=True)
    reports = ing.ingest_folder(args.folder, progress=progress)
    ok = sum(1 for r in reports if r["status"] == "indexed")
    for r in reports:
        print("%-28s %-11s pages=%d ocr=%d native=%d conf=%s %sms" % (
            r["name"][:28], r["status"], r["pages_total"], r["ocr_pages"],
            r["native_pages"], r["mean_conf"], r["ms"]))
        for w in r["warnings"]:
            print("    ! " + w)
    print("\n%d indexed, %d total files, %d lines in index" % (ok, len(reports), index.line_count()))
    if args.report:
        with open(args.report, "w", encoding="utf-8") as f:
            json.dump(reports, f, ensure_ascii=False, indent=1)
        print("report -> %s" % args.report)
    return 0


def cmd_ask(args):
    from .answer import ask
    index = _index(args)
    res = ask(index, args.question)
    print(json.dumps(res, ensure_ascii=False, indent=1))
    return 0 if res.get("answered") else 2


def cmd_stats(args):
    index = _index(args)
    print(json.dumps(index.stats(), indent=1, ensure_ascii=False))
    for d in index.docs():
        print("%3d  %-24s %-30s pages=%s" % (d["id"], d["name"][:24], (d["title"] or "")[:30], d["pages"]))
    return 0


def cmd_serve(args):
    from .server import serve
    return serve(args)


def build_parser():
    root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    p = argparse.ArgumentParser(prog="warraq", description="ورّاق — local Arabic document server")
    p.add_argument("--db", default=os.path.join(root, "data", "warraq.db"))
    p.add_argument("--data", default=os.path.join(root, "data"))
    sub = p.add_subparsers(dest="cmd")

    s = sub.add_parser("ingest", help="index a folder")
    s.add_argument("folder")
    s.add_argument("--report", default=None)
    s.set_defaults(func=cmd_ingest)

    s = sub.add_parser("ask", help="ask one question")
    s.add_argument("question")
    s.set_defaults(func=cmd_ask)

    s = sub.add_parser("stats", help="show index statistics")
    s.set_defaults(func=cmd_stats)

    s = sub.add_parser("serve", help="run the web app")
    s.add_argument("--folder", default=os.path.join(root, "corpus"))
    s.add_argument("--port", type=int, default=8765)
    s.add_argument("--host", default="127.0.0.1")
    s.add_argument("--no-ingest", action="store_true")
    s.set_defaults(func=cmd_serve)
    return p


def main(argv=None):
    args = build_parser().parse_args(argv)
    if not getattr(args, "func", None):
        build_parser().print_help()
        return 1
    return args.func(args)
