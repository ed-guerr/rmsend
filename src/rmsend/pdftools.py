"""Make existing PDFs comfortable on a 7.3" screen.

crop()     trims white margins so the page fills the screen.
reflow()   turns two-column papers into one column on screen-shaped pages, one
           column region after another, cutting only between lines.
sideways() turns one-column documents into wide strips read with the device
           held sideways, so text shows at about its printed size.

reflow() and sideways() check their output against the source (see check())
and send any page that fails as a plain cropped page instead.

Both copy page content as vectors (PyMuPDF show_pdf_page), so text stays
sharp and selectable for highlighting.
"""

from __future__ import annotations

import re
from bisect import bisect_left, bisect_right
from collections import Counter
from dataclasses import dataclass, field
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


def atoms(page: pymupdf.Page, frames: list[pymupdf.Rect] | None = None) -> list[Atom]:
    """The things on a page that must not be cut: text lines, images, drawings.
    Boxes drawn around running text (frames) are not atoms, as they are cut
    between their lines; they are added to `frames` if given."""
    prect = page.rect
    found: list[Atom] = []
    margin_lines: list[pymupdf.Rect] = []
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
                margin_lines.append(r)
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
    lines = [a.rect for a in found if a.text]
    for r in clusters:
        r = pymupdf.Rect(r) & prect
        if r.is_empty or r.width <= 2 or r.height <= 2 or _is_background(r, prect):
            continue
        if _is_container(r, lines):
            if frames is not None:
                frames.append(r)
            continue  # a code box or callout: cut between its lines like body text
        found.append(Atom(r, False))
    # A short line near the top or bottom edge is a running head, footer or
    # page number, unless it sits right against other content: then it's part
    # of it (a figure label, an equation's limits).
    near = [a.rect + (-6, -6, 6, 6) for a in found]
    found += [Atom(r, True) for r in margin_lines if any(r.intersects(n) for n in near)]
    return [a for a in found if not a.rect.is_empty]


def _is_container(box: pymupdf.Rect, lines: list[pymupdf.Rect]) -> bool:
    """A drawn frame or shading around running text (code listing, callout box),
    as opposed to a figure with a few labels: at least three lines inside, and
    either they fill most of its height (code) or they are long (prose, lists).
    Labels in a diagram are short and scattered."""
    inside = [r for r in lines if box.contains((r.tl + r.br) / 2)]
    if len(inside) < 3:
        return False
    filled = sum(b - a for a, b in _merge([(r.y0, r.y1) for r in inside]))
    if filled > 0.6 * box.height:
        return True
    return median(r.width for r in inside) > 0.45 * box.width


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




# ------------------------------------------------------------------ cut points
#
# Pieces of a page are copied as they are, so nothing is ever re-parsed: the
# only way to damage a table or figure is to cut through it, or to separate it
# from its caption. Cuts are chosen from the white gaps between atoms, then
# narrowed by the rules below and confirmed against the rendered page.

# "Figure 3.2: Results", "Table 1.1  Comparing ...", "Listing 4"; not body text
# that mentions one ("Table 1.1 compares ..."), which goes on in lower case.
CAPTION = re.compile(
    r"^(?i:figure|fig\.|table|tab\.|listing|exhibit|chart)\s*[\dA-Z][\w.\-]*\s*[:.\u2014\u2013-]?"
    r"(?:\s+[^a-z\s]|\s*$)")
INK_ZOOM = 1.5     # render scale for the pixel checks (108 dpi)
INK_DELTA = 60     # grey levels away from a row's background that count as ink
CAPTION_REACH = 30.0  # points between a caption and the figure/table it labels


def render_gray(page: pymupdf.Page) -> pymupdf.Pixmap:
    return page.get_pixmap(matrix=pymupdf.Matrix(INK_ZOOM, INK_ZOOM),
                           colorspace=pymupdf.csGRAY, alpha=False)


def _row(pix: pymupdf.Pixmap, y_px: int, x0_px: int, x1_px: int) -> bytes:
    start = y_px * pix.stride
    return pix.samples_mv[start + x0_px:start + x1_px].tobytes()


