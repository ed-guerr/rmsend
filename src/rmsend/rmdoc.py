"""Read a reMarkable document (.rmdoc zip from `rmapi get`): pages, ink,
highlights and tags, and draw pages to images.

Coordinates between ink and the PDF page: see pagemap.py.
"""

from __future__ import annotations

import hashlib
import io
import json
import logging
import zipfile
from dataclasses import dataclass, field
from pathlib import Path

import pymupdf
from PIL import Image, ImageDraw
from rmscene import read_tree
from rmscene import scene_items as si

from .pagemap import SCALE, ink_to_pt  # noqa: F401 - SCALE is used from here too

logging.getLogger("rmscene").setLevel(logging.ERROR)


def _unknown_colour(cls, value):
    """The Paper Pro / Move use colour codes newer than rmscene's enum."""
    obj = int.__new__(cls, value)
    obj._name_ = f"COLOR_{value}"
    obj._value_ = value
    return obj


si.PenColor._missing_ = classmethod(_unknown_colour)

INK_RGB = {
    "BLACK": (0, 0, 0), "GRAY": (125, 125, 125), "WHITE": (255, 255, 255),
    "BLUE": (30, 60, 200), "RED": (200, 30, 30), "GREEN": (30, 140, 60),
    "YELLOW": (230, 190, 0), "PINK": (220, 80, 160), "CYAN": (0, 160, 200),
    "MAGENTA": (200, 0, 160),
}


# Highlight colours by the code stored in the ink file. Codes 0-13 are named in
# rmscene; the Paper Pro / Move add newer ones that only show up as numbers.
# Calibrated on a Move highlighter (2026-12-25): 3 yellow, 4 green, 5 pink,
# 14 blue, 15 orange, 16 gray. The Move stores no RGB for highlights.
DEFAULT_HIGHLIGHT = "#ffe066"  # yellow
HIGHLIGHT_HEX = {
    "YELLOW": "#ffe066", "YELLOW_2": "#ffe066", "HIGHLIGHT": "#ffe066",
    "GREEN": "#a8e6a1", "GREEN_2": "#a8e6a1",
    "PINK": "#ffadd2", "MAGENTA": "#ffadd2",
    "BLUE": "#9cc7ff", "CYAN": "#9cc7ff",
    "RED": "#ff9e9e", "GRAY": "#d0d0d0", "GRAY_OVERLAP": "#d0d0d0",
    "COLOR_14": "#9cc7ff",  # blue
    "COLOR_15": "#ffc078",  # orange
    "COLOR_16": "#d0d0d0",  # gray
}


def highlight_hex(colour: si.PenColor, rgba: tuple[int, int, int, int] | None) -> str:
    """The colour a highlight had on the device, as #rrggbb."""
    if rgba and rgba[:3] != (0, 0, 0):  # a real stored colour (black means "not set")
        return "#{:02x}{:02x}{:02x}".format(*rgba[:3])
    return HIGHLIGHT_HEX.get(colour.name, DEFAULT_HIGHLIGHT)


def _is_highlighter(line: si.Line) -> bool:
    return "HIGHLIGHTER" in line.tool.name or "SHADER" in line.tool.name


@dataclass
class Highlight:
    text: str
    colour: str
    start: int
    end: int  # character offsets in the page's text, used to join line pieces
    hex: str = DEFAULT_HIGHLIGHT


