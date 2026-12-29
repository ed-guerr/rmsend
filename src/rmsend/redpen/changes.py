"""Marks and notes turned into changes (delete, replace, insert, comment,
rewrite, move, order), and changes turned into edits of the file.
"""

from __future__ import annotations

import difflib
import re
from dataclasses import dataclass, field

from .marks import Layout, Mark, Note
from .reading import (
    PROMPT_ORDER,
    PROMPT_PAGE,
    _context,
    _words,
    prompt_insert,
    prompt_loose,
    prompt_note,
    prompt_replace,
    read_note,
)

# ---------------------------------------------------------------------- changes


@dataclass
class Change:
    kind: str           # delete, replace, insert, comment, rewrite, move, order, unclear
    start: int          # span of the source text it is about (insert: start == end)
    end: int
    text: str = ""      # new text (replace, insert), the note (comment, unclear)
    instruction: str = ""   # rewrite: rephrase, tighten, simpler, expand, awk, example, tone:…
    dest: int | None = None  # move: where the text goes
    whole: bool = False      # move/delete of whole paragraphs
    order: list[int] = field(default_factory=list)
    line: int = 0
    target: str = ""    # the printed words it is about
    block_end: int = 0  # where a comment on this passage goes
    unread: bool = False
    note: Note | None = None
    options: list[str] = field(default_factory=list)

    def describe(self) -> str:
        what = {"delete": "delete", "replace": "replace", "insert": "insert",
                "comment": "comment", "rewrite": f"{self.instruction or 'rewrite'}",
                "move": "move", "order": "new paragraph order", "unclear": "unclear"}[self.kind]
        return what


KEYWORDS = {
    "rephrase": "rephrase", "reword": "rephrase", "rewrite": "rephrase",
    "tighten": "tighten", "shorten": "tighten", "shorter": "tighten", "trim": "tighten",
    "concise": "tighten",
    "simpler": "simpler", "simplify": "simpler", "simple": "simpler", "plainer": "simpler",
    "expand": "expand", "elaborate": "expand",
    "awk": "awk", "awkward": "awk",
}


def instruction(text: str) -> tuple[str, str]:
    """What a margin note asks for: (kind, detail). Kinds: stet, cut, move,
    rewrite (detail: rephrase, tighten, ...), order, comment."""
    t = " ".join(text.lower().split()).strip()
    bare = t.rstrip(".!")
    # A new paragraph order: "order 3 1 2", "¶ 3 1 2", "¶3 ¶1 ¶2" or just "3 1 2".
    if m := re.fullmatch(r"(?:new\s+)?(?:(?:re)?order|paragraphs?|paras?)?\s*[:\-]?\s*"
                         r"(\d+(?:[\s,;]+\d+)+)", bare.replace("¶", " ").strip()):
        return "order", " ".join(re.findall(r"\d+", m[1]))
    if re.fullmatch(r"stet", bare):
        return "stet", ""
    if re.fullmatch(r"(cut|delete|del|remove|cut this|delete this)", bare):
        return "cut", ""
    if re.search(r"(→|->|\bmove\b)", t):
        m = re.search(r"\b(after|before|start|end|top|bottom|beginning)\b", t)
        num = re.search(r"(\d+)", t)
        where = m[1] if m else ("after" if num else "")
        where = {"top": "start", "beginning": "start", "bottom": "end"}.get(where, where)
        if where in ("after", "before") and not num:
            return "comment", text
        if where:
            return "move", f"{where} {num[1]}" if num and where in ("after", "before") else where
    first = re.match(r"[a-z]+", t)
    if first and first[0] in KEYWORDS and len(bare.split()) <= 2:
        return "rewrite", KEYWORDS[first[0]]
    if re.match(r"(e\.?g\.?|example)\b", t):
        return "rewrite", "example"
    if m := re.match(r"tone\s*[:\-]?\s*(\w+)", t):
        return "rewrite", f"tone:{m[1]}"
    # A one-word note that is a misread rewrite keyword ("√eph-asc"). Only the
    # rewrite asks, which are always reviewed; never stet or cut.
    if len(t.split()) == 1:
        letters = re.sub(r"[^a-z]", "", t)
        near = difflib.get_close_matches(letters, [*KEYWORDS, "example"], n=1, cutoff=0.7)
        if len(letters) >= 4 and near:
            return "rewrite", KEYWORDS.get(near[0], near[0])
    return "comment", text.strip()


