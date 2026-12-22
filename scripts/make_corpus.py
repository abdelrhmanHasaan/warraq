# -*- coding: utf-8 -*-
"""Render the authored corpus into real files: PDFs, scans and phone photographs.

Run:  python3 scripts/make_corpus.py
Needs: google-chrome (HTML -> PDF), PyMuPDF, Pillow, numpy.
Writes corpus/pdf/, corpus/photo/, corpus/truth/, corpus/manifest.json
"""
import json, os, subprocess, sys, tempfile, shutil
import numpy as np
import pymupdf
from PIL import Image, ImageFilter
sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
from corpus_source import CORPUS

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT_PDF = os.path.join(ROOT, "corpus", "pdf")
OUT_PHOTO = os.path.join(ROOT, "corpus", "photo")
OUT_TRUTH = os.path.join(ROOT, "eval", "truth")

CSS = """
@page { size: A4; margin: 20mm 18mm; }
body { font-family: "Noto Naskh Arabic", "Noto Sans Arabic", serif; direction: rtl;
       font-size: 12.5pt; line-height: 1.95; color: #111; }
h1 { font-size: 17pt; margin: 0 0 10mm 0; font-weight: bold; }
p { margin: 0 0 4.2mm 0; text-align: justify; }
table { border-collapse: collapse; width: 92%; margin: 5mm auto 6mm auto; font-size: 11pt; }
td, th { border: 1px solid #333; padding: 2.2mm 3mm; }
th { background: #eee; }
.page { page-break-after: always; }
.page:last-child { page-break-after: auto; }
.form td:first-child { width: 38%; background: #f4f4f4; }
"""

