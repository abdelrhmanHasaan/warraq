# -*- coding: utf-8 -*-
"""Reading pages: native PDF text where it exists, Tesseract where it does not.

Everything here is local. Tesseract is the only OCR engine that ships an Arabic
model small enough to vendor (1.4 MB, tessdata_fast) and that runs on one core
without a Python ML stack; see README for the comparison that led here.
"""
import os
import re
import subprocess
import tempfile
import time

import numpy as np
import pymupdf
from PIL import Image, ImageOps

from .normalize import normalize

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
DEFAULT_TESSDATA = os.path.join(ROOT, "models", "tessdata")
OCR_DPI = 300
MIN_NATIVE_ARABIC = 25      # letters of Arabic needed to trust a text layer
MIN_WORDS = 4
LOW_CONF = 62.0

ARABIC_LETTERS = set(chr(c) for c in range(0x0621, 0x064B))


def tessdata_dir():
    d = os.environ.get("WARRAQ_TESSDATA", DEFAULT_TESSDATA)
    if not os.path.exists(os.path.join(d, "ara.traineddata")):
        raise RuntimeError("Arabic OCR model missing at %s/ara.traineddata" % d)
    return d


def tesseract_version():
    try:
        out = subprocess.run(["tesseract", "--version"], capture_output=True, text=True, timeout=30)
        return (out.stdout or out.stderr).splitlines()[0].strip()
    except Exception:
        return "unavailable"


def arabic_letter_count(text):
    return sum(1 for ch in text or "" if ch in ARABIC_LETTERS)


def render_pdf_page(page, dpi=OCR_DPI):
    pix = page.get_pixmap(dpi=dpi, colorspace=pymupdf.csGRAY, alpha=False)
    return Image.frombytes("L", (pix.width, pix.height), pix.samples)


def load_image(path):
    """Open a photo the way a phone meant it: honour EXIF orientation first."""
    im = Image.open(path)
    exif_orientation = None
    try:
        exif_orientation = im.getexif().get(0x0112)
    except Exception:
        pass
    im = ImageOps.exif_transpose(im)
    return im.convert("L"), exif_orientation


def _prepare(image, min_width=1600):
    """Grayscale, autocontrast when flat, and upscale small photos."""
    im = image.convert("L")
    lo, hi = im.getextrema()
    if hi - lo < 90:
        im = ImageOps.autocontrast(im, cutoff=1)
    if im.width < min_width:
        f = min(2.0, min_width / float(im.width))
        im = im.resize((int(im.width * f), int(im.height * f)), Image.LANCZOS)
    return im


def _runs_mask(mask, min_len, axis):
    """Pixels that belong to a run of ink at least `min_len` long."""
    out = np.zeros_like(mask)
    if axis == 1:
        for y in range(mask.shape[0]):
            row = mask[y]
            if not row.any():
                continue
            d = np.diff(np.concatenate(([0], row.astype(np.int8), [0])))
            for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
                if e - s >= min_len:
                    out[y, s:e] = True
    else:
        for x in range(mask.shape[1]):
            col = mask[:, x]
            if not col.any():
                continue
            d = np.diff(np.concatenate(([0], col.astype(np.int8), [0])))
            for s, e in zip(np.flatnonzero(d == 1), np.flatnonzero(d == -1)):
                if e - s >= min_len:
                    out[s:e, x] = True
    return out


def remove_rules(image, frac=0.35, ink_level=170):
    """Erase table rules: a page of cells reads as lines once the ruling goes.

    Tesseract treats a ruled table as a graphic and drops its contents. We find
    runs of ink longer than a third of the page in either direction, paint them
    white, and hand it the page that is left.
    """
    a = np.asarray(image.convert("L")).copy()
    ink = a < ink_level
    h, w = ink.shape
    rules = _runs_mask(ink, int(w * frac), 1) | _runs_mask(ink, int(h * frac), 0)
    a[rules] = 255
    return Image.fromarray(a), int(rules.sum())