def _expand_markup(text: str, s: int, e: int) -> tuple[int, int]:
    """Grow a span over the markup wrapped round it (**…**, [..](url), [[…]])."""
    changed = True
    while changed:
        changed = False
        for mk in ("**", "__", "~~", "==", "`", "*", "_"):
            if text[s - len(mk):s] == mk and text[e:e + len(mk)] == mk:
                s, e, changed = s - len(mk), e + len(mk), True
                break
        if text[s - 1:s] == "[" and text.startswith("](", e):
            close = text.find(")", e)
            if close > 0:
                s, e, changed = s - 1, close + 1, True
        open_ = text.rfind("[[", 0, s)
        if open_ >= 0 and text.rfind("]]", 0, s) < open_ and text.startswith("]]", e):
            s, e, changed = open_, e + 2, True
    return s, e


def _delete_span(text: str, s: int, e: int) -> tuple[int, int]:
    s, e = _expand_markup(text, s, e)
    # Take one space with it, so no double space is left.
    if e < len(text) and text[e] == " ":
        e += 1
    elif s > 0 and text[s - 1] == " ":
        s -= 1
    return s, e


def _span(lay: Layout, toks: list[int]) -> tuple[int, int]:
    ts = [lay.src.tokens[t] for t in sorted(toks)]
    return ts[0].start, ts[-1].end


def _blocks_span(lay: Layout, toks: list[int]) -> tuple[int, int, list[int]]:
    blocks = sorted({lay.src.tokens[t].block for t in toks})
    return lay.src.blocks[blocks[0]].start, lay.src.blocks[blocks[-1]].end, blocks


def _insert_point(text: str, pos: int) -> int:
    """Step back over opening markup, so inserted words don't land inside **bold**."""
    while pos > 0 and text[pos - 1] in "*_~=`":
        pos -= 1
    return pos


