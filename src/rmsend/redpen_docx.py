"""Red-pen editing for Word files.

A .docx is shown on the device as text, exactly like a Markdown draft: its
paragraphs become Markdown lines (headings, list items, bold and italic), and
every character of that text remembers where it is in the Word file. The marks
that come back are written into a copy of the file as Word tracked changes and
comments, so the review happens in Word with Accept and Reject. The original
file is never changed.

Only the body's paragraphs are shown. Tables, text boxes, headers, footers and
footnotes stay as they are; images stay where they are.
"""

from __future__ import annotations

import copy
import datetime as dt
import difflib
import re
from dataclasses import dataclass, field
from pathlib import Path

from . import redpen

W = "http://schemas.openxmlformats.org/wordprocessingml/2006/main"
W14 = "http://schemas.microsoft.com/office/word/2010/wordml"
XML_SPACE = "{http://www.w3.org/XML/1998/namespace}space"
AUTHOR = "Red pen"
INITIALS = "RP"
TRACKED = ("ins", "del", "moveFrom", "moveTo")
# Characters that mean something in Markdown: escaped so the page shows them as written.
SPECIAL = set("\\*_`[]~=<!#|>")


def q(tag: str) -> str:
    return f"{{{W}}}{tag}"


class DocxError(ValueError):
    pass


def is_docx(path: Path) -> bool:
    return path.suffix.lower() == ".docx"


# ---------------------------------------------------------------------- reading


@dataclass
class Loc:
    run: object      # the w:r element
    child: object    # its w:t, w:tab or w:br
    off: int         # character within a w:t


@dataclass
class Para:
    p: object        # the w:p element
    head: int        # where its Markdown line starts (any "# " or "- " first)
    start: int       # its first character of text
    end: int         # after its last character of text
    line_end: int    # where its Markdown line ends


@dataclass
class DocxText:
    md: str
    locs: list                  # for each character of md: a Loc, or None for markup
    paras: list[Para]
    tables: int
    doc: object                 # the python-docx Document
    title: str = ""

    def para_md(self, para: Para) -> str:
        return self.md[para.head:para.line_end]


def load(path: Path) -> DocxText:
    import docx

    try:
        d = docx.Document(str(path))
    except Exception as exc:  # python-docx raises many kinds for a bad file
        raise DocxError(f"can't read {path.name} as a Word file: {exc}") from exc
    return read(d)


def _on(rpr, tag: str) -> bool:
    if rpr is None:
        return False
    el = rpr.find(q(tag))
    return el is not None and el.get(q("val"), "true").lower() not in ("0", "false", "off")


def _own_runs(p):
    """The runs of a paragraph, in order: not those of text boxes inside it."""
    for r in p.iter(q("r")):
        up = r.getparent()
        while up is not None and up.tag != q("p"):
            up = up.getparent()
        if up is p:
            yield r


def _chars(p):
    """(character, Loc, style) for the visible text of a paragraph."""
    for r in _own_runs(p):
        rpr = r.find(q("rPr"))
        style = "b" if _on(rpr, "b") else ("i" if _on(rpr, "i") else "")
        for child in r:
            if child.tag == q("t"):
                for k, ch in enumerate(child.text or ""):
                    yield ch, Loc(r, child, k), style
            elif child.tag in (q("tab"), q("br"), q("cr")):
                yield " ", Loc(r, child, 0), style
            elif child.tag == q("noBreakHyphen"):
                yield "-", Loc(r, child, 0), style


def _kind(p, d) -> tuple[str, int]:
    from docx.text.paragraph import Paragraph

    try:
        name = Paragraph(p, d._body).style.name or ""
    except (KeyError, AttributeError, ValueError):
        name = ""
    if m := re.match(r"Heading (\d)", name):
        return "heading", min(int(m[1]), 6)
    if name == "Title":
        return "heading", 1
    ppr = p.find(q("pPr"))
    num = ppr.find(q("numPr")) if ppr is not None else None
    if num is not None or name.startswith("List"):
        lvl = num.find(q("ilvl")) if num is not None else None
        return "item", int(lvl.get(q("val"), "0")) if lvl is not None else 0
    return "para", 0