@dataclass
class Page:
    id: str
    index: int                 # position in the document, from 0
    pdf_page: int | None       # page of the underlying PDF, None for notebooks/blank pages
    rm: bytes | None           # the page's ink file, None if never written on
    tags: list[str] = field(default_factory=list)
    _tree: object = None

    @property
    def tree(self):
        if self._tree is None and self.rm:
            self._tree = read_tree(io.BytesIO(self.rm))
        return self._tree

    def _items(self):
        if not self.tree:
            return []
        found = []

        def walk(group):
            for child in group.children.values():
                if isinstance(child, si.Group):
                    walk(child)
                elif child is not None:
                    found.append(child)
        walk(self.tree.root)
        return found

    @property
    def lines(self) -> list[si.Line]:
        return [i for i in self._items() if isinstance(i, si.Line) and i.points]

    @property
    def pen_lines(self) -> list[si.Line]:
        return [l for l in self.lines if not _is_highlighter(l)]

    @property
    def marker_lines(self) -> list[si.Line]:
        return [l for l in self.lines if _is_highlighter(l)]

    @property
    def glyph_highlights(self) -> list[Highlight]:
        """Highlights that snapped to text, joined into passages."""
        ranges = sorted((i for i in self._items() if isinstance(i, si.GlyphRange) and i.text),
                        key=lambda g: g.start or 0)
        passages: list[Highlight] = []
        for g in ranges:
            start = g.start or 0
            end = start + (g.length or len(g.text))
            prev = passages[-1] if passages else None
            # One highlight across several lines is stored as one piece per
            # line, a few characters apart (the line break and spaces).
            if prev and prev.colour == g.color.name and start - prev.end <= 4:
                prev.text = f"{prev.text} {g.text.strip()}"
                prev.end = end
            else:
                passages.append(Highlight(g.text.strip(), g.color.name, start, end,
                                          highlight_hex(g.color, g.color_rgba)))
        return passages

    @property
    def digest(self) -> str:
        return hashlib.sha1(self.rm or b"").hexdigest()[:12]

    @property
    def has_marks(self) -> bool:
        return bool(self.lines or self.glyph_highlights)


@dataclass
class RmDoc:
    id: str
    name: str
    file_type: str             # "pdf", "epub" or "notebook"
    tags: list[str]
    pages: list[Page]
    pdf: bytes | None
    created_ms: int = 0        # when the document (or this copy of it) was made on the device

    def pdf_document(self) -> pymupdf.Document | None:
        return pymupdf.open(stream=self.pdf, filetype="pdf") if self.pdf else None


def load(path: Path | str) -> RmDoc:
    path = Path(path)
    with zipfile.ZipFile(path) as z:
        names = z.namelist()
        content_name = next(n for n in names if n.endswith(".content"))
        doc_id = content_name[: -len(".content")]
        content = json.loads(z.read(content_name))
        meta_name = f"{doc_id}.metadata"
        meta = json.loads(z.read(meta_name)) if meta_name in names else {}
        pdf_name = f"{doc_id}.pdf"
        pdf = z.read(pdf_name) if pdf_name in names else None

        page_tags: dict[str, list[str]] = {}
        for t in content.get("pageTags") or []:
            page_tags.setdefault(t.get("pageId", ""), []).append(t.get("name", ""))

        pages: list[Page] = []
        if content.get("cPages", {}).get("pages"):
            # formatVersion 2: ordered entries; "redir" points into the PDF.
            entries = [p for p in content["cPages"]["pages"] if not p.get("deleted")]
            for i, p in enumerate(entries):
                redir = p.get("redir", {}).get("value")
                pages.append(Page(p["id"], i, redir if isinstance(redir, int) and redir >= 0 else None,
                                  None, page_tags.get(p["id"], [])))
        else:
            # formatVersion 1: a list of page ids plus a map into the PDF.
            redirect = content.get("redirectionPageMap") or []
            for i, pid in enumerate(content.get("pages") or []):
                pdf_page = redirect[i] if i < len(redirect) else i
                pages.append(Page(pid, i, pdf_page if pdf_page is not None and pdf_page >= 0 else None,
                                  None, page_tags.get(pid, [])))
        for page in pages:
            rm_name = f"{doc_id}/{page.id}.rm"
            if rm_name in names:
                page.rm = z.read(rm_name)
        if content.get("fileType") not in ("pdf", "epub"):
            for page in pages:
                page.pdf_page = None

    tags = [t.get("name", t) if isinstance(t, dict) else t for t in content.get("tags") or []]
    try:
        created = int(meta.get("createdTime") or meta.get("lastModified") or 0)
    except (TypeError, ValueError):
        created = 0
    return RmDoc(doc_id, meta.get("visibleName", path.stem), content.get("fileType") or "notebook",
                 tags, pages, pdf, created)


# ------------------------------------------------------------------- drawing


def _rgb_of(hex_colour: str) -> tuple[int, int, int]:
    return tuple(int(hex_colour[i:i + 2], 16) for i in (1, 3, 5))


def _rgb(line: si.Line) -> tuple[int, int, int]:
    return INK_RGB.get(line.color.name, (40, 40, 40))