def esc(s):
    return (s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;"))

def block_html(b):
    kind = b[0]
    if kind == "h1":
        return "<h1>%s</h1>" % esc(b[1])
    if kind == "p":
        return "<p>%s</p>" % esc(b[1])
    if kind == "table":
        rows = b[1]
        head = "".join("<th>%s</th>" % esc(c) for c in rows[0])
        body = "".join("<tr>%s</tr>" % "".join("<td>%s</td>" % esc(c) for c in r) for r in rows[1:])
        return "<table><tr>%s</tr>%s</table>" % (head, body)
    if kind == "form":
        body = "".join("<tr><td>%s</td><td>%s</td></tr>" % (esc(a), esc(v)) for a, v in b[1])
        return '<table class="form">%s</table>' % body
    raise ValueError(kind)

def doc_html(doc):
    pages = []
    for page in doc["pages"]:
        pages.append('<div class="page">%s</div>' % "".join(block_html(b) for b in page))
    return ("<!doctype html><html dir=\"rtl\" lang=\"ar\"><head><meta charset=\"utf-8\">"
            "<title>%s</title><style>%s</style></head><body>%s</body></html>"
            % (esc(doc["title"]), CSS, "".join(pages)))

def doc_markdown(doc):
    """The same document as Markdown, for the word-processor export path."""
    out = []
    for page in doc["pages"]:
        for b in page:
            if b[0] == "h1":
                out.append("# " + b[1])
            elif b[0] == "p":
                out.append(b[1])
            elif b[0] == "table":
                rows = b[1]
                out.append("| " + " | ".join(rows[0]) + " |")
                out.append("|" + "|".join(["---"] * len(rows[0])) + "|")
                for r in rows[1:]:
                    out.append("| " + " | ".join(r) + " |")
            elif b[0] == "form":
                for a, v in b[1]:
                    out.append("- %s: %s" % (a, v))
    return "\n\n".join(out) + "\n"


def html_to_pdf_wordprocessor(doc, out_pdf):
    """A document exported from a word processor: pandoc -> DOCX -> LibreOffice PDF."""
    with tempfile.TemporaryDirectory() as td:
        md = os.path.join(td, "doc.md")
        with open(md, "w", encoding="utf-8") as f:
            f.write(doc_markdown(doc))
        docx = os.path.join(td, "doc.docx")
        r = subprocess.run(["pandoc", md, "-f", "markdown", "-t", "docx", "-o", docx],
                           capture_output=True, text=True, timeout=180)
        if not os.path.exists(docx):
            raise RuntimeError("pandoc failed: %s" % (r.stderr or "")[-400:])
        subprocess.run(["soffice", "--headless", "--convert-to", "pdf",
                        "--outdir", td, docx], capture_output=True, text=True, timeout=240)
        made = os.path.join(td, "doc.pdf")
        if not os.path.exists(made):
            raise RuntimeError("libreoffice failed")
        shutil.copyfile(made, out_pdf)


def html_to_pdf(html, out_pdf):
    with tempfile.TemporaryDirectory() as td:
        html_path = os.path.join(td, "doc.html")
        with open(html_path, "w", encoding="utf-8") as f:
            f.write(html)
        cmd = ["google-chrome", "--headless", "--no-sandbox", "--disable-gpu",
               "--disable-dev-shm-usage", "--no-pdf-header-footer",
               "--virtual-time-budget=4000", "--print-to-pdf=" + out_pdf,
               "file://" + html_path]
        r = subprocess.run(cmd, capture_output=True, text=True, timeout=180)
        if not os.path.exists(out_pdf) or os.path.getsize(out_pdf) < 1000:
            raise RuntimeError("chrome failed: %s" % (r.stderr[-600:]))

def page_images(pdf_path, dpi=200):
    """Render every PDF page to a grayscale PIL image at `dpi`."""
    out = []
    d = pymupdf.open(pdf_path)
    for page in d:
        pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
        img = Image.frombytes("L", (pix.width, pix.height), pix.samples)
        out.append(img)
    d.close()
    return out

def degrade(img, seed=0, quality=74):
    """Make a rendered page look like a phone photo of paper."""
    rng = np.random.default_rng(seed)
    a = np.asarray(img).astype(np.float32)
    h, w = a.shape
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    # uneven lighting: a soft diagonal gradient
    g = 0.86 + 0.16 * (xx / w) * (yy / h) ** 0.5
    a = a * g
    a = a + rng.normal(0, 3.1, a.shape)
    im = Image.fromarray(np.clip(a, 0, 255).astype(np.uint8), "L")
    im = im.rotate(-1.1, resample=Image.BICUBIC, fillcolor=246, expand=False)
    im = im.filter(ImageFilter.GaussianBlur(0.45))
    return im.convert("RGB"), quality

def save_image_pdf(images, out_pdf, quality=76):
    doc = pymupdf.open()
    with tempfile.TemporaryDirectory() as td:
        for i, img in enumerate(images):
            jp = os.path.join(td, "p%03d.jpg" % i)
            img.save(jp, "JPEG", quality=quality, optimize=True)
            w, h = img.size
            # 200 dpi -> points
            page = doc.new_page(width=w * 72.0 / 200.0, height=h * 72.0 / 200.0)
            page.insert_image(page.rect, filename=jp)
        doc.save(out_pdf, deflate=True, garbage=4)
    doc.close()

def truth_for(doc):
    pages = []
    for page in doc["pages"]:
        lines = []
        for b in page:
            if b[0] in ("h1", "p"):
                lines.append(b[1])
            elif b[0] == "table":
                for row in b[1]:
                    lines.append(" | ".join(row))
            elif b[0] == "form":
                for a, v in b[1]:
                    lines.append("%s: %s" % (a, v))
        pages.append(lines)
    return {"id": doc["id"], "title": doc["title"], "kind": doc["kind"], "pages": pages}

def main():
    for p in (OUT_PDF, OUT_PHOTO, OUT_TRUTH):
        os.makedirs(p, exist_ok=True)
    manifest = []
    for i, doc in enumerate(CORPUS):
        tmp_pdf = os.path.join(OUT_PDF, doc["id"] + ".pdf")
        kind = doc["kind"]
        if kind == "native":
            html_to_pdf_wordprocessor(doc, tmp_pdf)
        else:
            html_to_pdf(doc_html(doc), tmp_pdf)
        if kind == "scanned":
            imgs = page_images(tmp_pdf, dpi=200)
            save_image_pdf(imgs, tmp_pdf, quality=78)
            target = tmp_pdf
        elif kind in ("native", "native_chrome"):
            target = tmp_pdf
        elif kind in ("photo_rotated", "photo_exif"):
            imgs = page_images(tmp_pdf, dpi=190)
            rgb, q = degrade(imgs[0], seed=i)
            rot = rgb.rotate(90, expand=True)   # pixels turned on their side
            name = doc["id"] + ".jpg"
            target = os.path.join(OUT_PHOTO, name)
            if kind == "photo_exif":
                exif = Image.Exif()
                exif[0x0112] = 6            # "rotate 90 CW to display"
                exif[0x010F] = "PhoneCam"
                exif[0x0110] = "SM-A525F"
                rot.save(target, "JPEG", quality=q, exif=exif)
            else:
                rot.save(target, "JPEG", quality=q)
            os.remove(tmp_pdf)
        else:
            raise ValueError(kind)
        with open(os.path.join(OUT_TRUTH, doc["id"] + ".json"), "w", encoding="utf-8") as f:
            json.dump(truth_for(doc), f, ensure_ascii=False, indent=1)
        manifest.append({"id": doc["id"], "title": doc["title"], "kind": kind,
                         "file": os.path.relpath(target, ROOT), "pages": len(doc["pages"])})
        print("ok  %-18s %-14s %s" % (doc["id"], kind, os.path.basename(target)))

    # one deliberately damaged file, to prove per-file error reporting
    src = os.path.join(OUT_PDF, "laiha-ijazat.pdf")
    bad = os.path.join(OUT_PDF, "ijaza-mahzuma.pdf")
    data = open(src, "rb").read()
    open(bad, "wb").write(data[: int(len(data) * 0.42)])
    manifest.append({"id": "ijaza-mahzuma", "title": "ملف تالف (اختبار)", "kind": "corrupt",
                     "file": os.path.relpath(bad, ROOT), "pages": 0})
    with open(os.path.join(ROOT, "corpus", "manifest.json"), "w", encoding="utf-8") as f:
        json.dump({"documents": manifest}, f, ensure_ascii=False, indent=1)
    print("manifest: %d entries" % len(manifest))

if __name__ == "__main__":
    main()