def _profile_score(image, angle):
    """How strongly ink clusters into rows. High = text lines run horizontally."""
    im = image
    if angle:
        im = im.rotate(angle, expand=True, fillcolor=255)
    scale = 700.0 / max(1, im.width)
    im = im.resize((max(8, int(im.width * scale)), max(8, int(im.height * scale))), Image.BILINEAR)
    a = 255.0 - np.asarray(im, dtype=np.float32)
    rows = a.sum(axis=1)
    if rows.size < 8:
        return 0.0
    rows = rows - rows.mean()
    return float((rows ** 2).mean())


def estimate_orientation(image):
    """0 or 90: which way the text lines run. 180 is settled later by OCR."""
    return 0 if _profile_score(image, 0) >= _profile_score(image, 90) else 90


def estimate_skew(image, axis=0):
    """Fine angle that makes rows sharpest, searched in +-6 degrees."""
    best, best_angle = -1.0, 0.0
    for deg in (-6.0, -4.5, -3.0, -1.5, 0.0, 1.5, 3.0, 4.5, 6.0):
        s = _profile_score(image, axis + deg)
        if s > best:
            best, best_angle = s, deg
    return best_angle


def _run_tesseract(image, lang="ara+eng", psm=3, timeout=300):
    with tempfile.TemporaryDirectory() as td:
        png = os.path.join(td, "page.png")
        image.save(png, "PNG")
        base = os.path.join(td, "out")
        env = dict(os.environ, TESSDATA_PREFIX=tessdata_dir())
        cmd = ["tesseract", png, base, "-l", lang, "--psm", str(psm),
               "-c", "tessedit_create_tsv=1", "-c", "preserve_interword_spaces=1"]
        proc = subprocess.run(cmd, capture_output=True, text=True, timeout=timeout, env=env)
        if proc.returncode != 0:
            raise RuntimeError("tesseract failed: %s" % (proc.stderr or "")[-400:])
        with open(base + ".tsv", "r", encoding="utf-8", errors="replace") as f:
            return f.read()


def parse_tsv(tsv, width, height):
    """Group word rows into lines. Tesseract emits words in reading order."""
    lines = {}
    order = []
    for raw in tsv.splitlines()[1:]:
        parts = raw.split("\t")
        if len(parts) < 12 or parts[0] != "5":
            continue
        try:
            key = (int(parts[2]), int(parts[3]), int(parts[4]))
            left, top, w, h = int(parts[6]), int(parts[7]), int(parts[8]), int(parts[9])
            conf = float(parts[10])
        except ValueError:
            continue
        text = parts[11].strip()
        if not text:
            continue
        if key not in lines:
            lines[key] = []
            order.append(key)
        lines[key].append({"text": text, "conf": conf,
                           "x0": left, "y0": top, "x1": left + w, "y1": top + h})
    out = []
    for no, key in enumerate(order, start=1):
        ws = lines[key]
        text = " ".join(w["text"] for w in ws)
        text = " ".join(text.split())
        if not text:
            continue
        weight = sum(max(1, len(w["text"])) for w in ws)
        conf = sum(max(0.0, w["conf"]) * max(1, len(w["text"])) for w in ws) / float(weight)
        x0 = min(w["x0"] for w in ws); y0 = min(w["y0"] for w in ws)
        x1 = max(w["x1"] for w in ws); y1 = max(w["y1"] for w in ws)
        out.append({
            "no": len(out) + 1, "text": text, "conf": round(conf, 2),
            "bbox": (x0, y0, x1, y1),
            "norm_bbox": (x0 / float(width), y0 / float(height),
                          x1 / float(width), y1 / float(height)),
            "words": len(ws),
        })
    return out