def _marker(old: str, new: str) -> str:
    close = {"b": "**", "i": "*"}.get(old, "")
    open_ = {"b": "**", "i": "*"}.get(new, "")
    return close + open_


def read(d) -> DocxText:
    body = d.element.body
    for tag in TRACKED:
        if body.find(f".//{q(tag)}") is not None:
            raise DocxError("the document already has tracked changes: accept or reject them "
                            "in Word first (Review → Accept/Reject), then send it")
    parts: list[str] = []
    locs: list = []
    paras: list[Para] = []
    tables = 0
    pos = 0

    def add(s: str, loc=None) -> None:
        nonlocal pos
        parts.append(s)
        locs.extend([loc] * len(s))
        pos += len(s)

    for el in body.iterchildren():
        if el.tag == q("tbl"):
            tables += 1
            continue
        if el.tag != q("p"):
            continue
        chars = list(_chars(el))
        while chars and chars[0][0].isspace():
            chars.pop(0)
        while chars and chars[-1][0].isspace():
            chars.pop()
        if not chars:
            continue
        kind, level = _kind(el, d)
        if paras:
            add("\n\n")
        head = pos
        if kind == "heading":
            add("#" * level + " ")
        elif kind == "item":
            add("  " * level + "- ")
        start = pos
        style = ""
        for k, (ch, loc, st) in enumerate(chars):
            if st != style:
                add(_marker(style, st))
                style = st
            # Escape Markdown's own characters, and anything that could start a
            # line as a list, quote, table or heading.
            if ch in SPECIAL or (k == 0 and not ch.isalpha()):
                add("\\")
            add(ch, loc)
        end = pos
        add(_marker(style, ""))
        paras.append(Para(el, head, start, end, pos))
    title = (d.core_properties.title or "").strip()
    return DocxText("".join(parts), locs, paras, tables, d, title)


# ---------------------------------------------------------------------- edits


@dataclass
class Op:
    s: int           # Markdown positions in the file as it is now
    e: int
    new: str         # Markdown text to put in its place


@dataclass
class Note:
    s: int
    e: int
    text: str


@dataclass
class Plan:
    ops: list[Op] = field(default_factory=list)
    notes: list[Note] = field(default_factory=list)
    left_out: list[str] = field(default_factory=list)


def plan(changes: list, original: str, current: DocxText, rewrite=None) -> Plan:
    """Tracked changes and comments for the changes found (positions in the
    Markdown as sent, fitted to the file as it is now)."""
    out = Plan()
    remap = redpen.Remap(original, current.md)
    taken: list[tuple[int, int, str]] = []

    def span(s: int, e: int):
        ns = remap.pos(s)
        ne = remap.pos(e, end=True)
        return None if ns is None or ne is None else (ns, ne)

    for c in changes:
        label = f"line {c.line}: {c.describe()}"
        comment = None
        choice = None
        if c.kind == "rewrite":
            opts = rewrite(c) if rewrite else []
            if opts:
                choice = opts[0]
                comment = f"{c.instruction} (model suggestion)"
                if len(opts) > 1:
                    comment += ". Other options: " + " | ".join(
                        f"{i}) {o}" for i, o in enumerate(opts[1:], 2))
            else:
                comment = c.instruction
        elif c.kind == "unclear":
            comment = f"unclear mark at line {c.line}" + (f": {c.text}" if c.text else "")
        elif c.kind == "comment":
            comment = c.text
        edits = []
        if c.kind not in ("comment", "unclear") and not (c.kind == "rewrite" and choice is None):
            edits = redpen.primitives(c, original, choice, "plain")
            edits = remap.edits(edits)
            if edits is None or redpen.overlaps(taken, edits):
                out.left_out.append(label)
                continue
            taken += edits
            for s, e, new in edits:
                out.ops += _refine(current, s, e, new)
        if comment:
            sp = span(c.start, c.end)
            if sp is None:
                out.left_out.append(label)
                continue
            out.notes.append(Note(sp[0], sp[1], comment))
    return out