def changes_from(lay: Layout, marks: list[Mark], notes: list[Note], read,
                 warnings: list[str]) -> list[Change]:
    """The edits the marks ask for, in reading order."""
    text = lay.src.text
    out: list[Change] = []

    def block_end_of(toks) -> int:
        return lay.src.blocks[lay.src.tokens[max(toks)].block].end

    for m in sorted(marks, key=lambda m: (m.page, m.y0)):
        passage = _words(lay, m.tokens)
        notes_text = []
        for n in m.notes:
            n.text = read_note(n, prompt_note(passage or _context(lay, [m.at or m.after or 0])), read)
            if n.text:
                notes_text.append(n.text)
        unread = any(n.text is None for n in m.notes)
        asks = [instruction(t) for t in notes_text]
        if m.kind == "strike":
            if any(k == "stet" for k, _ in asks):
                continue
            s, e = _span(lay, m.tokens)
            new = None
            for w in m.writing:
                w.text = read_note(w, prompt_replace(passage, _context(lay, m.tokens)), read)
                unread |= w.text is None
                if w.text:
                    new = w.text
            for k, d in asks:
                if k == "order":
                    out.append(_order_change(lay, [int(x) for x in d.split()], warnings))
            rewrite = next((d for k, d in asks if k == "rewrite"), None)
            plain = [t for (k, _), t in zip(asks, notes_text) if k == "comment"]
            if new is None and rewrite is None and plain:
                new = " ".join(plain)
            if unread and new is None:
                out.append(Change("unclear", s, e, "", line=m.line, target=passage,
                                  block_end=block_end_of(m.tokens), unread=True,
                                  note=(m.writing or m.notes or [None])[0]))
            elif rewrite:
                out.append(Change("rewrite", s, e, instruction=rewrite, line=m.line,
                                  target=passage, block_end=block_end_of(m.tokens)))
            elif new:
                out.append(Change("replace", s, e, new, line=m.line, target=passage,
                                  block_end=block_end_of(m.tokens)))
            else:
                ds, de = _delete_span(text, s, e)
                out.append(Change("delete", ds, de, line=m.line, target=passage,
                                  block_end=block_end_of(m.tokens)))
            continue
        if m.kind == "caret":
            if m.at is not None:
                pos = _insert_point(text, lay.src.tokens[m.at].start)
                before = lay.src.tokens[m.at - 1].text if m.at > 0 else ""
                after = lay.src.tokens[m.at].text
            else:
                pos = lay.src.tokens[m.after].end
                before, after = lay.src.tokens[m.after].text, ""
            ctx_toks = [m.at if m.at is not None else m.after]
            new = None
            for w in m.writing:
                w.text = read_note(w, prompt_insert(_context(lay, ctx_toks, 4).split(after)[0]
                                                    if after else before, after), read)
                unread |= w.text is None
                if w.text:
                    new = w.text
            if new is None and notes_text:
                new = " ".join(notes_text)
            bend = block_end_of(ctx_toks)
            if new:
                ins = f"{new} " if m.at is not None else f" {new}"
                out.append(Change("insert", pos, pos, ins, line=m.line,
                                  target=f"{before} ‸ {after}".strip(), block_end=bend))
            else:
                out.append(Change("unclear", pos, pos, "", line=m.line, unread=unread,
                                  target=f"{before} ‸ {after}".strip(), block_end=bend,
                                  note=(m.writing or m.notes or [None])[0]))
            continue
        # Marks that pick out a passage for a note: circle, underline, bracket, bar.
        if m.kind == "bar":
            s, e, _ = _blocks_span(lay, m.tokens)
        else:
            s, e = _span(lay, m.tokens)
        bend = block_end_of(m.tokens)
        if not asks:
            if m.kind == "wavy":
                out.append(Change("rewrite", s, e, instruction="rephrase", line=m.line,
                                  target=passage, block_end=bend))
            elif unread:
                out.append(Change("unclear", s, e, "", line=m.line, target=passage,
                                  block_end=bend, unread=True, note=m.notes[0]))
            else:
                warnings.append(f"line {m.line}: {m.kind} round \"{_short(passage)}\" with no note")
            continue
        for (k, detail), raw in zip(asks, notes_text):
            if k == "stet":
                continue
            if k == "order":
                out.append(_order_change(lay, [int(x) for x in detail.split()], warnings))
                continue
            if k == "cut":
                if m.kind == "bar":
                    ds, de = s, e
                    while de < len(text) and text[de] == "\n":
                        de += 1
                    out.append(Change("delete", ds, de, line=m.line, target=passage,
                                      whole=True, block_end=bend))
                else:
                    ds, de = _delete_span(text, s, e)
                    out.append(Change("delete", ds, de, line=m.line, target=passage,
                                      block_end=bend))
            elif k == "rewrite":
                out.append(Change("rewrite", s, e, instruction=detail, line=m.line,
                                  target=passage, block_end=bend))
            elif k == "move":
                dest = _move_dest(lay, detail, whole=m.kind == "bar")
                if dest is None:
                    warnings.append(f"line {m.line}: can't find where \"{raw}\" points to")
                    out.append(Change("comment", s, e, raw, line=m.line, target=passage,
                                      block_end=bend))
                else:
                    out.append(Change("move", s, e, raw, dest=dest, whole=m.kind == "bar",
                                      line=m.line, target=passage, block_end=bend))
            else:
                out.append(Change("comment", s, e, raw, line=m.line, target=passage,
                                  block_end=bend))
    out += _loose_notes(lay, notes, read, warnings)
    return out


def _short(s: str, n: int = 40) -> str:
    return s if len(s) <= n else s[: n - 1] + "…"


def _move_dest(lay: Layout, detail: str, whole: bool) -> int | None:
    blocks = [b for b in lay.src.blocks if b.para]
    if not blocks:
        return None
    if detail == "start":
        return blocks[0].start
    if detail == "end":
        return blocks[-1].end
    where, _, num = detail.partition(" ")
    b = lay.src.block_of_para(int(num)) if num.isdigit() else None
    if b is None:
        return None
    return b.end if where == "after" else b.start


def _nearest_line(lay: Layout, page: int, y: float) -> int | None:
    lines = lay.page_lines(page)
    if not lines:
        return None
    return min(lines, key=lambda li: abs((lay.lines[li]["y0"] + lay.lines[li]["y1"]) / 2 - y))