def _score(lines):
    if not lines:
        return 0.0
    conf = sum(l["conf"] * max(1, len(l["text"])) for l in lines) / max(1, sum(max(1, len(l["text"])) for l in lines))
    return conf * min(1.0, len(lines) / 6.0)


def ocr_image(image, lang="ara+eng", allow_rotation=True):
    """OCR one page image; returns lines in page-relative coordinates plus notes."""
    started = time.time()
    notes = []
    prepared = _prepare(image)
    area = float(prepared.width * prepared.height) or 1.0
    prepared, rule_px = remove_rules(prepared)
    table_page = rule_px > 0.002 * area
    if table_page:
        notes.append("table rules removed")

    rotation, skew = 0, 0.0
    if allow_rotation:
        axis = estimate_orientation(prepared)
        skew = estimate_skew(prepared, axis)
        if abs(skew) >= 1.0:
            prepared = prepared.rotate(skew, expand=True, fillcolor=255, resample=Image.BICUBIC)
            notes.append("deskewed %.1f deg" % (-skew))
        rotation = axis
        if rotation:
            prepared = prepared.rotate(rotation, expand=True, fillcolor=255)
            notes.append("rotated %d deg (lines ran vertically)" % rotation)

    psm = 11 if table_page else 3
    lines = parse_tsv(_run_tesseract(prepared, lang=lang, psm=psm), prepared.width, prepared.height)

    if len(lines) < 4:                      # sparse result: try the other segmentation
        alt_psm = 3 if psm == 11 else 11
        alt = parse_tsv(_run_tesseract(prepared, lang=lang, psm=alt_psm), prepared.width, prepared.height)
        if _score(alt) > _score(lines):
            lines, psm = alt, alt_psm
            notes.append("segmentation mode %d (retry)" % psm)

    if allow_rotation and _score(lines) < LOW_CONF * 0.7 and len(lines) < 12:
        alt_img = prepared.rotate(180, expand=True, fillcolor=255)
        alt_lines = parse_tsv(_run_tesseract(alt_img, lang=lang, psm=psm), alt_img.width, alt_img.height)
        if _score(alt_lines) > _score(lines):
            prepared, lines = alt_img, alt_lines
            rotation = (rotation + 180) % 360
            notes.append("rotated 180 deg (upside down)")

    weight = sum(max(1, len(l["text"])) for l in lines) or 1
    mean_conf = sum(l["conf"] * max(1, len(l["text"])) for l in lines) / float(weight) if lines else 0.0
    return {
        "lines": lines,
        "mean_conf": round(mean_conf, 2),
        "rotation": rotation,
        "skew": round(skew, 2),
        "width": prepared.width,
        "height": prepared.height,
        "ms": int((time.time() - started) * 1000),
        "notes": notes,
        "psm": psm,
        "table": table_page,
    }


def _is_ltr(tok):
    return bool(re.match(r"^[0-9A-Za-z]", tok))


def _join_rtl(tokens):
    """Join a right-to-left line, keeping Latin runs readable."""
    out, run = [], []
    for tok in tokens:
        if _is_ltr(tok):
            run.append(tok)
        else:
            if run:
                out.extend(reversed(run))
                run = []
            out.append(tok)
    if run:
        out.extend(reversed(run))
    text = " ".join(out)
    text = re.sub(r"\s+([.,:;!?%\u060c\u061b\u061f])", r"\1", text)
    return " ".join(text.split())


def _glyphs(line):
    """Glyphs of one line: position plus the text the PDF maps them to.

    A ligature such as lam-alef is one glyph that maps to two characters, and
    both characters share the same box, so grouping by box keeps the ligature
    together when the line is flipped back into logical order.
    """
    out = []
    for span in line.get("spans", []):
        size = float(span.get("size") or 10.0)
        for ch in span.get("chars", []):
            c = ch.get("c", "")
            if not c:
                continue
            x0, y0, x1, y1 = ch["bbox"]
            out.append((x0, x1, y0, y1, c, size))
    out.sort(key=lambda t: (t[0], t[2]))
    glyphs = []
    for x0, x1, y0, y1, c, size in out:
        if glyphs and abs(glyphs[-1]["x0"] - x0) < 0.6 and abs(glyphs[-1]["x1"] - x1) < 0.6:
            glyphs[-1]["text"] += c
            continue
        glyphs.append({"text": c, "x0": x0, "x1": x1, "y0": y0, "y1": y1, "size": size,
                       "space": c.isspace()})
    return glyphs


