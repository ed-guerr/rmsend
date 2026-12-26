"""Make existing PDFs comfortable on a 7.3" screen.

crop()   trims white margins so the page fills the screen.
reflow() turns two-column papers into one column on Move-shaped pages, one
         column region after another, cutting only between lines.

Both copy page content as vectors (PyMuPDF show_pdf_page), so text stays
sharp and selectable for highlighting.
"""

from __future__ import annotations

from dataclasses import dataclass
from pathlib import Path
from statistics import median

import pymupdf

from .devices import DEVICES, Device

MOVE_ASPECT = DEVICES["move"].aspect  # height / width of the Move's screen
# Bottom strip the device covers with its "page x of y" label, as a fraction
# of the screen width, kept empty on reflowed pages.
BOTTOM_RESERVE = DEVICES["move"].bottom_reserve
PAD = 4.0          # points of white kept around cropped content
GAP = 5.0          # points between regions stacked on one reflowed page
MIN_GUTTER = 5.0   # narrowest white strip that counts as a column gutter


class NotTwoColumn(ValueError):
    pass


# ----------------------------------------------------------------- page analysis


@dataclass
class Atom:
    rect: pymupdf.Rect
    text: bool


def _is_background(rect: pymupdf.Rect, page: pymupdf.Rect) -> bool:
    return rect.width * rect.height > 0.85 * page.width * page.height


def atoms(page: pymupdf.Page) -> list[Atom]:
    """The things on a page that must not be cut: text lines, images, drawings."""
    prect = page.rect
    found: list[Atom] = []
    for block in page.get_text("dict", flags=pymupdf.TEXT_PRESERVE_IMAGES)["blocks"]:
        if block["type"] == 1:
            found.append(Atom(pymupdf.Rect(block["bbox"]), False))
            continue
        for line in block["lines"]:
            text = "".join(s["text"] for s in line["spans"]).strip()
            if not text:
                continue
            r = pymupdf.Rect(line["bbox"])
            rotated = abs(line["dir"][0]) < 0.99
            # arXiv-style stamps and running heads/footers live in the margins.
            if rotated and (r.x1 < 0.12 * prect.width or r.x0 > 0.88 * prect.width):
                continue
            if len(text) < 90 and (r.y0 > 0.93 * prect.height or r.y1 < 0.06 * prect.height):
                continue
            found.append(Atom(r, True))
    for info in page.get_image_info():
        r = pymupdf.Rect(info["bbox"]) & prect
        if not r.is_empty and not _is_background(r, prect):
            found.append(Atom(r, False))
    try:
        clusters = page.cluster_drawings()
    except (AttributeError, ValueError, RuntimeError):
        clusters = []
    for r in clusters:
        r = pymupdf.Rect(r) & prect
        if not r.is_empty and r.width > 2 and r.height > 2 and not _is_background(r, prect):
            found.append(Atom(r, False))
    return [a for a in found if not a.rect.is_empty]


def content_box(page: pymupdf.Page) -> pymupdf.Rect | None:
    box = pymupdf.Rect()
    for a in atoms(page):
        box |= a.rect
    return None if box.is_empty else box


