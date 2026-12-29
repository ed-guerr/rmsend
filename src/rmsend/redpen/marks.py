"""Pen strokes on the edit pages, and what each one is (strike, caret, circle,
underline, wavy line, bracket, side bar), tied to the words it is about.
"""

from __future__ import annotations

from dataclasses import dataclass, field

from .. import pagemap
from .source import parse

# ---------------------------------------------------------------------- strokes


@dataclass
class Stroke:
    line: object                      # the rmscene Line
    pts: list[tuple[float, float]]    # mm on the page

    @property
    def box(self) -> tuple[float, float, float, float]:
        xs = [p[0] for p in self.pts]
        ys = [p[1] for p in self.pts]
        return min(xs), min(ys), max(xs), max(ys)

    @property
    def w(self) -> float:
        b = self.box
        return b[2] - b[0]

    @property
    def h(self) -> float:
        b = self.box
        return b[3] - b[1]

    @property
    def length(self) -> float:
        return sum(_dist(a, b) for a, b in zip(self.pts, self.pts[1:]))

    @property
    def mid(self) -> tuple[float, float]:
        b = self.box
        return (b[0] + b[2]) / 2, (b[1] + b[3]) / 2

    @property
    def straight(self) -> float:
        """1 for a straight line, near 0 for a scribble or loop."""
        return _dist(self.pts[0], self.pts[-1]) / self.length if self.length else 0.0

    @property
    def closed(self) -> bool:
        size = max(self.w, self.h)
        return size > 0 and _dist(self.pts[0], self.pts[-1]) < 0.35 * size and self.length > 2.2 * size

    @property
    def y_turns(self) -> int:
        """How often the stroke changes between going up and going down (wavy lines)."""
        turns, sign, last = 0, 0, self.pts[0][1]
        for _, y in self.pts[1:]:
            d = y - last
            if abs(d) < 0.25:
                continue
            s = 1 if d > 0 else -1
            if sign and s != sign:
                turns += 1
            sign, last = s, y
        return turns


def _dist(a, b) -> float:
    return ((a[0] - b[0]) ** 2 + (a[1] - b[1]) ** 2) ** 0.5


def page_strokes(meta: dict, page) -> list[Stroke]:
    width = pagemap.page_width_pt(meta)
    out = []
    for line in page.pen_lines:
        pts = pagemap.line_mm(line, width)
        if pts:
            out.append(Stroke(line, pts))
    return out


def _overlap_1d(a0, a1, b0, b1) -> float:
    return max(0.0, min(a1, b1) - max(a0, b0))


def _cluster(strokes: list[Stroke], gx: float, gy: float) -> list[list[Stroke]]:
    """Strokes near each other grouped: the letters of a word, the words of a note."""
    groups: list[list[Stroke]] = []
    boxes: list[list[float]] = []
    for s in sorted(strokes, key=lambda s: (s.box[1], s.box[0])):
        b = s.box
        hit = [i for i, g in enumerate(boxes)
               if b[0] - gx <= g[2] and g[0] <= b[2] + gx and b[1] - gy <= g[3] and g[1] <= b[3] + gy]
        if not hit:
            groups.append([s])
            boxes.append(list(b))
            continue
        first = hit[0]
        for i in reversed(hit[1:]):
            groups[first] += groups.pop(i)
            g = boxes.pop(i)
            boxes[first] = [min(boxes[first][0], g[0]), min(boxes[first][1], g[1]),
                            max(boxes[first][2], g[2]), max(boxes[first][3], g[3])]
        groups[first].append(s)
        g = boxes[first]
        boxes[first] = [min(g[0], b[0]), min(g[1], b[1]), max(g[2], b[2]), max(g[3], b[3])]
    return groups


def _group_box(g: list[Stroke]) -> tuple[float, float, float, float]:
    bs = [s.box for s in g]
    return min(b[0] for b in bs), min(b[1] for b in bs), max(b[2] for b in bs), max(b[3] for b in bs)


# ------------------------------------------------------------------------ marks


