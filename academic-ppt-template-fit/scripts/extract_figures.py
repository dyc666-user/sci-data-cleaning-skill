#!/usr/bin/env python3
# -*- coding: utf-8 -*-
"""extract_figures.py -- find figures ("Figure N" / "Fig. N" / "图 N") in a paper PDF
and crop each one as a print-quality RGB PNG.

No third-party package is required.  Backends:
  * poppler : ``pdftotext`` (word boxes + layout text) and ``pdftoppm`` (rendering /
              cropping) -- the always-available fallback.
  * pymupdf : ``fitz`` when importable (preferred, faster, Unicode paths).  Any failure
              in that path falls back to poppler.
Optional: Pillow (``PIL``) enables pixel refinement (white-margin trimming, ink checks,
blank-gap detection).  Without it the crops rely on text boxes only.

Algorithm: words -> text lines; caption lines detected by regex ("Figure N." at the start
of a line + >= 3 words); the figure is assumed to sit ABOVE its caption; the band is walked
upward line by line (label-like lines are included) until body text / a heading / another
caption / a blank gap (pixel-checked) is met; the band is trimmed with pixels and cropped
at ``--dpi``.  Pages without a text layer yield one whole-page crop (OCR hint).

Usage:
  python extract_figures.py --pdf PAPER.pdf --out-dir OUT [--dpi 220] [--pages 1-12]
Outputs: OUT/fig_p{page}_{k}.png, OUT/figures.json, OUT/paper_text.json.
Exit codes: 0 success (even with zero figures), 1 unreadable PDF / missing tools.
"""
import argparse
import hashlib
import json
import os
import re
import shutil
import struct
import subprocess
import sys
import tempfile
from html.parser import HTMLParser

TOOL_TIMEOUT = 120   # seconds per poppler call
PAD_PT = 4.0         # padding around the final crop (points)
CAPTION_RE = re.compile(r"^(Figure|Fig\.?|图)\s*(\d+)\s*([a-zA-Z])?\s*([:.|—–-]\s*)?(.*)$")
HEADING_RE = re.compile(r"^(\d+(\.\d+)*\.?)\s+[A-Z]\w*")
try:
    import PIL  # noqa: F401  (optional)
    HAS_PIL = True
except Exception:
    HAS_PIL = False


class ExtractError(Exception):
    """Fatal, user-facing failure (missing tool, unreadable PDF)."""