def _refine(t: DocxText, s: int, e: int, new: str) -> list[Op]:
    """A replacement of whole paragraphs (a new order) as paragraphs taken out
    and put in, so the ones that stay aren't touched."""
    if s == e or "\n\n" not in new or "\n\n" not in t.md[s:e]:
        return [Op(s, e, new)]
    inside = [i for i, P in enumerate(t.paras) if s <= P.head and P.line_end <= e]
    old = [t.para_md(t.paras[i]) for i in inside]
    if not inside or "\n\n".join(old) != t.md[s:e]:
        return [Op(s, e, new)]
    want = new.split("\n\n")
    ops: list[Op] = []
    sm = difflib.SequenceMatcher(None, old, want, autojunk=False)
    for tag, i1, i2, j1, j2 in sm.get_opcodes():
        if tag == "equal":
            continue
        if tag in ("delete", "replace"):
            first, last = t.paras[inside[i1]], t.paras[inside[i2 - 1]]
            ops.append(Op(first.head, last.line_end, ""))
        if tag in ("insert", "replace"):
            text = "\n\n".join(want[j1:j2])
            if i1 < len(inside):
                at = t.paras[inside[i1]].head
                ops.append(Op(at, at, text + "\n\n"))
            else:
                at = t.paras[inside[-1]].line_end
                ops.append(Op(at, at, "\n\n" + text))
    return ops


# ---------------------------------------------------------------------- writing