@dataclass
class Mark:
    kind: str                 # strike, circle, underline, wavy, caret, bracket, bar
    page: int
    y0: float
    y1: float
    tokens: list[int] = field(default_factory=list)   # words it covers
    at: int | None = None     # caret: insert before this token (None = after `after`)
    after: int | None = None  # caret: insert after this token
    side: str = ""            # bracket: "open" or "close"
    x: float = 0.0
    writing: list = field(default_factory=list)       # handwriting attached above it
    notes: list = field(default_factory=list)         # margin notes attached to it
    line: int = 0             # printed line number


@dataclass
class Note:
    """Handwriting: interlinear text, a margin note, the order box."""
    strokes: list[Stroke]
    page: int
    where: str                # "text", "margin", "order", "page"
    box: tuple[float, float, float, float]
    used: bool = False
    text: str | None = None


class Layout:
    """The embedded layout, with lookups."""

    def __init__(self, meta: dict):
        self.meta = meta
        self.src = parse(meta["source"], meta.get("name", ""))
        self.words = meta["words"]
        self.lines = meta["lines"]
        self.cols = meta["columns"]
        self.pitch = self._pitch()
        self.line_of_token = {}
        for li, line in enumerate(self.lines):
            for t in line["tokens"]:
                self.line_of_token[t] = li

    def _pitch(self) -> float:
        gaps = [b["y1"] - a["y1"] for a, b in zip(self.lines, self.lines[1:])
                if a["page"] == b["page"] and b["y1"] > a["y1"]]
        # Line to line within a paragraph: the smaller gaps (paragraphs add space).
        return sorted(gaps)[len(gaps) // 5] if gaps else 8.0

    def page_lines(self, page: int) -> list[int]:
        return [i for i, l in enumerate(self.lines) if l["page"] == page]

    def line_height(self, li: int) -> float:
        l = self.lines[li]
        return l["y1"] - l["y0"]

    def word_box(self, t: int):
        w = self.words[t]
        return None if w is None else (w[1], w[2], w[3], w[4])


def find_marks(lay: Layout, doc) -> tuple[list[Mark], list[Note], list[str]]:
    """Every mark and piece of handwriting on the pages, each tied to the words
    it is about. Returns (marks, notes, warnings)."""
    marks: list[Mark] = []
    notes: list[Note] = []
    warnings: list[str] = []
    text_x0, text_x1 = lay.cols["text"]
    notes_x0 = lay.cols["notes"][0]
    order = lay.cols["order"]
    last_page = None
    for page in doc.pages:
        strokes = page_strokes(lay.meta, page) if page.pen_lines else []
        if page.pdf_page is None:
            if strokes:
                notes.append(Note(strokes, last_page if last_page is not None else 0, "page",
                                  _group_box(strokes)))
            continue
        pno = page.pdf_page
        key = lay.meta.get("key_page")
        if key is not None and pno >= key:
            continue   # the key: marks there are practice, not edits
        last_page = pno
        lines = lay.page_lines(pno)
        writing: list[Stroke] = []
        margin: list[Stroke] = []
        order_ink: list[Stroke] = []
        for s in strokes:
            mx, my = s.mid
            if pno == 0 and order[0] <= mx <= order[2] and order[1] - 2 <= my <= order[3] + 2:
                order_ink.append(s)
            elif mx >= notes_x0 - 1:
                margin.append(s)
            elif (m := _classify(lay, s, pno, lines)) is not None:
                marks.append(m)
            else:
                writing.append(s)
        for g in _cluster(writing, 1.4, 0.9):
            # A caret or bracket is a stroke on its own; the same shape inside a
            # group of strokes is a letter of handwriting.
            lone = (_lone_mark(lay, g[0], pno, lines) if len(g) == 1
                    else _bracket_group(lay, g, pno, lines))
            if lone is not None:
                marks.append(lone)
            else:
                notes.append(Note(g, pno, "text", _group_box(g)))
        for g in _cluster(margin, 3.0, 2.2):
            notes.append(Note(g, pno, "margin", _group_box(g)))
        if order_ink:
            notes.append(Note(order_ink, pno, "order", _group_box(order_ink)))
    marks = _pair_brackets(lay, _join_lines(lay, _merge_strikes(marks)), warnings)
    _attach(lay, marks, notes)
    return marks, notes, warnings


def _classify(lay: Layout, s: Stroke, pno: int, lines: list[int]) -> Mark | None:
    """What a stroke in the text column is, or None for handwriting."""
    text_x0, text_x1 = lay.cols["text"]
    b = s.box
    mx, my = s.mid
    pitch = lay.pitch
    # A bar down the side of one or more paragraphs.
    covered = [li for li in lines if _overlap_1d(lay.lines[li]["y0"], lay.lines[li]["y1"], b[1], b[3]) > 0]
    tall = s.h >= 1.3 * pitch and s.w <= 3.5 and (b[2] <= text_x0 + 5 or b[0] >= text_x1 - 5)
    # Beside a single line it is short: a thin line wholly clear of the words,
    # covering the line (a bracket has feet, so is wider).
    short = (len(covered) == 1 and s.w <= 1.2 and not tall and not _has_feet(s)
             and _overlap_1d(lay.lines[covered[0]]["y0"], lay.lines[covered[0]]["y1"], b[1], b[3])
             >= 0.9 * lay.line_height(covered[0])
             and (b[2] < _line_x0(lay, covered[0]) - 0.3 or b[0] > _line_x1(lay, covered[0]) + 0.3))
    if tall or short:
        if covered:
            toks = [t for li in covered for t in lay.lines[li]["tokens"]]
            return Mark("bar", pno, b[1], b[3], toks, line=lay.lines[covered[0]]["n"])
    # A loop round words.
    if s.closed and s.w >= 4 and s.h >= 2.5:
        inside = [t for li in lines for t in lay.lines[li]["tokens"]
                  if (wb := lay.word_box(t)) and b[0] <= (wb[0] + wb[2]) / 2 <= b[2]
                  and b[1] <= (wb[1] + wb[3]) / 2 <= b[3]]
        if inside:
            return Mark("circle", pno, b[1], b[3], sorted(inside),
                        line=lay.lines[lay.line_of_token[min(inside)]]["n"])
    # Flat strokes: through words (strike) or under them (underline).
    if s.w >= 2.5 and s.h <= 3.2 and s.w > 2 * s.h:
        for li in lines:
            l = lay.lines[li]
            lh = l["y1"] - l["y0"]
            under = [t for t in l["tokens"] if (wb := lay.word_box(t))
                     and _overlap_1d(wb[0], wb[2], b[0], b[2]) >= 0.5 * (wb[2] - wb[0])]
            if not under:
                continue
            # Straight, or a flat back-and-forth scribble through the words.
            flat = s.straight > 0.75 or s.h <= 0.3 * lh
            if l["y0"] + 0.22 * lh <= my <= l["y1"] - 0.08 * lh and flat:
                return Mark("strike", pno, l["y0"], l["y1"], under, line=l["n"], x=b[0])
            if l["y1"] - 0.1 * lh <= my <= l["y1"] + 2.4:
                kind = "wavy" if s.y_turns >= 3 else "underline"
                return Mark(kind, pno, l["y0"], l["y1"], under, line=l["n"])
    return None


def _has_feet(s: Stroke) -> bool:
    """Both ends turn off the same side of the upright, as a bracket's do."""
    x0, _, x1, _ = s.box
    a, b = s.pts[0][0], s.pts[-1][0]
    return min(a, b) - x0 > 0.5 or x1 - max(a, b) > 0.5


def _line_x0(lay: Layout, li: int) -> float:
    boxes = [wb for t in lay.lines[li]["tokens"] if (wb := lay.word_box(t))]
    return min(wb[0] for wb in boxes) if boxes else lay.lines[li]["x0"]


def _line_x1(lay: Layout, li: int) -> float:
    boxes = [wb for t in lay.lines[li]["tokens"] if (wb := lay.word_box(t))]
    return max(wb[2] for wb in boxes) if boxes else lay.lines[li]["x1"]


def _bracket_group(lay: Layout, g: list[Stroke], pno: int, lines: list[int]) -> Mark | None:
    """A square bracket drawn in two or three strokes: one tall stroke and its feet."""
    if not 2 <= len(g) <= 3:
        return None
    x0, y0, x1, y1 = _group_box(g)
    w, h = x1 - x0, y1 - y0
    spine = max(g, key=lambda s: s.h)
    if w > 4.0 or w >= 0.6 * h or spine.h < 0.7 * h:
        return None
    for li in lines:
        l = lay.lines[li]
        lh = l["y1"] - l["y0"]
        if 0.5 * lh <= h <= 1.9 * lh and _overlap_1d(l["y0"], l["y1"], y0, y1) >= 0.5 * lh:
            vx = sorted(p[0] for p in spine.pts)[len(spine.pts) // 2]
            pts = [p for s in g for p in s.pts]
            right = sum(1 for p in pts if p[0] > vx + 0.4)
            left = sum(1 for p in pts if p[0] < vx - 0.4)
            return Mark("bracket", pno, l["y0"], l["y1"], [], side="open" if right >= left else "close",
                        x=(x0 + x1) / 2, line=l["n"])
    return None


def _merge_strikes(marks: list[Mark]) -> list[Mark]:
    """Several strokes through the same words (a scribble) are one strike."""
    out: list[Mark] = []
    for m in marks:
        if m.kind == "strike":
            same = next((o for o in out if o.kind == "strike" and o.page == m.page
                         and o.line == m.line and set(o.tokens) & set(m.tokens)), None)
            if same is not None:
                same.tokens = sorted(set(same.tokens) | set(m.tokens))
                same.x = min(same.x, m.x)
                continue
        out.append(m)
    return out


def _join_lines(lay: Layout, marks: list[Mark]) -> list[Mark]:
    """A wavy line, underline or strike carried on from the end of one line to
    the start of the next (one stroke a line) is one mark over the whole passage."""
    kinds = ("wavy", "underline", "strike")
    out: list[Mark] = []
    for m in sorted(marks, key=lambda m: (m.page, m.y0, m.x)):
        prev = next((o for o in reversed(out) if o.kind == m.kind), None) if m.kind in kinds else None
        if prev is not None and prev.tokens and m.tokens:
            a = lay.line_of_token.get(max(prev.tokens))
            b = lay.line_of_token.get(min(m.tokens))
            src = lay.src
            if (a is not None and b == a + 1
                    and src.tokens[max(prev.tokens)].block == src.tokens[min(m.tokens)].block
                    and max(prev.tokens) == max(lay.lines[a]["tokens"])
                    and min(m.tokens) == min(lay.lines[b]["tokens"])):
                prev.tokens = sorted(set(prev.tokens) | set(m.tokens))
                if prev.page == m.page:
                    prev.y1 = max(prev.y1, m.y1)
                prev.writing += m.writing
                continue
        out.append(m)
    return out


def _lone_mark(lay: Layout, s: Stroke, pno: int, lines: list[int]) -> Mark | None:
    """A caret or a square bracket (only ever a stroke on its own)."""
    b = s.box
    mx, my = s.mid
    # A caret: a small peak whose feet stand on a line of text.
    if 1.0 <= s.h <= 5.5 and s.w <= 6.5 and len(s.pts) >= 3:
        top = min(range(len(s.pts)), key=lambda i: s.pts[i][1])
        n = len(s.pts)
        feet = (s.pts[0][1], s.pts[-1][1])
        if 0.15 * n <= top <= 0.85 * n and min(feet) - s.pts[top][1] >= 0.5 * s.h:
            ax = s.pts[top][0]
            for li in lines:
                l = lay.lines[li]
                lh = l["y1"] - l["y0"]
                if l["y0"] + 0.3 * lh <= b[3] <= l["y1"] + 2.8:
                    toks = l["tokens"]
                    before = [t for t in toks if (wb := lay.word_box(t)) and (wb[0] + wb[2]) / 2 < ax]
                    after = [t for t in toks if t not in before]
                    return Mark("caret", pno, l["y0"], l["y1"], [], at=after[0] if after else None,
                                after=before[-1] if before else None, line=l["n"], x=ax)
    # A square bracket at the start or end of a passage.
    if s.w <= 3.2 and s.w < 0.6 * s.h:
        for li in lines:
            l = lay.lines[li]
            lh = l["y1"] - l["y0"]
            if 0.5 * lh <= s.h <= 1.9 * lh and _overlap_1d(l["y0"], l["y1"], b[1], b[3]) >= 0.5 * lh:
                ends = (s.pts[0][0] + s.pts[-1][0]) / 2
                side = "open" if ends > b[0] + 0.45 * s.w else "close"
                return Mark("bracket", pno, l["y0"], l["y1"], [], side=side, x=mx, line=l["n"])
    return None


def _pair_brackets(lay: Layout, marks: list[Mark], warnings: list[str]) -> list[Mark]:
    """Opening and closing brackets in reading order become one mark over the words between."""
    out = [m for m in marks if m.kind != "bracket"]
    brackets = sorted((m for m in marks if m.kind == "bracket"), key=lambda m: (m.page, m.y0, m.x))
    open_: Mark | None = None
    for m in brackets:
        if m.side == "open":
            if open_ is not None:
                warnings.append(f"line {open_.line}: a bracket with no closing bracket")
            open_ = m
        elif open_ is None:
            warnings.append(f"line {m.line}: a closing bracket with no opening bracket")
        else:
            toks = [t for t, w in enumerate(lay.words) if w is not None
                    and _after(w, open_) and _before(w, m)]
            if toks:
                out.append(Mark("bracket", open_.page, open_.y0, m.y1, toks, line=open_.line))
            open_ = None
    if open_ is not None:
        warnings.append(f"line {open_.line}: a bracket with no closing bracket")
    return out


def _after(w, m: Mark) -> bool:
    page, x0, y0, x1, y1 = w
    if page != m.page:
        return page > m.page
    if y1 < m.y0 + 0.5:
        return False
    return y0 > m.y1 - 0.5 or (x0 + x1) / 2 > m.x


def _before(w, m: Mark) -> bool:
    page, x0, y0, x1, y1 = w
    if page != m.page:
        return page < m.page
    if y0 > m.y1 - 0.5:
        return False
    return y1 < m.y0 + 0.5 or (x0 + x1) / 2 < m.x


def _attach(lay: Layout, marks: list[Mark], notes: list[Note]) -> None:
    """Handwriting written over a strike or caret is its new text; a margin
    note belongs to the mark (or line) at its height."""
    pitch = lay.pitch
    for m in marks:
        if m.kind not in ("strike", "caret"):
            continue
        if m.kind == "strike":
            xs = [lay.word_box(t) for t in m.tokens]
            x0, x1 = min(b[0] for b in xs) - 4, max(b[2] for b in xs) + 4
        else:
            x0, x1 = m.x - 15, m.x + 15
        best = None
        for n in notes:
            if n.used or n.where != "text" or n.page != m.page:
                continue
            nb = n.box
            above = m.y0 - pitch * 1.05 <= (nb[1] + nb[3]) / 2 <= m.y0 + 0.35 * (m.y1 - m.y0)
            if above and _overlap_1d(nb[0], nb[2], x0, x1) > 0:
                d = abs((nb[0] + nb[2]) / 2 - (x0 + x1) / 2)
                if best is None or d < best[0]:
                    best = (d, n)
        if best:
            best[1].used = True
            m.writing.append(best[1])
    priority = {"circle": 0, "underline": 0, "wavy": 0, "bracket": 0, "bar": 1, "strike": 2, "caret": 3}
    for n in notes:
        if n.used or n.where != "margin":
            continue
        nb = n.box
        best = None
        for m in marks:
            if m.page != n.page:
                continue
            gap = max(0.0, m.y0 - nb[3], nb[1] - m.y1)
            if gap <= 1.2 * pitch:
                key = (gap > 0.5, priority[m.kind], gap)
                if best is None or key < best[0]:
                    best = (key, m)
        if best:
            n.used = True
            best[1].notes.append(n)