def _loose_notes(lay: Layout, notes: list[Note], read, warnings: list[str]) -> list[Change]:
    """Handwriting that isn't attached to a mark: the order box, margin notes
    beside a line, writing between lines, writing on added pages."""
    out = []
    for n in notes:
        if n.used:
            continue
        if n.where == "order":
            n.text = read_note(n, PROMPT_ORDER, read)
            nums = [int(x) for x in re.findall(r"\d+", n.text or "")]
            if n.text is None:
                out.append(Change("unclear", 0, 0, "", target="new ¶ order box", unread=True,
                                  note=n))
            elif nums:
                out.append(_order_change(lay, nums, warnings))
            continue
        if n.where == "page":
            n.text = read_note(n, PROMPT_PAGE, read)
            lines = lay.page_lines(n.page)
            li = lines[-1] if lines else None
            toks = lay.lines[li]["tokens"] if li is not None else []
            bend = lay.src.blocks[lay.src.tokens[toks[-1]].block].end if toks else len(lay.src.text)
            out.append(Change("comment" if n.text else "unclear", bend, bend, n.text or "",
                              line=lay.lines[li]["n"] if li is not None else 0,
                              target="(added page)", block_end=bend, unread=n.text is None, note=n))
            continue
        li = _nearest_line(lay, n.page, (n.box[1] + n.box[3]) / 2)
        if li is None:
            continue
        toks = lay.lines[li]["tokens"]
        bend = lay.src.blocks[lay.src.tokens[toks[-1]].block].end
        passage = _words(lay, toks)
        if n.where == "margin":
            n.text = read_note(n, prompt_note(passage), read)
        else:
            n.text = read_note(n, prompt_loose(passage), read)
        s, e = _span(lay, toks)
        if n.text is None or (n.where == "text" and n.text):
            # Writing between the lines with no caret or strike: ask what it is for.
            out.append(Change("unclear", s, e, n.text or "", line=lay.lines[li]["n"],
                              target=passage, block_end=bend, unread=n.text is None, note=n))
            continue
        if not n.text:
            continue
        k, detail = instruction(n.text)
        if k == "order":
            out.append(_order_change(lay, [int(x) for x in detail.split()], warnings))
            continue
        if k == "rewrite":
            out.append(Change("rewrite", s, e, instruction=detail, line=lay.lines[li]["n"],
                              target=passage, block_end=bend))
        else:
            out.append(Change("comment", s, e, n.text, line=lay.lines[li]["n"], target=passage,
                              block_end=bend))
    return out


def _fix_order(nums: list[int], valid) -> list[int]:
    """Join digits a reading split ("1 1 10" → "11 10") while that removes
    numbers that are missing or repeated."""
    def bad(ns):
        return sum(1 for i, n in enumerate(ns) if not valid(n) or n in ns[:i])
    while bad(nums):
        best = None
        for i in range(len(nums) - 1):
            joined = int(f"{nums[i]}{nums[i + 1]}")
            if valid(joined):
                cand = nums[:i] + [joined] + nums[i + 2:]
                if bad(cand) < bad(nums) and (best is None or bad(cand) < bad(best)):
                    best = cand
        if best is None:
            break
        nums = best
    return nums


def _order_change(lay: Layout, nums: list[int], warnings: list[str]) -> Change:
    """Paragraphs written in the order box are rearranged among their own places."""
    nums = _fix_order(nums, lambda n: lay.src.block_of_para(n) is not None)
    text = lay.src.text
    blocks = []
    for n in nums:
        b = lay.src.block_of_para(n)
        if b is None or b in blocks:
            warnings.append(f"new order: there is no ¶{n} (or it appears twice)")
            continue
        blocks.append(b)
    slots = sorted(blocks, key=lambda b: b.start)
    if len(blocks) < 2:
        return Change("comment", 0, 0, f"new order: {' '.join(map(str, nums))}",
                      target="new ¶ order box")
    start, end = slots[0].start, slots[-1].end
    pieces, pos = [], start
    for slot, block in zip(slots, blocks):
        pieces.append(text[pos:slot.start])
        pieces.append(text[block.start:block.end])
        pos = slot.end
    pieces.append(text[pos:end])
    return Change("order", start, end, "".join(pieces), order=[b.para for b in blocks],
                  target=f"¶ {' '.join(str(b.para) for b in blocks)}")


# ---------------------------------------------------------------------- applying