class Writer:
    """Applies a plan to the Word document as tracked changes and comments."""

    def __init__(self, t: DocxText):
        self.t = t
        self.doc = t.doc
        self.body = self.doc.element.body
        ids = [int(v) for el in self.body.iter() if (v := el.get(q("id"))) and v.isdigit()]
        self.next_id = max(ids, default=0) + 1
        self.date = dt.datetime.now(dt.timezone.utc).replace(microsecond=0).isoformat().replace(
            "+00:00", "Z")
        self.changes = 0
        self.comments = 0

    # -- helpers

    def _rev(self, tag: str):
        from docx.oxml import OxmlElement

        el = OxmlElement(f"w:{tag}")
        el.set(q("id"), str(self.next_id))
        el.set(q("author"), AUTHOR)
        el.set(q("date"), self.date)
        self.next_id += 1
        return el

    def _mapped(self, s: int, e: int) -> list[int]:
        return [i for i in range(max(0, s), min(e, len(self.t.locs))) if self.t.locs[i] is not None]

    def _para_of(self, pos: int) -> int:
        """The paragraph a position belongs to (between paragraphs: the one before)."""
        k = 0
        for i, P in enumerate(self.t.paras):
            if P.head <= pos:
                k = i
        P = self.t.paras[k]
        if pos < P.start and k > 0 and pos < P.head:
            return k - 1
        return k

    # -- splitting runs so every edge of an edit is the edge of a run

    def split_all(self, positions: set[int]) -> None:
        cuts = set()
        for pos in positions:
            k = next((i for i in range(max(0, pos), len(self.t.locs)) if self.t.locs[i] is not None), None)
            if k is not None:
                cuts.add(k)
        for k in sorted(cuts, reverse=True):
            prev = next((i for i in range(k - 1, -1, -1) if self.t.locs[i] is not None), None)
            if prev is None or self.t.locs[prev].run is not self.t.locs[k].run:
                continue
            _split_before(self.t.locs[k])
        again = read(self.doc)
        if again.md != self.t.md:
            raise DocxError("internal error: the text changed while preparing the edits")
        self.t = again
        # Paragraphs as they are before any edit: what a moved paragraph is copied from.
        self.pristine = [copy.deepcopy(P.p) for P in again.paras]

    def _run(self, i: int):
        return self.t.locs[i].run

    # -- the edits

    def delete(self, s: int, e: int) -> list:
        """Mark the text in [s, e) deleted; returns the w:del elements."""
        out = []
        idx = self._mapped(s, e)
        runs = []
        for i in idx:
            r = self._run(i)
            if not runs or runs[-1] is not r:
                runs.append(r)
        for r in runs:
            if r.getparent().tag == q("del"):
                continue
            d = self._rev("del")
            r.addprevious(d)
            d.append(r)
            for child in r:
                if child.tag == q("t"):
                    child.tag = q("delText")
                elif child.tag == q("instrText"):
                    child.tag = q("delInstrText")
            out.append(d)
        if out:
            self.changes += 1
        self._delete_marks(s, e)
        return out

    def _delete_marks(self, s: int, e: int) -> None:
        """Delete the paragraph marks the edit takes out: a paragraph deleted
        whole goes with its mark, two paragraphs a deletion runs across are
        joined. A mark is only taken out when a paragraph follows straight
        after (not a table, not the end of the document); otherwise an empty
        paragraph is left."""
        paras = self.t.paras
        done = set()
        for i, P in enumerate(paras):
            sep_after = i + 1 < len(paras) and s <= P.line_end and paras[i + 1].head <= e
            sep_before = i > 0 and s <= paras[i - 1].line_end and P.head <= e
            whole = s <= P.start and P.end <= e
            if whole and (sep_after or sep_before):
                if _joinable(P.p):
                    done.add(i)
                elif sep_before and not (s <= paras[i - 1].start) and _joinable(paras[i - 1].p) \
                        and paras[i - 1].p.getnext() is P.p:
                    done.add(i - 1)
            elif sep_after and not (s <= paras[i + 1].start and paras[i + 1].end <= e) \
                    and _joinable(P.p):
                done.add(i)   # two paragraphs joined
        for i in done:
            self._mark_paragraph(paras[i].p, "del")

    def _mark_paragraph(self, p, tag: str) -> None:
        from docx.oxml import OxmlElement

        ppr = p.find(q("pPr"))
        if ppr is None:
            ppr = OxmlElement("w:pPr")
            p.insert(0, ppr)
        rpr = ppr.find(q("rPr"))
        if rpr is None:
            rpr = OxmlElement("w:rPr")
            tail = next((c for c in ppr if c.tag in (q("sectPr"), q("pPrChange"))), None)
            if tail is not None:
                tail.addprevious(rpr)
            else:
                ppr.append(rpr)
        if rpr.find(q(tag)) is None:
            rpr.insert(0, self._rev(tag))

    def insert(self, pos: int, new: str, after=None) -> object | None:
        """Put Markdown text in at a position as tracked insertions. `after`: an
        element to put it straight after (a replacement follows what it replaces)."""
        pieces = new.split("\n\n")
        k = self._para_of(pos)
        P = self.t.paras[k]
        before = self._mapped(P.start, min(pos, P.end))
        here = self._mapped(max(pos, P.start), P.end)
        if len(pieces) > 1:
            if pieces[-1] == "" and not before:
                for piece in pieces[:-1]:
                    P.p.addprevious(self._new_paragraph(piece, P))
                self.changes += 1
                return None
            if pieces[0] == "" and not here:
                anchor = P.p
                for piece in pieces[1:]:
                    if piece:
                        para = self._new_paragraph(piece, P)
                        anchor.addnext(para)
                        anchor = para
                self.changes += 1
                return None
            new = " ".join(x for x in pieces if x)
        if not new.strip():
            return None
        base = self._run(before[-1]) if before else (self._run(here[0]) if here else None)
        ins = self._rev("ins")
        for r in self._runs_for(new, base):
            ins.append(r)
        if after is not None:
            after.addnext(ins)
        elif here:
            _outer(self._run(here[0])).addprevious(ins)
        elif before:
            _outer(self._run(before[-1])).addnext(ins)
        else:
            P.p.append(ins)
        self.changes += 1
        return ins

    def _runs_for(self, md: str, base) -> list:
        from docx.oxml import OxmlElement

        md = redpen.HEADING.sub("", md, count=1)
        md = redpen.ITEM.sub("", md, count=1)
        chars = redpen._display(md, 0)
        groups: list[tuple[str, str]] = []
        for ch, _, st in chars:
            st = "" if st == "c" else st
            if groups and groups[-1][1] == st:
                groups[-1] = (groups[-1][0] + ch, st)
            else:
                groups.append((ch, st))
        out = []
        for text, st in groups:
            r = OxmlElement("w:r")
            rpr = copy.deepcopy(base.find(q("rPr"))) if base is not None and base.find(q("rPr")) is not None else None
            if st and rpr is None:
                rpr = OxmlElement("w:rPr")
            if rpr is not None:
                for tag in ("ins", "del", "rPrChange"):
                    for el in rpr.findall(q(tag)):
                        rpr.remove(el)
                if st == "b" and not _on(rpr, "b"):
                    _set_flag(rpr, "b")
                if st == "i" and not _on(rpr, "i"):
                    _set_flag(rpr, "i")
                r.append(rpr)
            t = OxmlElement("w:t")
            t.text = text
            t.set(XML_SPACE, "preserve")
            r.append(t)
            out.append(r)
        return out

    def _new_paragraph(self, piece: str, ref: Para):
        """A whole new paragraph, marked inserted: a copy of the paragraph it was
        moved from when there is one, else built in the style of `ref`."""
        from docx.oxml import OxmlElement

        source = next((i for i, P in enumerate(self.t.paras)
                       if self.t.para_md(P).strip() == piece.strip()), None)
        if source is not None:
            p = copy.deepcopy(self.pristine[source])
            _clean_copy(p)
            for r in list(_own_runs(p)):
                ins = self._rev("ins")
                r.addprevious(ins)
                ins.append(r)
        else:
            p = OxmlElement("w:p")
            ppr = ref.p.find(q("pPr"))
            if ppr is not None:
                ppr = copy.deepcopy(ppr)
                for el in ppr.findall(q("sectPr")) + ppr.findall(q("rPr")):
                    ppr.remove(el)
                p.append(ppr)
            first = next(iter(_own_runs(ref.p)), None)
            ins = self._rev("ins")
            for r in self._runs_for(piece, first):
                ins.append(r)
            p.append(ins)
        self._mark_paragraph(p, "ins")
        return p

    def comment(self, s: int, e: int, text: str) -> None:
        from docx.oxml import OxmlElement

        idx = self._mapped(s, e)
        if not idx:   # a point: the word after it (or before it)
            k = self._para_of(s)
            P = self.t.paras[k]
            after = self._mapped(s, P.end)
            idx = after[:1] or self._mapped(P.start, s)[-1:]
        if not idx:
            return
        first, last = _outer(self._run(idx[0])), _outer(self._run(idx[-1]))
        c = self.doc.comments.add_comment(text=text, author=AUTHOR, initials=INITIALS)
        cid = str(c.comment_id)
        start = OxmlElement("w:commentRangeStart")
        start.set(q("id"), cid)
        end = OxmlElement("w:commentRangeEnd")
        end.set(q("id"), cid)
        ref = OxmlElement("w:r")
        mark = OxmlElement("w:commentReference")
        mark.set(q("id"), cid)
        ref.append(mark)
        first.addprevious(start)
        # Take in a replacement written just after the words.
        while (nxt := last.getnext()) is not None and nxt.tag in (q("ins"), q("del")):
            last = nxt
        last.addnext(end)
        end.addnext(ref)
        self.comments += 1


