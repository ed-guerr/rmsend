"""Where things are on a page: device ink against the PDF, and the layout
rmsend embeds in a PDF so marks made on it can be read back.

Coordinates: the device stores ink in a 226.85 dpi space whose x origin is
the horizontal centre of the page. For PDFs that means 1 pt = 226.85/72 units:
x_ink = (x_pt - page_width_pt / 2) * SCALE and y_ink = y_pt * SCALE.
(Checked against highlight rectangles on a real Move file, 2026-12-25, and on
wide red-pen pages, 2026-12-29.)

Embedded layouts: a document rmsend means to read back (a form, a red-pen
edit) carries its layout as JSON in an embedded file "rmsend-KIND.json", and
"rmsend-KIND" as its PDF subject. A paper's subject is "rmsend-paper:NAME"
(its manifest is kept in the state folder instead).
"""

from __future__ import annotations

import json

SCALE = 226.85 / 72
MM_PER_PT = 25.4 / 72
PREFIX = "rmsend-"


# ---------------------------------------------------------------- coordinates


def ink_to_pt(x: float, y: float, page_width_pt: float) -> tuple[float, float]:
    """A point of device ink in PDF points on the page."""
    return x / SCALE + page_width_pt / 2, y / SCALE


def pt_to_ink(x: float, y: float, page_width_pt: float) -> tuple[float, float]:
    return (x - page_width_pt / 2) * SCALE, y * SCALE


def ink_to_mm(x: float, y: float, page_width_pt: float) -> tuple[float, float]:
    px, py = ink_to_pt(x, y, page_width_pt)
    return px * MM_PER_PT, py * MM_PER_PT


def line_mm(line, page_width_pt: float) -> list[tuple[float, float]]:
    """A stroke's points in mm on the page."""
    return [ink_to_mm(p.x, p.y, page_width_pt) for p in line.points]


def line_box_mm(line, page_width_pt: float) -> tuple[float, float, float, float]:
    """A stroke's bounding box in mm on the page."""
    pts = line_mm(line, page_width_pt)
    xs = [p[0] for p in pts]
    ys = [p[1] for p in pts]
    return min(xs), min(ys), max(xs), max(ys)


def page_width_pt(meta: dict) -> float:
    """The page width of an embedded layout (which keeps sizes in mm)."""
    return meta["page"]["width"] / MM_PER_PT


# ---------------------------------------------------------------- layouts


def subject(kind: str) -> str:
    return PREFIX + kind


def embed_name(kind: str) -> str:
    return f"{PREFIX}{kind}.json"


def embed(pdf, kind: str, meta: dict, title: str | None = None) -> None:
    """Mark an open pymupdf Document as rmsend's KIND and embed its layout."""
    info = {**(pdf.metadata or {}), "subject": subject(kind)}
    if title is not None:
        info["title"] = title
    pdf.set_metadata(info)
    pdf.embfile_add(embed_name(kind), json.dumps(meta).encode("utf-8"), filename=embed_name(kind))


def read(pdf, kind: str) -> dict | None:
    """The layout of rmsend's KIND embedded in an open pymupdf Document, or None."""
    if (pdf.metadata or {}).get("subject") != subject(kind):
        return None
    try:
        return json.loads(pdf.embfile_get(embed_name(kind)))
    except (ValueError, RuntimeError, KeyError):
        return None


def kind_of(pdf) -> str | None:
    """Which of rmsend's documents this is ("form", "edit", "paper", ...), or None."""
    s = (pdf.metadata or {}).get("subject") or ""
    if not s.startswith(PREFIX):
        return None
    return s[len(PREFIX):].split(":", 1)[0] or None
