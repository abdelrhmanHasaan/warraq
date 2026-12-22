# -*- coding: utf-8 -*-
"""Generate a long scanned PDF, to see what a real archive does to ingestion.

    python3 scripts/make_stress_pdf.py --pages 200 --out /tmp/stress-200.pdf

Every page is rendered, then rasterised, so the file has no text layer at all:
the reader has to OCR all of it, exactly like a folder of scans.
"""
import argparse
import os
import subprocess
import sys
import tempfile

import pymupdf

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)
from corpus_source import CORPUS  # noqa: E402

CSS = """
@page { size: A4; margin: 16mm 14mm; }
body { font-family: "Noto Naskh Arabic", serif; direction: rtl; font-size: 13pt; line-height: 1.9 }
h2 { font-size: 15pt; margin: 0 0 6mm 0 }
p { margin: 0 0 4mm 0; text-align: justify }
.page { page-break-after: always }
"""


def build_html(pages):
    blocks = []
    docs = CORPUS
    n = 0
    for d in docs:
        for page in d["pages"]:
            body = []
            for b in page:
                if b[0] in ("h1", "p"):
                    body.append("<p>%s</p>" % b[1])
                elif b[0] == "table":
                    body.append("<p>%s</p>" % " — ".join(" | ".join(r) for r in b[1]))
                elif b[0] == "form":
                    body.append("<p>%s</p>" % " — ".join("%s: %s" % (a, v) for a, v in b[1]))
            blocks.append('<div class="page"><h2>%s — صفحة %d</h2>%s</div>'
                          % (d["title"], n + 1, "".join(body)))
            n += 1
            if n >= pages:
                return "<!doctype html><html dir='rtl'><head><meta charset='utf-8'><style>%s</style></head><body>%s</body></html>" % (CSS, "".join(blocks))
    # repeat the corpus until we reach the requested page count
    i = 0
    while n < pages:
        src = docs[i % len(docs)]
        page = src["pages"][0]
        body = "".join("<p>%s</p>" % b[1] for b in page if b[0] in ("h1", "p"))
        blocks.append('<div class="page"><h2>%s — صفحة %d</h2>%s</div>' % (src["title"], n + 1, body))
        n += 1
        i += 1
    return "<!doctype html><html dir='rtl'><head><meta charset='utf-8'><style>%s</style></head><body>%s</body></html>" % (CSS, "".join(blocks))


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--pages", type=int, default=200)
    ap.add_argument("--out", default="/tmp/stress.pdf")
    ap.add_argument("--dpi", type=int, default=150)
    args = ap.parse_args()

    with tempfile.TemporaryDirectory() as td:
        html = os.path.join(td, "doc.html")
        with open(html, "w", encoding="utf-8") as f:
            f.write(build_html(args.pages))
        tmp_pdf = os.path.join(td, "text.pdf")
        subprocess.run(["google-chrome", "--headless", "--no-sandbox", "--disable-gpu",
                        "--disable-dev-shm-usage", "--no-pdf-header-footer",
                        "--virtual-time-budget=8000", "--print-to-pdf=" + tmp_pdf,
                        "file://" + html], capture_output=True, timeout=600)
        src = pymupdf.open(tmp_pdf)
        out = pymupdf.open()
        n = min(args.pages, len(src))
        for i in range(n):
            pix = src[i].get_pixmap(dpi=args.dpi, colorspace=pymupdf.csGRAY, alpha=False)
            jpg = os.path.join(td, "p.jpg")
            pix.save(jpg, jpg_quality=70)
            page = out.new_page(width=pix.width * 72.0 / args.dpi, height=pix.height * 72.0 / args.dpi)
            page.insert_image(page.rect, filename=jpg)
        out.save(args.out, deflate=True, garbage=4)
        print("wrote %s with %d pages, %.1f MB" % (args.out, n, os.path.getsize(args.out) / 1e6))


if __name__ == "__main__":
    main()