def _joinable(p) -> bool:
    """A paragraph whose mark can be deleted: another paragraph comes next."""
    nxt = p.getnext()
    while nxt is not None and nxt.tag in (q("bookmarkStart"), q("bookmarkEnd")):
        nxt = nxt.getnext()
    return nxt is not None and nxt.tag == q("p")


def _outer(r):
    up = r.getparent()
    return up if up is not None and up.tag in (q("ins"), q("del")) else r


def _set_flag(rpr, tag: str) -> None:
    from docx.oxml import OxmlElement

    el = OxmlElement(f"w:{tag}")
    # Keep the schema's order: rStyle, rFonts, b, bCs, i, iCs, ...
    order = ["rStyle", "rFonts", "b", "bCs", "i", "iCs"]
    pos = 0
    for k, child in enumerate(rpr):
        name = child.tag.split("}")[-1]
        if name in order[: order.index(tag)] or name in ("ins", "del"):
            pos = k + 1
    rpr.insert(pos, el)


def _split_before(loc: Loc) -> None:
    """Split a run so a new run starts at this character."""
    from docx.oxml import OxmlElement

    r, child, off = loc.run, loc.child, loc.off
    r2 = OxmlElement("w:r")
    rpr = r.find(q("rPr"))
    if rpr is not None:
        r2.append(copy.deepcopy(rpr))
    if child.tag == q("t") and off > 0:
        text = child.text or ""
        child.text = text[:off]
        child.set(XML_SPACE, "preserve")
        t2 = OxmlElement("w:t")
        t2.text = text[off:]
        t2.set(XML_SPACE, "preserve")
        r2.append(t2)
        moving = list(child.itersiblings())
    else:
        moving = [child, *child.itersiblings()]
    for el in moving:
        r2.append(el)
    r.addnext(r2)