def _row_clear(pix: pymupdf.Pixmap, y_px: int, x0_px: int, x1_px: int) -> bool:
    """No ink in one pixel row. Background shading counts as clear (the row is
    compared with its own median), and so do a few pixels, such as a box's
    vertical borders."""
    if not 0 <= y_px < pix.height:
        return True
    limit = max(3, int(0.015 * (x1_px - x0_px)))
    values = sorted(_row(pix, y_px, x0_px, x1_px))
    bg = values[len(values) // 2]
    lo, hi = bisect_left(values, bg - INK_DELTA), bisect_right(values, bg + INK_DELTA)
    return lo + (len(values) - hi) <= limit


def best_cut(pix: pymupdf.Pixmap, g0: float, g1: float, x0: float, x1: float
             ) -> float | None:
    """Where to cut in the gap g0..g1 (page points): the middle of the longest
    run of ink-free pixel rows, away from thin rules and shading edges. None if
    no run of at least two clear rows exists."""
    x0_px = max(0, int(x0 * INK_ZOOM))
    x1_px = min(pix.width, int(x1 * INK_ZOOM) + 1)
    if x1_px - x0_px < 4:
        return (g0 + g1) / 2
    best, start, span = None, None, 0
    top, bottom = int(g0 * INK_ZOOM) + 1, int(g1 * INK_ZOOM)
    for y_px in range(top, bottom + 1):
        clear = y_px < bottom and _row_clear(pix, y_px, x0_px, x1_px)
        if clear:
            start = y_px if start is None else start
            continue
        if start is not None and y_px - start > span:
            span, best = y_px - start, (start + y_px) / 2
        start = None
    if best is None or span < 2:
        return None
    return best / INK_ZOOM


def ink(pix: pymupdf.Pixmap, rect: pymupdf.Rect, zoom: float = INK_ZOOM) -> float:
    """Total darkness in rect, in "fully black pixel" units. Summing grey
    levels (rather than counting pixels past a threshold) keeps anti-aliased
    and coloured text stable when the pixel grid shifts."""
    x0, x1 = max(0, int(rect.x0 * zoom)), min(pix.width, int(rect.x1 * zoom))
    y0, y1 = max(0, int(rect.y0 * zoom)), min(pix.height, int(rect.y1 * zoom))
    if x1 <= x0:
        return 0.0
    return sum(255 * (x1 - x0) - sum(_row(pix, y, x0, x1)) for y in range(y0, y1)) / 255


@dataclass
class PageInfo:
    pno: int
    items: list[Atom]
    box: pymupdf.Rect
    captions: list[pymupdf.Rect]
    tables: list[pymupdf.Rect]
    headings: list[pymupdf.Rect] = field(default_factory=list)
    frames: list[pymupdf.Rect] = field(default_factory=list)  # code boxes, callouts


def page_infos(src: pymupdf.Document) -> list[PageInfo]:
    """page_info for every page; a table that runs to the bottom of one page is
    looked for again at the top of the next, where it has no caption."""
    infos: list[PageInfo] = []
    for page in src:
        prev = infos[-1] if infos else None
        continued = bool(prev and prev.items and
                         any(t.y1 >= prev.box.y1 - 30 for t in prev.tables))
        infos.append(page_info(page, continued=continued))
    return infos


def page_info(page: pymupdf.Page, *, tables: bool = True,
              continued: bool = False) -> PageInfo:
    frames: list[pymupdf.Rect] = []
    items = atoms(page, frames)
    box = pymupdf.Rect()
    for a in items:
        box |= a.rect
    if not box.is_empty:
        for f in frames:  # a box's border sticks out past the text in it
            box |= f
    captions = []
    has_table_caption = False
    blocks = [b for b in page.get_text("dict")["blocks"] if b["type"] == 0 and b["lines"]]
    headings = _headings(blocks, box)
    for block in blocks:
        first = "".join(s["text"] for s in block["lines"][0]["spans"]).strip()
        if CAPTION.match(first):
            captions.append(pymupdf.Rect(block["bbox"]))
            has_table_caption |= first.lower().startswith(("table", "tab."))
    found = []
    # find_tables is slow (~0.1 s a page), so only ask where a table is likely.
    if tables and has_table_caption:
        try:
            found = [pymupdf.Rect(t.bbox) for t in page.find_tables().tables]
        except Exception:  # noqa: BLE001 - table detection is best effort
            found = []
        found += _ruled_tables(page, box, captions, found)
    elif tables and continued and box.height > 0:
        try:
            found = [pymupdf.Rect(t.bbox) for t in page.find_tables().tables]
        except Exception:  # noqa: BLE001
            found = []
        if not any(t.y0 < box.y0 + 30 for t in found):
            found += _continued_ruled_table(page, box)
    if found:
        # Shading or rules drawn across a table belong to the table: the table
        # rules decide where it may split, not one solid block.
        items = [a for a in items if a.text or not any(
            (a.rect & t).height > 0.5 * t.height and (a.rect & t).width > 0.8 * a.rect.width
            for t in found)]
    return PageInfo(page.number, items, box, captions, found, headings, frames)


def _headings(blocks: list[dict], box: pymupdf.Rect) -> list[pymupdf.Rect]:
    """Short blocks set larger or bolder than the body text: section headings,
    which must not be left alone at the bottom of a page."""
    sizes: Counter = Counter()
    for b in blocks:
        for line in b["lines"]:
            for s in line["spans"]:
                sizes[round(s["size"], 1)] += len(s["text"])
    if not sizes:
        return []
    body = sizes.most_common(1)[0][0]
    found = []
    for b in blocks:
        spans = [s for line in b["lines"] for s in line["spans"] if s["text"].strip()]
        text = "".join(s["text"] for s in spans).strip()
        if not spans or len(b["lines"]) > 2 or not 2 <= len(text) <= 120:
            continue
        bigger = min(s["size"] for s in spans) >= 1.15 * body
        bold = all(s["flags"] & 16 or "bold" in s["font"].lower() for s in spans)
        r = pymupdf.Rect(b["bbox"])
        if (bigger or bold) and r.width < 0.9 * box.width and not CAPTION.match(text):
            found.append(r)
    return found


def _rules(page: pymupdf.Page, box: pymupdf.Rect) -> list[pymupdf.Rect]:
    """Horizontal rules at least 40% as wide as the text."""
    return sorted((pymupdf.Rect(d["rect"]) for d in page.get_drawings()
                   if d["rect"].height < 2 and d["rect"].width > 0.4 * box.width),
                  key=lambda r: r.y0)


def _continued_ruled_table(page: pymupdf.Page, box: pymupdf.Rect) -> list[pymupdf.Rect]:
    """The rest of a rule-drawn table carried over from the previous page: from
    the top of the text to its bottom rule, the first rule after any repeated
    header rules at the top."""
    rules = [r for r in _rules(page, box) if r.y0 > box.y0 - 2]
    if not rules:
        return []
    later = [r for r in rules if r.y0 >= box.y0 + CAPTION_REACH]
    end = later[0] if later else rules[-1]
    xs = [r for r in rules if r.y0 <= end.y0]
    return [pymupdf.Rect(min(r.x0 for r in xs), box.y0, max(r.x1 for r in xs), end.y1)]


def _ruled_tables(page: pymupdf.Page, box: pymupdf.Rect, captions: list[pymupdf.Rect],
                  known: list[pymupdf.Rect]) -> list[pymupdf.Rect]:
    """Tables drawn with horizontal rules only (LaTeX booktabs: top, middle and
    bottom rule), which find_tables often misses: the span from the first rule
    after a "Table" caption to the third, or to the last one in reach."""
    rules = _rules(page, box)
    found = []
    for cap in captions:
        if any(abs(k.y0 - cap.y1) < CAPTION_REACH or abs(cap.y0 - k.y1) < CAPTION_REACH
               for k in known):
            continue
        below = [r for r in rules if r.y0 >= cap.y1 - 1 and r.y0 < cap.y1 + 500]
        if len(below) < 2 or below[0].y0 - cap.y1 > CAPTION_REACH:
            continue
        end = below[min(2, len(below) - 1)]
        x0 = min(r.x0 for r in below[:3])
        x1 = max(r.x1 for r in below[:3])
        found.append(pymupdf.Rect(x0, below[0].y0, x1, end.y1))
    return found


def _glue(info: PageInfo, x0: float, x1: float, usable: float) -> list[tuple[float, float]]:
    """Vertical ranges no cut may enter."""
    glue: list[tuple[float, float]] = []
    tables = [t for t in info.tables if t.x1 > x0 and t.x0 < x1]
    for t in tables:
        if t.height <= usable:
            glue.append((t.y0, t.y1))  # a table that fits stays whole
    solid = [a.rect for a in info.items if not a.text and a.rect.x1 > x0 and a.rect.x0 < x1]
    solid += tables
    caps = [c for c in info.captions if c.x1 > x0 and c.x0 < x1]
    glue += [(c.y0, c.y1) for c in caps]
    # A heading stays with what follows it.
    for h in info.headings:
        if not (h.x1 > x0 and h.x0 < x1):
            continue
        nxt = [a.rect.y0 for a in info.items
               if a.rect.y0 >= h.y1 - 0.5 and a.rect.x1 > x0 and a.rect.x0 < x1]
        if nxt:
            glue.append((h.y0, min(nxt) + 1))
    # Each caption stays with the nearest figure or table, above or below.
    # (Body text like "Table 1.1 compares..." also matches; it only glues if
    # something solid is that close.)
    for c in caps:
        near = [(r.y0 - c.y1, (c.y0, r.y0 + 1)) for r in solid
                if -1 <= r.y0 - c.y1 < CAPTION_REACH]
        near += [(c.y0 - r.y1, (r.y1 - 1, c.y1)) for r in solid
                 if -1 <= c.y0 - r.y1 < CAPTION_REACH]
        if near:
            glue.append(min(near)[1])
    return glue


def _row_gaps(spans: list[list[float]], table: pymupdf.Rect,
              items: list[Atom]) -> set[int]:
    """Indexes of gaps inside a too-tall table that are row breaks.
    First choice: gaps clearly wider than the gap between lines of one cell.
    If all gaps look alike, a row starts where the first column has text
    (continuation lines of a multi-line row leave it empty)."""
    idx = [i for i in range(len(spans) - 1)
           if spans[i][1] >= table.y0 - 1 and spans[i + 1][0] <= table.y1 + 1]
    if not idx:
        return set()
    sizes = [spans[i + 1][0] - spans[i][1] for i in idx]
    m = median(sizes)
    wide = {i for i, s in zip(idx, sizes) if s > 1.6 * m}
    if len(wide) >= 2:
        return wide
    first_col = table.x0 + 0.04 * table.width
    starts = {i for i in idx
              if any(a.text and a.rect.x0 <= first_col
                     and spans[i + 1][0] - 0.5 <= (a.rect.y0 + a.rect.y1) / 2 <= spans[i + 1][1] + 0.5
                     for a in items)}
    return (starts | wide) or set(idx)


def region(info: PageInfo, x0: float, x1: float, items: list[Atom], *,
           usable: float, pix: pymupdf.Pixmap | None = None) -> Region | None:
    if not items:
        return None
    spans = _merge([(a.rect.y0, a.rect.y1) for a in items])
    glue = _glue(info, x0, x1, usable)
    tall = [t for t in info.tables if t.height > usable and t.x1 > x0 and t.x0 < x1]
    for t in tall:  # a table's header stays with its first row
        rows = sorted(_row_gaps(spans, t, info.items))
        if len(rows) > 1:
            glue.append((t.y0, spans[rows[1]][1]))
    cuts = []
    for i in range(len(spans) - 1):
        y = (spans[i][1] + spans[i + 1][0]) / 2
        if any(g0 < y < g1 for g0, g1 in glue):
            continue
        inside = [t for t in tall if t.y0 < y < t.y1]
        if inside and not all(i in _row_gaps(spans, t, info.items) for t in inside):
            continue
        if pix is not None:
            y = best_cut(pix, spans[i][1], spans[i + 1][0], x0, x1)
            if y is None:
                continue
        cuts.append(y)
    # Frames count for a piece's width (so a callout's border isn't cut off),
    # not for where it may be cut.
    frames = [f for f in info.frames if x0 - 1 <= (f.x0 + f.x1) / 2 <= x1 + 1]
    return Region(info.pno, pymupdf.Rect(x0, spans[0][0] - 1, x1, spans[-1][1] + 1), cuts,
                  [a.rect for a in items] + frames)


# ----------------------------------------------------------------------- reflow


@dataclass
class Region:
    pno: int
    rect: pymupdf.Rect
    cuts: list[float]  # y values (page coords) where the region may be split
    items: list[pymupdf.Rect] = field(default_factory=list)  # what's inside


def _merge(intervals: list[tuple[float, float]]) -> list[list[float]]:
    merged: list[list[float]] = []
    for a, b in sorted(intervals):
        if merged and a <= merged[-1][1] + 0.5:
            merged[-1][1] = max(merged[-1][1], b)
        else:
            merged.append([a, b])
    return merged


def page_regions(page: pymupdf.Page, *, usable: float = 1e9,
                 pix: pymupdf.Pixmap | None = None,
                 info: PageInfo | None = None) -> tuple[list[Region], bool]:
    """Reading-order regions for one page, and whether it had two columns."""
    info = info or page_info(page)
    items, box = info.items, info.box
    if not items:
        return [], False
    gutter = find_gutter(page, items)
    if gutter is None:
        r = region(info, box.x0, box.x1, items, usable=usable, pix=pix)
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
            if r := region(info, x0, x1, side, usable=usable, pix=pix):
                regions.append(r)
        if i < len(bands):
            top, bottom = bands[i]
            band = [a for a in spanning if top <= a.rect.y0 and a.rect.y1 <= bottom + 0.5]
            if r := region(info, box.x0, box.x1, band, usable=usable, pix=pix):
                regions.append(r)
    return regions, True


# ------------------------------------------------------------------ page flow


@dataclass
class Frame:
    """The output page shape, in points."""
    width: float
    height: float
    left: float
    top: float
    right: float
    bottom: float

    @property
    def col(self) -> float:
        return self.width - self.left - self.right

    @property
    def usable(self) -> float:
        return self.height - self.top - self.bottom


@dataclass
class Placement:
    out_page: int
    pno: int
    clip: pymupdf.Rect
    target: pymupdf.Rect

    @property
    def scale(self) -> float:
        return self.target.width / self.clip.width


def _flow(src: pymupdf.Document, regions: list[Region], frame: Frame,
          whole: set[int], boxes: dict[int, pymupdf.Rect]
          ) -> tuple[pymupdf.Document, list[Placement]]:
    """Stack regions onto frame-shaped pages, cutting only at region cuts.
    Source pages in `whole` go out as one cropped page each instead."""
    out = pymupdf.open()
    placed: list[Placement] = []
    page = None
    cursor = 0.0

    def new_page():
        nonlocal page, cursor
        page = out.new_page(width=frame.width, height=frame.height)
        cursor = frame.top

    def place(pno: int, clip: pymupdf.Rect, scale: float):
        nonlocal cursor
        target = pymupdf.Rect(frame.left, cursor, frame.left + clip.width * scale,
                              cursor + clip.height * scale)
        page.show_pdf_page(target, src, pno, clip=clip, keep_proportion=True)
        placed.append(Placement(out.page_count - 1, pno, pymupdf.Rect(clip), target))
        cursor += target.height + GAP

    def clip_for(r: Region, top: float, bottom: float) -> pymupdf.Rect:
        """The piece top..bottom, only as wide as what it holds (but at least a
        column): one overlong line shrinks its own piece, not the whole page."""
        x1 = r.rect.x0 + frame.col
        for a in r.items:
            if a.y1 > top + 0.5 and a.y0 < bottom - 0.5:
                x1 = max(x1, a.x1)
        return pymupdf.Rect(r.rect.x0, top, min(x1, r.rect.x1), bottom)

    def scale_for(clip: pymupdf.Rect) -> float:
        return min(1.0, frame.col / clip.width) if clip.width > frame.col * 1.05 else 1.0

    done_whole: set[int] = set()
    new_page()
    for r in regions:
        if r.pno in whole:
            if r.pno in done_whole:
                continue
            done_whole.add(r.pno)
            box = (boxes[r.pno] + (-PAD, -PAD, PAD, PAD)) & src[r.pno].rect
            if cursor <= frame.top + 0.5:
                out.delete_page(-1)  # the empty page waiting for the next piece
            # A page that failed the checks goes out as it was, only cropped.
            page = out.new_page(width=box.width, height=box.height)
            page.show_pdf_page(page.rect, src, r.pno, clip=box)
            placed.append(Placement(out.page_count - 1, r.pno, pymupdf.Rect(box),
                                    pymupdf.Rect(page.rect)))
            new_page()
            continue
        top = r.rect.y0
        while top < r.rect.y1 - 0.5:
            remaining = frame.height - frame.bottom - cursor
            rest = clip_for(r, top, r.rect.y1)
            if rest.height * scale_for(rest) <= remaining:
                place(r.pno, rest, scale_for(rest))
                break
            fits = [c for c in r.cuts if top < c
                    and (c - top) * scale_for(clip_for(r, top, c)) <= remaining]
            if fits:
                piece = clip_for(r, top, max(fits))
                place(r.pno, piece, scale_for(piece))
                top = piece.y1
                new_page()
                continue
            if cursor > frame.top + 0.5:
                new_page()
                continue
            # A single figure, table or line taller than the page: shrink it to fit.
            piece = clip_for(r, top, min([c for c in r.cuts if c > top] or [r.rect.y1]))
            place(r.pno, piece, min(scale_for(piece), frame.usable / piece.height))
            top = piece.y1
            if top < r.rect.y1 - 0.5:
                new_page()
    if out.page_count > 1 and cursor <= frame.top + 0.5:
        out.delete_page(-1)
    return out, placed


# ---------------------------------------------------------------------- checks


@dataclass
class Problem:
    pno: int
    reason: str


def check(src: pymupdf.Document, out: pymupdf.Document, regions: list[Region],
          placed: list[Placement], whole: set[int] = frozenset()) -> list[Problem]:
    """Compare the output with the source, page by page:
    - words: every word in the page's regions falls in exactly one copied piece
      (a cut through a line would duplicate or drop words);
    - ink: the pieces of a page carry the same total ink as the source areas,
      and no single piece lost much (a missing image or clipped drawing shows
      up here). Ink is measured at the source's pixel size, also for pieces
      that were shrunk."""
    problems: list[Problem] = []
    by_page: dict[int, list[Placement]] = {}
    for p in placed:
        by_page.setdefault(p.pno, []).append(p)
    regs: dict[int, list[Region]] = {}
    for r in regions:
        regs.setdefault(r.pno, []).append(r)
    out_pix: dict[int, pymupdf.Pixmap] = {}
    for pno, pieces in by_page.items():
        page = src[pno]
        areas = [pieces[0].clip] if pno in whole else [r.rect for r in regs.get(pno, [])]
        # Every word in the copied areas must overlap exactly one piece: none
        # means it was dropped, two means a cut went through its line. (Words
        # are extracted once without a clip: clipped extraction garbles words
        # at the clip edge in some PDFs.)
        bad = 0
        for w in page.get_text("words"):
            r = pymupdf.Rect(w[:4])
            if not any(r.intersects(a) for a in areas) or r.is_empty:
                continue
            core = r + (0, r.height * 0.25, 0, -r.height * 0.25)
            if sum(1 for p in pieces if core.intersects(p.clip)) != 1:
                bad += 1
        if bad:
            problems.append(Problem(pno, f"{bad} word(s) cut or dropped"))
            continue
        src_pix = render_gray(page)
        totals = [0.0, 0.0]
        for p in pieces:
            if p.out_page not in out_pix:
                out_pix[p.out_page] = render_gray(out[p.out_page])
            a = ink(src_pix, p.clip)
            if abs(p.scale - 1) < 0.01:
                b = ink(out_pix[p.out_page], p.target)
            else:  # render the shrunk piece back at the source's pixel size
                zoom = INK_ZOOM / p.scale
                piece = out[p.out_page].get_pixmap(matrix=pymupdf.Matrix(zoom, zoom),
                                                   clip=p.target, colorspace=pymupdf.csGRAY,
                                                   alpha=False)
                b = ink(piece, pymupdf.Rect(0, 0, piece.width, piece.height), 1)
            totals[0] += a
            totals[1] += b
            # Ink can shift a little between neighbouring pieces when a cut runs
            # close to a border; a missing image or clipped drawing can't.
            if abs(a - b) > max(80, 0.2 * a):
                problems.append(Problem(pno, f"a piece lost ink ({b:.0f} vs {a:.0f})"))
                break
        else:
            a, b = totals
            if abs(a - b) > max(40, 0.03 * a):
                problems.append(Problem(pno, f"ink differs ({b:.0f} vs {a:.0f})"))
    return problems


def _build(src: pymupdf.Document, regions: list[Region], frame: Frame,
           boxes: dict[int, pymupdf.Rect], *, verify: bool, report
           ) -> pymupdf.Document:
    whole: set[int] = set()
    out, placed = _flow(src, regions, frame, whole, boxes)
    if verify:
        problems = check(src, out, regions, placed)
        if problems:
            for p in problems:
                report(f"page {p.pno + 1}: {p.reason}; sending it cropped instead")
            whole = {p.pno for p in problems}
            out, placed = _flow(src, regions, frame, whole, boxes)
    return out


def _save(src: pymupdf.Document, out: pymupdf.Document, out_path: Path,
          rotate: int = 0) -> Path:
    if rotate:
        for page in out:
            if page.rect.width > page.rect.height:
                page.set_rotation(rotate)
    out.set_metadata(src.metadata or {})
    out.save(out_path, garbage=3, deflate=True)
    return out_path


def reflow(src_path: Path, out_path: Path, *, min_share: float = 0.5,
           device: Device = DEVICES["move"], verify: bool = True,
           report=print) -> Path:
    """Two-column papers as one column on screen-shaped pages."""
    src = pymupdf.open(src_path)
    infos = page_infos(src)
    two_col, col_widths = 0, []
    for page, info in zip(src, infos):
        g = find_gutter(page, info.items) if info.items else None
        if g is not None:
            two_col += 1
            col_widths += [g - info.box.x0, info.box.x1 - g]
    if not len(src) or two_col / len(src) < min_share or not col_widths:
        raise NotTwoColumn(f"{two_col} of {len(src)} pages have two columns")

    col_w = median(col_widths)
    margin = 0.06 * col_w
    page_w = col_w + 2 * margin
    frame = Frame(page_w, page_w * device.aspect, margin, margin, margin,
                  page_w * device.bottom_reserve)
    regions: list[Region] = []
    for page, info in zip(src, infos):
        regions += page_regions(page, usable=frame.usable,
                                pix=render_gray(page) if verify else None, info=info)[0]
    boxes = {i.pno: i.box for i in infos if i.items}
    return _save(src, _build(src, regions, frame, boxes, verify=verify, report=report),
                 out_path)


# -------------------------------------------------------------------- sideways


def sideways(src_path: Path, out_path: Path, *, device: Device = DEVICES["move"],
             rotate: int = 0, verify: bool = True, report=print) -> Path:
    """One-column documents as wide strips for reading with the device turned
    sideways: each page's text column fills the long side of the screen, so text
    shows at about its printed size. rotate=90 stores the strips as upright
    pages turned a quarter, for devices that don't rotate wide pages."""
    src = pymupdf.open(src_path)
    infos = page_infos(src)
    widths = [i.box.width for i in infos if i.items]
    if not widths:
        raise ValueError("no text or images found in this PDF")
    col_w = median(widths)
    margin = 0.04 * col_w
    # The device's "page x of y" label covers a strip along the screen's
    # bottom edge: the page's bottom for wide pages, its right side for turned
    # ones (rotate=90 puts the page's right edge at the bottom of the screen).
    reserve = device.bottom_reserve / device.aspect  # as a share of the long side
    if rotate == 90:
        page_w = (col_w + 2 * margin) / (1 - reserve)
        label = page_w * reserve
        frame = Frame(page_w, page_w / device.aspect, margin, margin, margin + label, margin)
    else:
        page_w = col_w + 2 * margin
        page_h = page_w / device.aspect
        frame = Frame(page_w, page_h, margin, margin, margin, margin + page_h * device.bottom_reserve)
    regions: list[Region] = []
    for page, info in zip(src, infos):
        if not info.items:
            continue
        r = region(info, info.box.x0, info.box.x1, info.items, usable=frame.usable,
                   pix=render_gray(page) if verify else None)
        if r:
            regions.append(r)
    boxes = {i.pno: i.box for i in infos if i.items}
    return _save(src, _build(src, regions, frame, boxes, verify=verify, report=report),
                 out_path, rotate)
