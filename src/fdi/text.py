"""Turn a PDF page into positioned words, lines and segments.

Digital PDFs are read with pdfplumber. Pages with no text layer are
rasterised, deskewed and passed through Tesseract. Both paths produce the
same structure, so everything downstream is source-agnostic.
"""
from __future__ import annotations

import csv
import io
import shutil
import subprocess
import tempfile
from dataclasses import dataclass, field
from pathlib import Path

import pdfplumber

OCR_DPI = 200


@dataclass
class Word:
    text: str
    x0: float
    x1: float
    top: float
    bottom: float
    size: float


@dataclass
class Seg:
    """A run of words on one line with no large horizontal gap inside it."""
    words: list[Word]
    line: int = -1

    @property
    def text(self) -> str:
        return " ".join(w.text for w in self.words)

    @property
    def x0(self) -> float: return self.words[0].x0
    @property
    def x1(self) -> float: return self.words[-1].x1
    @property
    def top(self) -> float: return min(w.top for w in self.words)
    @property
    def bottom(self) -> float: return max(w.bottom for w in self.words)
    @property
    def size(self) -> float: return max(w.size for w in self.words)
    @property
    def cx(self) -> float: return (self.x0 + self.x1) / 2


@dataclass
class Line:
    segs: list[Seg]
    index: int = -1

    @property
    def text(self) -> str: return "  ".join(s.text for s in self.segs)
    @property
    def top(self) -> float: return min(s.top for s in self.segs)
    @property
    def bottom(self) -> float: return max(s.bottom for s in self.segs)


@dataclass
class Page:
    lines: list[Line]
    width: float
    height: float
    source: str  # "text" or "ocr"
    path: str = ""
    words: list[Word] = field(default_factory=list, repr=False)

    def all_segs(self):
        for ln in self.lines:
            yield from ln.segs


# ------------------------------------------------------------------ loading
def load_page(path: str | Path) -> Page:
    path = str(path)
    words: list[Word] = []
    with pdfplumber.open(path) as pdf:
        offset, width, height = 0.0, 0.0, 0.0
        for pg in pdf.pages:
            width = max(width, float(pg.width))
            for w in pg.extract_words(extra_attrs=["size"], x_tolerance=1.5, y_tolerance=2):
                words.append(Word(w["text"], w["x0"], w["x1"], w["top"] + offset, w["bottom"] + offset, float(w["size"])))
            offset += float(pg.height)
            height = offset
    source = "text"
    if len(words) < 5:
        words, width, height = _ocr_words(path)
        source = "ocr"
    return Page(lines=build_lines(words), width=width, height=height, source=source, path=path, words=words)


def _deskew_angle(img) -> float:
    """Angle (degrees) that makes text rows sharpest in a horizontal projection."""
    import numpy as np

    small = img.convert("L").resize((img.width // 3, img.height // 3))
    best, best_angle = -1.0, 0.0
    for step in range(-12, 13):
        angle = step * 0.125
        arr = np.asarray(small.rotate(angle, fillcolor=255), dtype=np.float32)
        rows = (255 - arr).sum(axis=1)
        score = float(((rows[1:] - rows[:-1]) ** 2).sum())
        if score > best:
            best, best_angle = score, angle
    return best_angle


def _tesseract(png: Path, psm: int, min_conf: float, scale: float, offset: float) -> list[Word]:
    tsv = subprocess.run(["tesseract", str(png), "stdout", "--psm", str(psm), "tsv"],
                         capture_output=True, text=True, check=True).stdout
    out = []
    for row in csv.DictReader(io.StringIO(tsv), delimiter="\t", quoting=csv.QUOTE_NONE):
        txt = (row.get("text") or "").strip()
        if row.get("level") != "5" or not txt or float(row.get("conf") or -1) < min_conf:
            continue
        x, y, w, h = (int(row[k]) for k in ("left", "top", "width", "height"))
        out.append(Word(txt, x * scale, (x + w) * scale, y * scale + offset, (y + h) * scale + offset, h * scale * 1.35))
    return out


def _ocr_words(path: str) -> tuple[list[Word], float, float]:
    if not shutil.which("tesseract") or not shutil.which("pdftoppm"):
        raise RuntimeError("This PDF has no text layer. Install tesseract and poppler-utils to read scans.")
    from PIL import Image

    words: list[Word] = []
    scale = 72.0 / OCR_DPI
    offset, width = 0.0, 0.0
    with tempfile.TemporaryDirectory() as td:
        subprocess.run(["pdftoppm", "-r", str(OCR_DPI), "-gray", "-png", path, f"{td}/p"], check=True)
        for png in sorted(Path(td).glob("p*.png")):
            img = Image.open(png)
            angle = _deskew_angle(img)
            if abs(angle) > 0.05:
                img = img.rotate(angle, resample=Image.BICUBIC, fillcolor=255)
                img.save(png)
            # Sparse mode reads form-like pages cleanly but drops isolated digits (a lone
            # quantity "4"); block mode keeps them. Use sparse as the base and add block-mode
            # words only where sparse found nothing.
            page_words = _tesseract(png, 11, 0, scale, offset)
            for w in _tesseract(png, 6, 40, scale, offset):
                if not any(w.x0 < o.x1 + 1 and o.x0 < w.x1 + 1 and w.top < o.bottom and o.top < w.bottom for o in page_words):
                    page_words.append(w)
            words.extend(page_words)
            width = max(width, img.width * scale)
            offset += img.height * scale
    return words, width, offset


# ------------------------------------------------------------------ layout
def build_lines(words: list[Word]) -> list[Line]:
    """Group words into lines by vertical position, then into segments by gap."""
    if not words:
        return []
    words = sorted(words, key=lambda w: ((w.top + w.bottom) / 2, w.x0))
    rows: list[list[Word]] = []
    for w in words:
        cy = (w.top + w.bottom) / 2
        if rows:
            last = rows[-1]
            lcy = sum((x.top + x.bottom) / 2 for x in last) / len(last)
            lh = max(x.bottom - x.top for x in last)
            if abs(cy - lcy) <= max(2.5, 0.45 * max(lh, w.bottom - w.top)):
                last.append(w)
                continue
        rows.append([w])
    lines = []
    for i, row in enumerate(rows):
        row.sort(key=lambda w: w.x0)
        segs, cur = [], [row[0]]
        for w in row[1:]:
            gap = w.x0 - cur[-1].x1
            if gap > max(6.5, 0.85 * min(w.size, cur[-1].size)):
                segs.append(Seg(cur, i)); cur = [w]
            else:
                cur.append(w)
        segs.append(Seg(cur, i))
        lines.append(Line(segs, i))
    return lines