def _clean_copy(p) -> None:
    """A copied paragraph must not repeat ids that must be unique."""
    for tag in ("bookmarkStart", "bookmarkEnd", "commentRangeStart", "commentRangeEnd"):
        for el in list(p.iter(q(tag))):
            el.getparent().remove(el)
    for ref in list(p.iter(q("commentReference"))):
        run = ref.getparent()
        run.getparent().remove(run)
    for el in p.iter():
        for attr in list(el.attrib):
            if attr.startswith(f"{{{W14}}}"):
                del el.attrib[attr]
    ppr = p.find(q("pPr"))
    if ppr is not None:
        for el in ppr.findall(q("sectPr")):
            ppr.remove(el)


def write(t: DocxText, p: Plan, out: Path) -> Writer:
    """Apply a plan and save the result to `out`."""
    w = Writer(t)
    w.split_all({x for op in p.ops for x in (op.s, op.e)} | {x for n in p.notes for x in (n.s, n.e)})
    # Later edits first, so the positions of earlier ones still hold.
    for op in sorted(p.ops, key=lambda o: (o.s, o.e), reverse=True):
        dels = w.delete(op.s, op.e) if op.e > op.s else []
        if op.new:
            inline = "\n\n" not in op.new
            w.insert(op.s, op.new, after=dels[-1] if dels and inline else None)
    for n in p.notes:
        w.comment(n.s, n.e, f"red pen: {n.text}")
    out.parent.mkdir(parents=True, exist_ok=True)
    w.doc.save(str(out))
    return w


def output_path(path: Path) -> Path:
    """`name (red pen).docx` beside the original, never over another file."""
    out = path.with_name(f"{path.stem} (red pen).docx")
    n = 2
    while out.exists():
        out = path.with_name(f"{path.stem} (red pen {n}).docx")
        n += 1
    return out


# ---------------------------------------------------------------------- checking


def accepted_text(path: Path, accept: bool = True) -> str:
    """The document's paragraphs as plain text with every tracked change
    accepted (or rejected): for tests and for a quick look."""
    import docx

    d = docx.Document(str(path))
    out: list[str] = []
    pending = ""
    for el in d.element.body.iterchildren():
        if el.tag != q("p"):
            continue
        text = []
        for node in el.iter():
            if node.tag in (q("t"), q("delText")):
                inside = node
                kind = None
                while inside is not None and inside is not el:
                    if inside.tag in (q("ins"), q("del")):
                        kind = inside.tag
                        break
                    inside = inside.getparent()
                keep = (kind != q("del")) if accept else (kind != q("ins"))
                if keep:
                    text.append(node.text or "")
            elif node.tag == q("tab"):
                text.append(" ")
        ppr = el.find(q("pPr"))
        rpr = ppr.find(q("rPr")) if ppr is not None else None
        mark = None
        if rpr is not None:
            if rpr.find(q("del")) is not None:
                mark = "del"
            elif rpr.find(q("ins")) is not None:
                mark = "ins"
        joined = (mark == "del" and accept) or (mark == "ins" and not accept)
        pending += "".join(text)
        if joined:
            continue
        out.append(pending)
        pending = ""
    if pending:
        out.append(pending)
    return "\n".join(x for x in out if x.strip())