def _line_words(page, line):
    """Words of a line in logical order, rebuilt from glyph positions."""
    glyphs = _glyphs(line)
    if not glyphs:
        return []
    words, cur = [], []
    for g in glyphs:
        if g["space"]:
            if cur:
                words.append(cur)
                cur = []
            continue
        if cur and g["x0"] - cur[-1]["x1"] > 0.55 * max(g["size"], cur[-1]["size"], 1.0):
            words.append(cur)
            cur = []
        cur.append(g)
    if cur:
        words.append(cur)
    out = []
    for w in words:
        text = "".join(g["text"] for g in w)
        if arabic_letter_count(text):
            text = "".join(g["text"] for g in reversed(w))
        text = text.strip()
        if not text:
            continue
        out.append({"text": text, "x0": min(g["x0"] for g in w), "x1": max(g["x1"] for g in w),
                    "y0": min(g["y0"] for g in w), "y1": max(g["y1"] for g in w)})
    return out


def native_lines(page):
    """Text-layer lines with their bounding boxes (points, then normalised)."""
    rect = page.rect
    out = []
    for block in page.get_text("rawdict").get("blocks", []):
        if block.get("type") != 0:
            continue
        for line in block.get("lines", []):
            ws = _line_words(page, line)
            if not ws:
                continue
            total = sum(len(w["text"]) for w in ws) or 1
            arabic = sum(arabic_letter_count(w["text"]) for w in ws)
            rtl = arabic >= 0.3 * total
            ordered = sorted(ws, key=lambda w: -w["x0"]) if rtl else sorted(ws, key=lambda w: w["x0"])
            text = _join_rtl([w["text"] for w in ordered]) if rtl else " ".join(w["text"] for w in ordered)
            text = " ".join(text.split())
            if not text:
                continue
            x0 = min(w["x0"] for w in ws); y0 = min(w["y0"] for w in ws)
            x1 = max(w["x1"] for w in ws); y1 = max(w["y1"] for w in ws)
            out.append({
                "no": len(out) + 1, "text": text, "conf": 99.0,
                "bbox": (x0, y0, x1, y1),
                "norm_bbox": (x0 / rect.width, y0 / rect.height, x1 / rect.width, y1 / rect.height),
                "words": len(ws),
            })
    return out


def layer_agreement(page, lines, dpi=200):
    """Does this text layer agree with what a reader sees on the page?

    We OCR one page and compare token sets. A layer written in visual order, or
    one that lost its ligatures, disagrees with the pixels.
    """
    from .normalize import words as _words
    img = render_pdf_page(page, dpi=dpi)
    res = ocr_image(img, allow_rotation=False)
    native_tokens = set(_words(" ".join(l["text"] for l in lines)))
    seen_tokens = set(_words(" ".join(l["text"] for l in res["lines"])))
    if not native_tokens or not seen_tokens:
        return 0.0
    inter = native_tokens & seen_tokens
    return round(len(inter) / float(len(native_tokens | seen_tokens)), 3)


def has_usable_text(text):
    """Enough letters to trust a text layer: Arabic first, Latin accepted too."""
    if not text:
        return False
    letters = sum(1 for ch in text if ch.isalpha())
    arabic = arabic_letter_count(text)
    enough_letters = arabic >= MIN_NATIVE_ARABIC or letters >= 60
    return enough_letters and len(normalize(text).split()) >= MIN_WORDS