def primitives(c: Change, text: str, choice: str | None = None,
               style: str = "plain") -> list[tuple[int, int, str]]:
    """The text replacements a change makes. style "critic" writes CriticMarkup
    for Obsidian instead of the change itself."""
    old = text[c.start:c.end]
    critic = style == "critic"
    if c.kind == "delete":
        if critic:
            core = old.strip()
            lead = old[: len(old) - len(old.lstrip())]
            trail = old[len(old.rstrip()):]
            return [(c.start, c.end, f"{lead}{{--{core}--}}{trail}")]
        return [(c.start, c.end, "")]
    if c.kind in ("replace", "rewrite"):
        new = choice if choice is not None else c.text
        if critic:
            label = f"{{>>red pen: {c.instruction}, model suggestion<<}}" if c.kind == "rewrite" else ""
            return [(c.start, c.end, f"{{~~{old}~>{new}~~}}{label}")]
        return [(c.start, c.end, new)]
    if c.kind == "insert":
        new = choice if choice is not None else c.text
        if critic:
            core = new.strip()
            return [(c.start, c.start, new.replace(core, f"{{++{core}++}}"))]
        return [(c.start, c.start, new)]
    if c.kind in ("comment", "unclear"):
        note = choice if choice is not None else c.text
        if critic:
            if c.start == c.end:
                return [(c.start, c.start, f"{{>>red pen: {note}<<}}")]
            return [(c.start, c.end, f"{{=={old}==}}{{>>red pen: {note}<<}}")]
        at = c.block_end or c.end
        return [(at, at, f"\n<!-- red pen: {note} -->")]
    if c.kind == "move":
        moved = old.strip()
        if c.whole:
            ds, de = c.start, c.end
            while de < len(text) and text[de] == "\n":
                de += 1
            if de == c.end:   # the last paragraph: take the blank line before it instead
                while ds > 0 and text[ds - 1] == "\n":
                    ds -= 1
            if c.dest == 0 or text[c.dest - 1:c.dest] == "\n":
                ins = f"{moved}\n\n"
            else:
                ins = f"\n\n{moved}"
        else:
            ds, de = _delete_span(text, c.start, c.end)
            at_start = c.dest > 0 and text[c.dest - 1:c.dest] == "\n" or c.dest == 0
            ins = f"{moved} " if at_start else f" {moved}"
        if critic:
            return [(ds, de, f"{{--{text[ds:de].strip()}--}}"),
                    (c.dest, c.dest, f"{{++{ins.strip()}++}}{{>>red pen: moved from line {c.line}<<}}")]
        return [(ds, de, ""), (c.dest, c.dest, ins)]
    if c.kind == "order":
        if critic:
            nums = " ".join(map(str, c.order))
            return [(c.start, c.start, f"{{>>red pen: new paragraph order ¶ {nums}<<}}")]
        return [(c.start, c.end, c.text)]
    raise ValueError(c.kind)


class Conflict(Exception):
    pass


def apply(text: str, edits: list[tuple[int, int, str]]) -> str:
    """All replacements at once (positions are in `text`); overlapping ones raise Conflict."""
    edits = sorted(edits, key=lambda e: (e[0], e[1]))
    for a, b in zip(edits, edits[1:]):
        if b[0] < a[1] or (b[0] == a[0] and a[0] != a[1] and b[0] != b[1]):
            raise Conflict(f"two changes overlap at character {b[0]}")
    for s, e, new in reversed(edits):
        text = text[:s] + new + text[e:]
    return text


def overlaps(done: list[tuple[int, int, str]], new: list[tuple[int, int, str]]) -> bool:
    for s, e, _ in new:
        for ds, de, _ in done:
            if s < de and ds < e:
                return True
            if s == e and ds < s < de:
                return True
    return False


class Remap:
    """Positions in the text as it was sent, moved to the file as it is now.
    Positions inside lines that changed since have nowhere to go (None)."""

    def __init__(self, old: str, new: str):
        self.same = old == new
        if self.same:
            return
        ol, nl = old.splitlines(keepends=True), new.splitlines(keepends=True)
        ostart = [0]
        for l in ol:
            ostart.append(ostart[-1] + len(l))
        nstart = [0]
        for l in nl:
            nstart.append(nstart[-1] + len(l))
        self.ranges = []   # (old_start, old_end, delta)
        for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, ol, nl, autojunk=False).get_opcodes():
            if tag == "equal":
                self.ranges.append((ostart[i1], ostart[i2], nstart[j1] - ostart[i1]))

    def pos(self, p: int, end: bool = False) -> int | None:
        if self.same:
            return p
        for a, b, d in self.ranges:
            if a <= p < b or (end and a < p <= b):
                return p + d
        return None

    def edits(self, edits: list[tuple[int, int, str]]) -> list[tuple[int, int, str]] | None:
        out = []
        for s, e, new in edits:
            ns = self.pos(s, end=s == e and s > 0)
            ne = ns if s == e else self.pos(e, end=True)
            if ns is None or ne is None:
                return None
            out.append((ns, ne, new))
        return out