# --------------------------------------------------------------------------- text lines
class Line(object):
    """One horizontal run of words on a page (points, origin top-left)."""

    __slots__ = ("words", "x0", "y0", "x1", "y1", "h", "text", "n", "coverage", "meangap")

    def __init__(self, words):
        self.words = words
        self.x0, self.y0 = min(w[0] for w in words), min(w[1] for w in words)
        self.x1, self.y1 = max(w[2] for w in words), max(w[3] for w in words)
        self.h = sorted(w[3] - w[1] for w in words)[len(words) // 2]
        self.text = " ".join(w[4] for w in words)
        self.n = len(words)
        self.coverage = sum(w[2] - w[0] for w in words) / max(1.0, self.x1 - self.x0)
        gaps = [words[i + 1][0] - words[i][2] for i in range(len(words) - 1)]
        self.meangap = sum(gaps) / len(gaps) if gaps else 0.0


def build_lines(words):
    """Group words (x0, y0, x1, y1, text) into lines; drop rotated / margin artifacts.
    Returns (lines sorted by y, median word height)."""
    if not words:
        return [], 10.0
    hs = sorted(w[3] - w[1] for w in words)
    hmed = hs[len(hs) // 2] or 10.0
    xs, xe = sorted(w[0] for w in words), sorted(w[2] for w in words)
    left, right = xs[int(0.02 * len(xs))], xe[min(len(xe) - 1, int(0.98 * len(xe)))]
    keep = [w for w in words if (w[3] - w[1]) <= 2.5 * hmed and w[2] > left - 3 and w[0] < right + 3]
    keep.sort(key=lambda w: ((w[1] + w[3]) / 2, w[0]))
    groups = []
    for w in keep:  # group by vertical centre, then split at wide horizontal gaps
        cy = (w[1] + w[3]) / 2
        for g in groups:
            if abs(g[0] - cy) <= max(3.0, 0.45 * hmed):
                g[1].append(w)
                break
        else:
            groups.append([cy, [w]])
    lines = []
    for _, ws in groups:
        ws.sort(key=lambda w: w[0])
        run = [ws[0]]
        for w in ws[1:]:
            if w[0] - run[-1][2] > max(14.0, 1.8 * hmed):
                lines.append(Line(run))
                run = [w]
            else:
                run.append(w)
        lines.append(Line(run))
    lines.sort(key=lambda L: (L.y0, L.x0))
    return lines, hmed


def is_dense(L):
    """Body-text-looking line: many words, small gaps, fills its width."""
    return L.n >= 8 and L.coverage >= 0.5 and L.meangap <= 0.6 * max(L.h, 4.0)


def is_heading(L, hmed):
    """Section heading: numbered, ALL CAPS or a larger alphabetic font."""
    t = L.text.strip()
    letters = [c for c in t if c.isalpha()]
    if L.n <= 6 and HEADING_RE.match(t):
        return True
    if L.n <= 7 and len(letters) >= 3 and all(c.isupper() for c in letters):
        return True
    return bool(2 <= L.n <= 8 and L.h >= 1.12 * hmed and len(letters) >= 0.8 * len(t.replace(" ", "")))


def caption_match(L):
    """Return (label, rest) if the line starts a caption, else None."""
    m = CAPTION_RE.match(L.text.strip())
    if not m:
        return None
    kind, num, suffix, punct, rest = m.groups()
    if len(rest.split()) < 3:
        return None
    if not punct and is_dense(L):  # "Fig. 2 shows that ..." body sentence
        return None
    label = ("图 %s" % num) if kind.startswith("图") else ("Figure %s" % num)
    return label + (suffix.lower() if suffix else ""), rest.strip()


def is_body_continuation(L, lines, hmed):
    """Body sentence that merely starts with 'Fig. N.' (line break inside parentheses):
    body font, directly below a dense body line.  A real caption has labels/whitespace above."""
    if L.h < 0.95 * hmed:
        return False
    above = [P for P in lines if P.y1 <= L.y0 + 0.5 and P.x1 > L.x0 and P.x0 < L.x1]
    if not above:
        return False
    P = max(above, key=lambda P: P.y1)
    return is_dense(P) and (L.y0 - P.y1) < 1.5 * L.h


def find_caption_extent(start, lines):
    """Lines of a (possibly wrapped) caption starting at ``start``."""
    cap = [start]
    cands = sorted((L for L in lines if L.y0 > start.y0 + 2 and abs(L.x0 - start.x0) <= 6), key=lambda L: L.y0)
    prev = start
    for L in cands:
        if L.y0 - prev.y1 > 1.6 * max(prev.h, L.h) or caption_match(L):
            break
        if abs(L.h - start.h) > 1.0 and is_dense(L):  # different font + body-like = next paragraph
            break
        cap.append(L)
        prev = L
    return cap


def join_words(line_words):
    """Caption text from word lists, merging hyphenated line breaks."""
    out = []
    for ws in line_words:
        for w in ws:
            t = w[4]
            if out and out[-1].endswith("-") and len(out[-1]) > 1 and out[-1][-2].isalpha() and t[:1].islower():
                out[-1] = out[-1][:-1] + t
            else:
                out.append(t)
    return " ".join(out)


# --------------------------------------------------------------------------- backends
class _BboxParser(HTMLParser):
    """Parse ``pdftotext -bbox`` XHTML into pages of (x0, y0, x1, y1, text) words."""

    def __init__(self):
        HTMLParser.__init__(self)
        self.pages, self.cur, self.word = [], None, None

    def handle_starttag(self, tag, attrs):
        a = {k.lower(): v for k, v in attrs}
        if tag == "page":
            self.cur = {"width": float(a.get("width", 612)), "height": float(a.get("height", 792)), "words": []}
            self.pages.append(self.cur)
        elif tag == "word" and self.cur is not None:
            self.word = [float(a["xmin"]), float(a["ymin"]), float(a["xmax"]), float(a["ymax"]), ""] \
                if "xmin" in a and "xmax" in a else None

    def handle_data(self, data):
        if self.word is not None:
            self.word[4] += data

    def handle_endtag(self, tag):
        if tag == "word" and self.word is not None:
            self.cur["words"].append(tuple(self.word))
            self.word = None


def _run(args, cwd):
    """Run a command, return (rc, stdout, stderr) with a hard timeout."""
    try:
        p = subprocess.run(args, cwd=cwd, capture_output=True, timeout=TOOL_TIMEOUT)
        return p.returncode, p.stdout.decode("utf-8", "replace"), p.stderr.decode("utf-8", "replace")
    except subprocess.TimeoutExpired:
        return 1, "", "timeout after %ss: %s" % (TOOL_TIMEOUT, args[0])
    except OSError as e:
        return 1, "", str(e)


def _pil_image(path):
    """Open a PNG as grayscale PIL image (None without PIL)."""
    if not HAS_PIL:
        return None
    from PIL import Image
    with Image.open(path) as im:
        return im.convert("L")


class PopplerBackend(object):
    """poppler-cli backend.  The PDF is copied into an ASCII temp dir because the
    Windows poppler builds cannot open non-ASCII paths."""

    name = "poppler-bbox"

    def __init__(self, pdf, workdir):
        self.workdir, self._pages = workdir, None
        if shutil.which("pdftotext") is None or shutil.which("pdftoppm") is None:
            raise ExtractError("pdftotext/pdftoppm not found on PATH")
        shutil.copyfile(pdf, os.path.join(workdir, "in.pdf"))

    def pages(self):
        """Per-page dicts {width, height, words} from ``pdftotext -bbox``."""
        if self._pages is None:
            rc, _, err = _run(["pdftotext", "-bbox", "-enc", "UTF-8", "in.pdf", "bbox.html"], self.workdir)
            if rc != 0:
                raise ExtractError("pdftotext -bbox failed (corrupt/encrypted PDF?): %s" % " ".join(err.split())[:200])
            parser = _BboxParser()
            with open(os.path.join(self.workdir, "bbox.html"), "rb") as f:
                parser.feed(f.read().decode("utf-8", "replace"))
            if not parser.pages:
                raise ExtractError("pdftotext produced no pages")
            self._pages = parser.pages
        return self._pages

    def page_texts(self):
        """``pdftotext -layout`` text per page."""
        rc, _, err = _run(["pdftotext", "-layout", "-enc", "UTF-8", "in.pdf", "layout.txt"], self.workdir)
        if rc != 0:
            raise ExtractError("pdftotext -layout failed: %s" % " ".join(err.split())[:200])
        with open(os.path.join(self.workdir, "layout.txt"), "rb") as f:
            parts = f.read().decode("utf-8", "replace").split("\f")
        if parts and not parts[-1].strip():
            parts.pop()
        return parts

    def page_texts_reading(self):
        """Default-mode text per page: block reading order (two columns are not interleaved)."""
        rc, _, err = _run(["pdftotext", "-enc", "UTF-8", "in.pdf", "reading.txt"], self.workdir)
        if rc != 0:
            return self.page_texts()
        with open(os.path.join(self.workdir, "reading.txt"), "rb") as f:
            parts = f.read().decode("utf-8", "replace").split("\f")
        if parts and not parts[-1].strip():
            parts.pop()
        return parts

    def render72(self, pno):
        """Page rendered at 72 dpi (1 px = 1 pt) as a PIL image, or None."""
        rc, _, _ = _run(["pdftoppm", "-r", "72", "-f", str(pno), "-l", str(pno), "-png", "-singlefile",
                         "in.pdf", "p72"], self.workdir)
        return _pil_image(os.path.join(self.workdir, "p72.png")) if rc == 0 else None

    def crop(self, pno, bbox, dpi, out_png):
        """Crop bbox (points) at dpi with pdftoppm; move the PNG to out_png."""
        x, y = int(bbox[0] * dpi / 72), int(bbox[1] * dpi / 72)
        w = max(1, int((bbox[2] - bbox[0]) * dpi / 72 + 0.999))
        h = max(1, int((bbox[3] - bbox[1]) * dpi / 72 + 0.999))
        rc, _, err = _run(["pdftoppm", "-r", str(dpi), "-f", str(pno), "-l", str(pno), "-x", str(x), "-y", str(y),
                           "-W", str(w), "-H", str(h), "-png", "-singlefile", "in.pdf", "crop"], self.workdir)
        if rc != 0:
            raise ExtractError("pdftoppm failed on page %d: %s" % (pno, " ".join(err.split())[:200]))
        shutil.move(os.path.join(self.workdir, "crop.png"), out_png)


class FitzBackend(object):
    """PyMuPDF backend (preferred when importable); kept separate from poppler."""

    name = "pymupdf"

    def __init__(self, pdf):
        import fitz
        self.fitz, self.doc = fitz, fitz.open(pdf)
        if self.doc.needs_pass:
            raise ExtractError("PDF is password protected")
        if not self.doc.page_count:
            raise ExtractError("PDF has no pages")

    def pages(self):
        """Per-page dicts {width, height, words}."""
        return [{"width": p.rect.width, "height": p.rect.height,
                 "words": [(w[0], w[1], w[2], w[3], w[4]) for w in p.get_text("words")]} for p in self.doc]

    def page_texts(self):
        """Text per page."""
        return [p.get_text("text") for p in self.doc]

    def render72(self, pno):
        """Page rendered at 72 dpi as a PIL image, or None."""
        if not HAS_PIL:
            return None
        from PIL import Image
        pix = self.doc[pno - 1].get_pixmap(dpi=72, alpha=False)
        return Image.frombytes("RGB", (pix.width, pix.height), pix.samples).convert("L")

    def crop(self, pno, bbox, dpi, out_png):
        """Crop bbox (points) at dpi; always write an RGB PNG."""
        page = self.doc[pno - 1]
        pix = page.get_pixmap(dpi=dpi, clip=self.fitz.Rect(*bbox) & page.rect, alpha=False)
        if HAS_PIL:
            from PIL import Image
            Image.frombytes("RGB", (pix.width, pix.height), pix.samples).save(out_png, "PNG")
        else:
            pix.save(out_png)


# --------------------------------------------------------------------------- detection
def page_gutter(lines, words, width):
    """Gutter x (points) for two-column pages, else None: a column of body-text lines must
    start in the middle region of the page; the gutter sits just before it."""
    left, right = min(w[0] for w in words), max(w[2] for w in words)
    dense = [L for L in lines if L.n >= 6 and is_dense(L)]
    starts = sorted(L.x0 for L in dense if L.x1 >= right - 0.15 * width and left + 0.2 * width < L.x0 < left + 0.65 * width)
    if len(starts) < 3:
        return None
    rx = starts[len(starts) // 2]
    left_ends = sorted(L.x1 for L in dense if abs(L.x0 - left) < 12 and L.x1 < rx)
    return (left_ends[len(left_ends) // 2] + rx) / 2.0 if len(left_ends) >= 3 else rx - 8.0


def ink_fraction(img, bbox):
    """Fraction of non-white pixels in bbox (points == pixels at 72 dpi); None without image."""
    if img is None:
        return None
    x0, y0, x1, y1 = [int(v) for v in bbox]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)
    if x1 <= x0 or y1 <= y0:
        return 0.0
    return img.crop((x0, y0, x1, y1)).point(lambda v: 255 if v < 245 else 0).histogram()[255] / float((x1 - x0) * (y1 - y0))


def trim_white(img, bbox):
    """Trim rows/columns with < 0.5% ink inside bbox; return the refined bbox or None."""
    x0, y0, x1, y1 = [int(v) for v in bbox]
    x0, y0, x1, y1 = max(0, x0), max(0, y0), min(img.width, x1), min(img.height, y1)
    if x1 <= x0 or y1 <= y0:
        return None
    region = img.crop((x0, y0, x1, y1)).point(lambda v: 255 if v < 245 else 0)
    w, h = region.size
    px = region.load()
    rows = [sum(1 for c in range(w) if px[c, r]) / float(w) for r in range(h)]
    cols = [sum(1 for r in range(h) if px[c, r]) / float(h) for c in range(w)]
    top = next((r for r in range(h) if rows[r] >= 0.005), None)
    bot = next((r for r in range(h - 1, -1, -1) if rows[r] >= 0.005), None)
    left = next((c for c in range(w) if cols[c] >= 0.005), None)
    right = next((c for c in range(w - 1, -1, -1) if cols[c] >= 0.005), None)
    if top is None or bot <= top or right <= left:
        return None
    return (x0 + left, y0 + top, x0 + right + 1, y0 + bot + 1)


def walk_band(cap_top, band_x, lines, hmed, img):
    """Walk upward from the caption top; return (band_top, note).  Stops at body text,
    a heading or another caption (band top = that line's bottom) or at a blank gap
    (pixel-checked when PIL is available)."""
    bx0, bx1 = band_x
    bw = bx1 - bx0
    cands = [L for L in lines if L.y1 <= cap_top + 0.5
             and min(L.x1, bx1) - max(L.x0, bx0) > 0.3 * min(L.x1 - L.x0, bw)]
    cands.sort(key=lambda L: -L.y1)
    top, included = cap_top, 0
    for L in cands:
        if caption_match(L) or is_heading(L, hmed) or is_dense(L):
            top = max(top, L.y1 + 1.0)  # loose boxes (e.g. matplotlib PDFs) may overlap
            break
        if included and (top - L.y1) > max(12.0, 1.8 * L.h):
            gap_ink = ink_fraction(img, (bx0, L.y1, bx1, top))
            if gap_ink is not None and gap_ink < 0.002:
                break  # blank gap: the figure ends here
        top = min(top, L.y0)
        included += 1
    return (None, "no-label-lines") if top >= cap_top else (top, "ok")


def detect_page(pno, page, lines, hmed, img, warnings):
    """Detect figures on one page; return figure dicts (sorted top-to-bottom)."""
    W, H, words = page["width"], page["height"], page["words"]
    if not words:  # scanned page: one whole-page crop, trimmed if possible
        bbox = trim_white(img, (0, 0, W, H)) or (0.0, 0.0, W, H)
        warnings.append("page %d has no text layer; OCR may be required" % pno)
        return [{"page": pno, "label": None, "caption": None, "bbox_pt": list(bbox), "span": "page",
                 "method": "page-image", "confidence": "low", "_y": 0.0, "_cap_top": None}]
    xs, xe = sorted(w[0] for w in words), sorted(w[2] for w in words)
    left, right = xs[int(0.02 * len(xs))], xe[min(len(xe) - 1, int(0.98 * len(xe)))]
    gutter = page_gutter(lines, words, W)
    figs = []
    for L in lines:
        m = caption_match(L)
        if not m or is_body_continuation(L, lines, hmed):
            continue
        cap_lines = find_caption_extent(L, lines)
        cw = [w for cl in cap_lines for w in cl.words]
        cx0, cy0, cx1 = min(w[0] for w in cw), min(w[1] for w in cw), max(w[2] for w in cw)
        span = "full" if (cx1 - cx0) > 0.55 * W or gutter is None else "column"
        band_x = (left, right) if span == "full" else ((left, gutter) if cx0 < gutter else (gutter, right))
        band_x = (max(0.0, band_x[0]), min(W, band_x[1]))
        top, _ = walk_band(cy0 - 1.0, band_x, lines, hmed, img)
        confidence = "high" if img is not None else "medium"
        if top is None:
            top, confidence = max(0.0, cy0 - 0.6 * H), "low"
            warnings.append("page %d: %s has no label lines above the caption; band limited to 60%% of the page" % (pno, m[0]))
        bbox = (band_x[0], top, band_x[1], cy0 - 1.0)
        ink, refined = ink_fraction(img, bbox), trim_white(img, bbox) if img is not None else None
        if img is not None and (refined is None or ink < 0.02):
            warnings.append("page %d: %s band has little ink (%.3f); keeping the whole column band" % (pno, m[0], ink))
            refined, confidence = None, "low"
        if refined is not None:
            bbox = refined
        figs.append({"page": pno, "label": m[0], "caption": join_words([cl.words for cl in cap_lines]),
                     "bbox_pt": list(bbox), "span": span, "method": "caption-band", "confidence": confidence,
                     "_y": cy0, "_cap_top": cy0 - 1.0})
    figs.sort(key=lambda F: F["_y"])
    return figs


# --------------------------------------------------------------------------- driver
def png_size(path):
    """PNG (width, height) from the IHDR chunk (stdlib only)."""
    with open(path, "rb") as f:
        head = f.read(24)
    if head[:8] != b"\x89PNG\r\n\x1a\n" or head[12:16] != b"IHDR":
        raise ExtractError("output is not a PNG: %s" % path)
    return struct.unpack(">II", head[16:24])


def parse_pages(spec, total):
    """Parse '1-12,5' into a set of 1-based page numbers (None/empty = all)."""
    if not spec:
        return set(range(1, total + 1))
    out = set()
    for part in spec.split(","):
        part = part.strip()
        if "-" in part:
            a, b = part.split("-", 1)
            out.update(range(int(a), int(b) + 1))
        elif part:
            out.add(int(part))
    return set(p for p in out if 1 <= p <= total)


def extract(pdf, out_dir, dpi, pages_spec, backend_name):
    """Run the extraction; return (figures.json dict, paper_text dict)."""
    warnings, pdf_abs = [], os.path.abspath(pdf)
    if not os.path.isfile(pdf_abs):
        raise ExtractError("PDF not found: %s" % pdf_abs)
    with open(pdf_abs, "rb") as f:
        sha = hashlib.sha256(f.read()).hexdigest()
    workdir = tempfile.mkdtemp(prefix="extract_figures_")
    try:
        backend = None
        if backend_name in ("auto", "pymupdf"):
            try:
                backend = FitzBackend(pdf_abs)
            except Exception as e:  # ImportError or any fitz failure -> poppler
                warnings.append("pymupdf backend unavailable (%s); using poppler" % e)
        if backend is None:
            backend = PopplerBackend(pdf_abs, workdir)
        pages, texts = backend.pages(), backend.page_texts()
        sel, figures, chars = parse_pages(pages_spec, len(pages)), [], []
        for pno, page in enumerate(pages, 1):
            txt = texts[pno - 1] if pno - 1 < len(texts) else ""
            chars.append(len(txt.strip()))
            if pno not in sel:
                continue
            lines, hmed = build_lines(page["words"])
            img = backend.render72(pno) if (any(caption_match(L) for L in lines) or not page["words"]) else None
            k = 0
            for F in detect_page(pno, page, lines, hmed, img, warnings):
                x0, y0, x1, y1 = F["bbox_pt"]
                cap_top = F.pop("_cap_top")
                F.pop("_y")
                x0, y0 = max(0.0, x0 - PAD_PT), max(0.0, y0 - PAD_PT)
                x1 = min(page["width"], x1 + PAD_PT)
                y1 = min(page["height"], y1 + PAD_PT, cap_top if cap_top is not None else y1 + PAD_PT)
                if x1 - x0 < 8 or y1 - y0 < 8:
                    warnings.append("page %d: skipped a degenerate crop for %s" % (pno, F["label"]))
                    continue
                k += 1
                F["id"], F["png"] = "fig_p%d_%d" % (pno, k), "fig_p%d_%d.png" % (pno, k)
                F["bbox_pt"] = [round(v, 2) for v in (x0, y0, x1, y1)]
                out_png = os.path.join(out_dir, F["png"])
                backend.crop(pno, F["bbox_pt"], dpi, out_png)
                F["width_px"], F["height_px"] = png_size(out_png)
                figures.append({key: F[key] for key in ("id", "page", "label", "caption", "bbox_pt", "png", "width_px",
                                                        "height_px", "span", "method", "confidence")})
        reading = backend.page_texts_reading() if hasattr(backend, "page_texts_reading") else texts
    finally:
        shutil.rmtree(workdir, ignore_errors=True)
    result = {"pdf": pdf_abs, "pdf_sha256": sha, "page_count": len(pages), "backend": backend.name,
              "figures": figures, "page_text_characters": chars, "warnings": warnings}
    return result, {"pages": [{"page": i + 1, "text": t} for i, t in enumerate(reading)], "characters_total": sum(chars)}


def main(argv=None):
    """CLI entry point."""
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            stream.reconfigure(errors="replace")
    ap = argparse.ArgumentParser(description="Crop figures from a paper PDF (poppler / PyMuPDF).")
    ap.add_argument("--pdf", required=True)
    ap.add_argument("--out-dir", required=True)
    ap.add_argument("--dpi", type=int, default=220)
    ap.add_argument("--pages", default=None, help="e.g. 1-12 or 3,5,7-9 (default: all)")
    ap.add_argument("--json", default=None, help="figures.json path (default OUT_DIR/figures.json)")
    ap.add_argument("--backend", default="auto", choices=["auto", "poppler", "pymupdf"])
    args = ap.parse_args(argv)
    out_dir = os.path.abspath(args.out_dir)
    try:
        if args.dpi < 36 or args.dpi > 1200:
            raise ExtractError("--dpi must be between 36 and 1200")
        os.makedirs(out_dir, exist_ok=True)
        result, paper_text = extract(args.pdf, out_dir, args.dpi, args.pages, args.backend)
        with open(args.json or os.path.join(out_dir, "figures.json"), "w", encoding="utf-8") as f:
            json.dump(result, f, ensure_ascii=False, indent=2)
        with open(os.path.join(out_dir, "paper_text.json"), "w", encoding="utf-8") as f:
            json.dump(paper_text, f, ensure_ascii=False)
        for w in result["warnings"]:
            print("warning: %s" % w, file=sys.stderr)
        print("OK figures=%d out=%s" % (len(result["figures"]), out_dir))
        return 0
    except ExtractError as e:
        print("ERROR: %s" % e)
        return 1
    except Exception as e:  # never crash on odd PDFs
        print("ERROR: unexpected failure: %r" % e)
        return 1


if __name__ == "__main__":
    sys.exit(main())