def _draw(draw: ImageDraw.ImageDraw, lines, dx: float, dy: float, k: float,
          ink: tuple[int, int, int] | None = None) -> None:
    for line in lines:
        pts = [((p.x + dx) * k, (p.y + dy) * k) for p in line.points]
        if _is_highlighter(line):
            rgb = _rgb_of(highlight_hex(line.color, line.color_rgba))
            draw.line(pts, fill=(*rgb, 110), width=max(8, int(30 * k)), joint="curve")
        else:
            width = max(2, int(3.2 * k * max(1.0, line.thickness_scale or 1.0)))
            draw.line(pts, fill=(*(ink or _rgb(line)), 255), width=width, joint="curve")


def render_page(doc: RmDoc, page: Page, *, pdf: pymupdf.Document | None = None,
                ink: tuple[int, int, int] | None = None, zoom: float = 1.0) -> Image.Image:
    """The page as the reader saw it: PDF page (if any), highlights, ink.

    `ink` forces one colour for pen strokes, e.g. red so a vision model can
    tell handwriting from printed text."""
    pdf = pdf if pdf is not None else doc.pdf_document()
    if pdf is not None and page.pdf_page is not None and page.pdf_page < len(pdf):
        src = pdf[page.pdf_page]
        k = SCALE * zoom
        pix = src.get_pixmap(matrix=pymupdf.Matrix(k, k))
        # Draw on an RGB image: Pillow blends semi-transparent fills only
        # there. On an RGBA image it replaces the pixels, and the highlight
        # comes out as a solid block over the text.
        img = Image.frombytes("RGB", (pix.width, pix.height), pix.samples)
        draw = ImageDraw.Draw(img, "RGBA")
        cx = src.rect.width * SCALE / 2
        for h in (i for i in page._items() if isinstance(i, si.GlyphRange)):
            rgb = _rgb_of(highlight_hex(h.color, h.color_rgba))
            for r in h.rectangles:
                draw.rectangle([(r.x + cx) * zoom, r.y * zoom, (r.x + cx + r.w) * zoom,
                                (r.y + r.h) * zoom], fill=(*rgb, 110))
        _draw(draw, page.lines, cx, 0, zoom, ink)
        return img

    lines = page.lines
    if not lines:
        return Image.new("RGB", (400, 200), "white")
    xs = [p.x for l in lines for p in l.points]
    ys = [p.y for l in lines for p in l.points]
    pad = 40
    x0, y0 = min(xs) - pad, min(ys) - pad
    size = (int((max(xs) - x0 + pad) * zoom), int((max(ys) - y0 + pad) * zoom))
    img = Image.new("RGB", size, "white")
    _draw(ImageDraw.Draw(img, "RGBA"), lines, -x0, -y0, zoom, ink)
    return img


def points_box(points) -> pymupdf.Rect:
    """The box around some points. (Not `Rect() | point`: an empty Rect is at
    (0, 0), and joining a point to it stretches it from the page's corner.)"""
    pts = list(points)
    return pymupdf.Rect(min(p.x for p in pts), min(p.y for p in pts),
                        max(p.x for p in pts), max(p.y for p in pts))


def marker_text(page: Page, pdf: pymupdf.Document) -> list[tuple[str, str]]:
    """Words under freehand highlighter strokes on a PDF page, with their colour."""
    if page.pdf_page is None or page.pdf_page >= len(pdf):
        return []
    src = pdf[page.pdf_page]
    words = src.get_text("words")
    passages = []
    for line in page.marker_lines:
        band = points_box(pymupdf.Point(*ink_to_pt(p.x, p.y, src.rect.width))
                          for p in line.points) + (-2, -4, 2, 4)
        hit = [w for w in words if pymupdf.Rect(w[:4]).intersects(band)
               and pymupdf.Rect(w[:4]).get_area() > 0
               and (pymupdf.Rect(w[:4]) & band).get_area() > 0.3 * pymupdf.Rect(w[:4]).get_area()]
        if hit:
            hit.sort(key=lambda w: (w[5], w[6], w[7]))
            passages.append((" ".join(w[4] for w in hit), highlight_hex(line.color, line.color_rgba)))
    return passages