def find_gutter(page: pymupdf.Page, items: list[Atom]) -> float | None:
    """x of the white strip between two text columns, or None."""
    width = page.rect.width
    lines = [a.rect for a in items if a.text and a.rect.width < 0.6 * width]
    if len(lines) < 10:
        return None
    lo, hi = int(0.3 * width), int(0.7 * width)
    covered = [0] * (hi - lo)
    for r in lines:
        for x in range(max(lo, int(r.x0)), min(hi, int(r.x1) + 1)):
            covered[x - lo] += 1
    # Longest run of bins (almost) no line crosses.
    best, run_start, best_span = None, None, 0
    # Titles, author lists and centred captions may cross the gutter.
    allowance = max(2, len(lines) // 10)
    for i, c in enumerate(covered + [allowance + 1]):
        if c <= allowance:
            run_start = i if run_start is None else run_start
            continue
        if run_start is not None and i - run_start > best_span:
            best_span, best = i - run_start, lo + (run_start + i) / 2
        run_start = None
    if best is None or best_span < MIN_GUTTER or abs(best - width / 2) > 0.1 * width:
        return None
    left = sum(1 for r in lines if r.x1 <= best)
    right = sum(1 for r in lines if r.x0 >= best)
    # On a real two-column page most text sits wholly in one column; a
    # one-column page only has scattered short lines (equations, table cells).
    total = sum(1 for a in items if a.text)
    if left < 5 or right < 5 or (left + right) < 0.6 * total:
        return None
    return best


# ------------------------------------------------------------------------- crop


def _copy_page(out: pymupdf.Document, src: pymupdf.Document, pno: int,
               clip: pymupdf.Rect) -> None:
    page = out.new_page(width=clip.width, height=clip.height)
    page.show_pdf_page(page.rect, src, pno, clip=clip)
    for link in src[pno].get_links():
        if link.get("kind") != pymupdf.LINK_URI:
            continue
        r = pymupdf.Rect(link["from"]) & clip
        if r.is_empty:
            continue
        page.insert_link({"kind": pymupdf.LINK_URI, "uri": link["uri"],
                          "from": r - (clip.x0, clip.y0, clip.x0, clip.y0)})


def crop(src_path: Path, out_path: Path) -> Path:
    """Trim margins. One box for the whole document keeps the zoom steady from
    page to page; pages that would lose content get their own box."""
    src = pymupdf.open(src_path)
    boxes = [content_box(p) for p in src]
    union = pymupdf.Rect()
    for b in boxes:
        if b:
            union |= b
    out = pymupdf.open()
    for pno, page in enumerate(src):
        box = union if not union.is_empty else page.rect
        own = boxes[pno]
        if own and not box.contains(own):
            box = own
        clip = (pymupdf.Rect(box) + (-PAD, -PAD, PAD, PAD)) & page.rect
        _copy_page(out, src, pno, clip)
    out.set_metadata(src.metadata or {})
    out.save(out_path, garbage=3, deflate=True)
    return out_path


# ----------------------------------------------------------------------- reflow


@dataclass
class Region:
    pno: int
    rect: pymupdf.Rect
    cuts: list[float]  # y values (page coords) where the region may be split


def _merge(intervals: list[tuple[float, float]]) -> list[list[float]]:
    merged: list[list[float]] = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def _region(pno: int, x0: float, x1: float, items: list[Atom]) -> Region | None:
    if not items:
        return None
    spans = _merge([(a.rect.y0, a.rect.y1) for a in items])
    cuts = [(spans[i][1] + spans[i + 1][0]) / 2 for i in range(len(spans) - 1)]
    return Region(pno, pymupdf.Rect(x0, spans[0][0] - 1, x1, spans[-1][1] + 1), cuts)


def page_regions(page: pymupdf.Page) -> tuple[list[Region], bool]:
    """Reading-order regions for one page, and whether it had two columns."""
    items = atoms(page)
    if not items:
        return [], False
    box = pymupdf.Rect()
    for a in items:
        box |= a.rect
    gutter = find_gutter(page, items)
    if gutter is None:
        r = _region(page.number, box.x0, box.x1, items)
        return ([r] if r else []), False

    crosses = [a.rect.x0 < gutter - 1 and a.rect.x1 > gutter + 1 for a in items]
    spanning = [a for a, c in zip(items, crosses) if c]
    columned = [a for a, c in zip(items, crosses) if not c]
    bands = _merge([(a.rect.y0, a.rect.y1) for a in spanning])

    # The page alternates: two-column segment, full-width band, two-column
    # segment, ... Each column item belongs to the segment holding its centre.
    segments: list[list[Atom]] = [[] for _ in range(len(bands) + 1)]
    for a in columned:
        mid = (a.rect.y0 + a.rect.y1) / 2
        segments[sum(1 for top, _ in bands if top <= mid)].append(a)

    regions: list[Region] = []
    for i, seg in enumerate(segments):
        left = [a for a in seg if (a.rect.x0 + a.rect.x1) / 2 < gutter]
        right = [a for a in seg if (a.rect.x0 + a.rect.x1) / 2 >= gutter]
        for side, x0, x1 in ((left, box.x0, gutter), (right, gutter, box.x1)):
            if r := _region(page.number, x0, x1, side):
                regions.append(r)
        if i < len(bands):
            top, bottom = bands[i]
            band = [a for a in spanning if top <= a.rect.y0 and a.rect.y1 <= bottom + 0.5]
            if r := _region(page.number, box.x0, box.x1, band):
                regions.append(r)
    return regions, True


def reflow(src_path: Path, out_path: Path, *, min_share: float = 0.5,
           device: Device = DEVICES["move"]) -> Path:
    src = pymupdf.open(src_path)
    regions: list[Region] = []
    two_col = 0
    col_widths: list[float] = []
    for page in src:
        regs, is_two = page_regions(page)
        two_col += is_two
        regions += regs
        if is_two:
            col_widths += [r.rect.width for r in regs if r.rect.width < 0.6 * page.rect.width]
    if not len(src) or two_col / len(src) < min_share or not col_widths:
        raise NotTwoColumn(f"{two_col} of {len(src)} pages have two columns")

    col_w = median(col_widths)
    margin = 0.06 * col_w
    page_w = col_w + 2 * margin
    page_h = page_w * device.aspect
    bottom = page_w * device.bottom_reserve
    usable = page_h - margin - bottom

    out = pymupdf.open()
    page = None
    cursor = 0.0

    def new_page():
        nonlocal page, cursor
        page = out.new_page(width=page_w, height=page_h)
        cursor = margin

    def place(r: Region, clip: pymupdf.Rect, scale: float):
        nonlocal cursor
        h = clip.height * scale
        w = clip.width * scale
        target = pymupdf.Rect(margin, cursor, margin + w, cursor + h)
        page.show_pdf_page(target, src, r.pno, clip=clip, keep_proportion=True)
        cursor += h + GAP

    new_page()
    for r in regions:
        scale = min(1.0, col_w / r.rect.width) if r.rect.width > col_w * 1.05 else 1.0
        top = r.rect.y0
        while top < r.rect.y1 - 0.5:
            remaining = page_h - bottom - cursor
            rest = pymupdf.Rect(r.rect.x0, top, r.rect.x1, r.rect.y1)
            if rest.height * scale <= remaining:
                place(r, rest, scale)
                break
            fits = [c for c in r.cuts if top < c and (c - top) * scale <= remaining]
            if fits:
                cut = max(fits)
                place(r, pymupdf.Rect(r.rect.x0, top, r.rect.x1, cut), scale)
                top = cut
                new_page()
                continue
            if cursor > margin + 0.5:
                new_page()
                continue
            # A single figure or line taller than the page: shrink it to fit.
            nxt = min([c for c in r.cuts if c > top] or [r.rect.y1])
            piece = pymupdf.Rect(r.rect.x0, top, r.rect.x1, nxt)
            place(r, piece, min(scale, usable / piece.height))
            top = nxt
            if top < r.rect.y1 - 0.5:
                new_page()
    out.set_metadata(src.metadata or {})
    out.save(out_path, garbage=3, deflate=True)
    return out_path
