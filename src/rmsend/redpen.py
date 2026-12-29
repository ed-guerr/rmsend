"""Red-pen editing: a Markdown file sent to the device to mark up with
proofreading marks, and the marks brought back as changes to accept or skip.

Sending lays the text out on wide pages (the device held sideways): numbered
lines with room between them, a ¶ number on every paragraph, a margin column
for notes, and a "new order" box on the first page. The PDF carries the source
text and where every word is on the page, so each word on the page is tied to
the characters of the file it came from.

Bringing the marks back (see marks.py-style geometry below) works out what each
pen stroke is from where it sits: a flat stroke through words is a
strike-through, a caret between words an insertion point, a loop round words a
circle, and so on. Only the handwritten words (replacements, insertions, margin
notes) go to the local model, each with the printed text around it.
"""

from __future__ import annotations

import datetime as dt
import difflib
import hashlib
import json
import re
import shutil
import tempfile
import unicodedata
from dataclasses import dataclass, field
from pathlib import Path

from . import devices, ink, rmdoc
from .render import _run, _typst_text, require

LAYOUT_VERSION = 1
SUBJECT = "rmsend-edit"
EMBED_NAME = "rmsend-edit.json"
FOLDER = "/Edits"
PREFIX = "Edit - "
MM_PER_PT = 25.4 / 72

# Page geometry in mm, for a page as wide as the device is tall.
LEFT = 11.0          # line numbers sit in the margin left of this
TOP = 7.0
BOTTOM = 11.0        # clear of the device's "page x of y" label
NOTES_W = 44.0       # margin column for notes
GAP = 3.0            # between the text and the margin column
FONT_PT = 10.5
ORDER_BOX_H = 15.0   # the "new order" box at the top of the margin column, page 1


# ---------------------------------------------------------------------- source


@dataclass
class Token:
    start: int          # characters of the source file
    end: int
    text: str           # as shown on the page
    block: int
    style: str = ""     # "", "b" (bold), "i" (italic), "c" (code)


@dataclass
class Block:
    kind: str           # heading, para, item, quote, code, table, image
    start: int
    end: int
    tokens: list[int] = field(default_factory=list)
    para: int = 0       # ¶ number on the page (0 for headings)
    level: int = 0      # heading level, or list nesting
    marker: str = ""    # list bullet or number as shown
    alt: str = ""       # image description


@dataclass
class Source:
    text: str
    blocks: list[Block]
    tokens: list[Token]
    title: str

    def block_of_para(self, n: int) -> Block | None:
        return next((b for b in self.blocks if b.para == n), None)


FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+")
ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?")
QUOTE = re.compile(r"^\s*>\s?")
CALLOUT = re.compile(r"\[!\w+\][+-]?\s*")
IMAGE_LINE = re.compile(r"^\s*!\[([^\]]*)\]\([^)]*\)\s*$|^\s*!\[\[([^\]]*)\]\]\s*$")
TABLE = re.compile(r"^\s*\|")
COMMENT = re.compile(r"^\s*<!--.*-->\s*$")


def _display(s: str, offset: int) -> list[tuple[str, int, str]]:
    """The characters of a line of Markdown as shown (markup removed), each
    with its position in the file and its style."""
    out: list[tuple[str, int, str]] = []
    bold = italic = False
    i = 0
    n = len(s)

    def style(code=False):
        return "c" if code else ("b" if bold else ("i" if italic else ""))

    while i < n:
        c = s[i]
        if s.startswith("<!--", i):
            j = s.find("-->", i)
            i = n if j < 0 else j + 3
            continue
        if s.startswith("![", i):
            m = re.match(r"!\[[^\]]*\]\([^)]*\)|!\[\[[^\]]*\]\]", s[i:])
            if m:
                i += m.end()
                continue
        if s.startswith("[[", i):
            j = s.find("]]", i)
            if j > 0:
                inner = s[i + 2:j]
                k = inner.rfind("|")
                base = i + 2 + (k + 1 if k >= 0 else 0)
                for d, ch in enumerate(inner[k + 1:] if k >= 0 else inner):
                    out.append((ch, offset + base + d, style()))
                i = j + 2
                continue
        if c == "[":
            m = re.match(r"\[([^\]]*)\]\([^)]*\)", s[i:])
            if m:
                for d, ch in enumerate(m[1]):
                    out.append((ch, offset + i + 1 + d, style()))
                i += m.end()
                continue
        if c == "`":
            j = s.find("`", i + 1)
            if j > 0:
                for d, ch in enumerate(s[i + 1:j]):
                    out.append((ch, offset + i + 1 + d, "c"))
                i = j + 1
                continue
        if s.startswith(("**", "__"), i):
            bold = not bold
            i += 2
            continue
        if s.startswith(("~~", "=="), i):
            i += 2
            continue
        if c == "*" or (c == "_" and (i == 0 or not s[i - 1].isalnum() or i + 1 >= n
                                      or not s[i + 1].isalnum())):
            italic = not italic
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append((s[i + 1], offset + i + 1, style()))
            i += 2
            continue
        out.append((c, offset + i, style()))
        i += 1
    return out


def _raw(s: str, offset: int) -> list[tuple[str, int, str]]:
    return [(c, offset + i, "c") for i, c in enumerate(s)]


def _tokens(chars: list[tuple[str, int, str]], block: int) -> list[Token]:
    toks: list[Token] = []
    cur: list[tuple[str, int, str]] = []
    for ch in [*chars, (" ", -1, "")]:
        if ch[0].isspace():
            if cur:
                toks.append(Token(cur[0][1], cur[-1][1] + 1, "".join(c for c, _, _ in cur),
                                  block, cur[0][2]))
                cur = []
        else:
            cur.append(ch)
    return toks


def front_matter_end(text: str) -> int:
    m = re.match(r"\A---\s*\n.*?\n---\s*(?:\n|\Z)", text, re.S)
    return m.end() if m else 0


def parse(text: str, name: str = "") -> Source:
    """The blocks and words of a Markdown file, each tied to its characters."""
    body = front_matter_end(text)
    title = ""
    m = re.match(r"\A---\s*\n(.*?)\n---", text, re.S)
    if m:
        t = re.search(r"^title:\s*(.+)$", m[1], re.M)
        title = t[1].strip().strip("\"'") if t else ""
    lines = []
    pos = body
    for raw in text[body:].splitlines(keepends=True):
        lines.append((pos, raw.rstrip("\n").rstrip("\r")))
        pos += len(raw)

    blocks: list[Block] = []
    tokens: list[Token] = []
    para = 0

    def add(kind: str, start: int, end: int, chars, **kw) -> None:
        nonlocal para
        b = Block(kind, start, end, **kw)
        if kind != "heading":
            para += 1
            b.para = para
        idx = len(blocks)
        for t in _tokens(chars, idx):
            b.tokens.append(len(tokens))
            tokens.append(t)
        blocks.append(b)

    i = 0
    while i < len(lines):
        off, line = lines[i]
        if not line.strip() or COMMENT.match(line):
            i += 1
            continue
        if FENCE.match(line):
            fence = FENCE.match(line)[1]
            j = i + 1
            chars = []
            while j < len(lines) and not lines[j][1].strip().startswith(fence):
                chars += _raw(lines[j][1], lines[j][0]) + [("\n", -1, "c")]
                j += 1
            end = lines[min(j, len(lines) - 1)][0] + len(lines[min(j, len(lines) - 1)][1])
            add("code", off, end, chars)
            i = j + 1
            continue
        if h := HEADING.match(line):
            if not title and len(h[1]) == 1 and not blocks:
                title = line[h.end():].strip()
            add("heading", off, off + len(line), _display(line[h.end():], off + h.end()),
                level=len(h[1]))
            i += 1
            continue
        if im := IMAGE_LINE.match(line):
            add("image", off, off + len(line), [], alt=(im[1] or im[2] or "").strip())
            i += 1
            continue
        if TABLE.match(line):
            j, chars = i, []
            while j < len(lines) and TABLE.match(lines[j][1]):
                chars += _raw(lines[j][1], lines[j][0]) + [("\n", -1, "c")]
                j += 1
            add("table", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
            i = j
            continue
        if QUOTE.match(line):
            j, chars = i, []
            while j < len(lines) and QUOTE.match(lines[j][1]):
                o, l = lines[j]
                q = QUOTE.match(l).end()
                rest = l[q:]
                c = CALLOUT.match(rest)
                if c:
                    q += c.end()
                chars += _display(l[q:], o + q) + [(" ", -1, "")]
                j += 1
            add("quote", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
            i = j
            continue
        if it := ITEM.match(line):
            depth = len(it[1].expandtabs(4)) // 2
            marker = it[2] if it[2][0].isdigit() else "•"
            if it[3]:
                marker = "☑" if it[3].strip()[1:2] in "xX" else "☐"
            chars = _display(line[it.end():], off + it.end())
            j = i + 1
            while (j < len(lines) and lines[j][1].strip() and not ITEM.match(lines[j][1])
                   and not HEADING.match(lines[j][1]) and not FENCE.match(lines[j][1])
                   and not QUOTE.match(lines[j][1]) and lines[j][1][:1] in " \t"):
                o, l = lines[j]
                lead = len(l) - len(l.lstrip())
                chars += [(" ", -1, "")] + _display(l[lead:], o + lead)
                j += 1
            add("item", off, lines[j - 1][0] + len(lines[j - 1][1]), chars,
                level=depth, marker=marker)
            i = j
            continue
        j, chars = i, []
        while (j < len(lines) and lines[j][1].strip() and not HEADING.match(lines[j][1])
               and not FENCE.match(lines[j][1]) and not ITEM.match(lines[j][1])
               and not QUOTE.match(lines[j][1]) and not TABLE.match(lines[j][1])
               and not COMMENT.match(lines[j][1])):
            o, l = lines[j]
            lead = len(l) - len(l.lstrip())
            chars += _display(l[lead:], o + lead) + [(" ", -1, "")]
            j += 1
        add("para", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
        i = j
    return Source(text, blocks, tokens, title or name)


# ---------------------------------------------------------------------- layout


def page_size(device: devices.Device) -> tuple[float, float]:
    """A wide page: the device's long side across."""
    return device.height_mm, device.width_mm


def columns(device: devices.Device) -> dict:
    w, h = page_size(device)
    notes_x0 = w - NOTES_W - 2.0
    return {"text": [LEFT, notes_x0 - GAP], "notes": [notes_x0, w - 2.0],
            "order": [notes_x0, TOP, w - 2.0, TOP + ORDER_BOX_H]}


def _word_markup(t: Token) -> str:
    s = _typst_text(t.text)
    if t.style == "b":
        return f"#strong[{s}]"
    if t.style == "i":
        return f"#emph[{s}]"
    if t.style == "c":
        return f"#raw({json.dumps(t.text)})"
    return s


def typst_body(src: Source, changed: set[int] | None = None) -> str:
    """The text as Typst markup, one paragraph per block."""
    parts = []
    for b in src.blocks:
        words = " ".join(_word_markup(src.tokens[i]) for i in b.tokens)
        pn = f"#pn({b.para}) " if b.para else ""
        if changed and any(i in changed for i in b.tokens):
            pn = "#was() " + pn
        if b.kind == "heading":
            size = {1: 1.35, 2: 1.2}.get(b.level, 1.08)
            parts.append(f"#block(above: 1.3em, below: 1.7em, text({size}em, weight: \"bold\")[{words}])")
        elif b.kind == "item":
            marker = _typst_text(b.marker)
            parts.append(f"#pad(left: {b.level * 1.2}em)[{pn}#box(width: 1.1em)[{marker}]{words}]")
        elif b.kind == "quote":
            parts.append(f"#quoteblock[{pn}{words}]")
        elif b.kind in ("code", "table"):
            # Keep the block's own line breaks: split tokens where the source has a newline.
            rows, row, last = [], [], None
            for i in b.tokens:
                t = src.tokens[i]
                if last is not None and "\n" in src.text[last:t.start]:
                    rows.append(row)
                    row = []
                row.append(t)
                last = t.end
            rows.append(row)
            body = " #linebreak()\n".join(
                " ".join(_typst_text(t.text) for t in r) for r in rows if r)
            parts.append(f"#codeblock[{pn}{body}]")
        elif b.kind == "image":
            parts.append(f"{pn}#text(fill: luma(90), style: \"italic\")[\\[image: {_typst_text(b.alt or 'picture')}\\]]")
        else:
            parts.append(f"{pn}{words}")
    return "\n\n".join(parts)


TEMPLATE = """\
#let W = {w}mm
#let H = {h}mm
#set document(title: {title_json})
#set page(width: W, height: H,
  margin: (left: {left}mm, right: W - {text_x1}mm, top: {top}mm, bottom: {bottom}mm),
  background: place(top + left, dx: {notes_x0}mm - 1.5mm, dy: {top}mm - 2mm,
    line(length: H - {top}mm - {bottom}mm + 2mm, angle: 90deg, stroke: 0.4pt + luma(150))))
#set text(font: ("Charter", "Libertinus Serif"), size: {font}pt, hyphenate: false, lang: "en")
#set par(leading: 1.15em, spacing: 2.1em, justify: false)
#show raw: set text(font: ("Menlo", "DejaVu Sans Mono"), size: 0.85em)
#set par.line(numbering: n => text(6pt, fill: luma(110), str(n)))
#let pn(n) = text(6.5pt, fill: luma(110))[¶#n]
#let was() = text(6.5pt, fill: rgb("#b3202a"))[◆]
#let quoteblock(body) = block(inset: (left: 6pt), stroke: (left: 1.2pt + luma(100)), body)
#let codeblock(body) = block(inset: (left: 4pt), stroke: (left: 1.2pt + luma(160)),
  text(font: ("Menlo", "DejaVu Sans Mono"), size: 0.85em, body))

#place(top + left, dx: {notes_x0}mm - {left}mm, dy: 0mm, float: false,
  block(width: {notes_w}mm, height: {order_h}mm, stroke: 0.5pt + luma(120), radius: 1.5mm, inset: 1.5mm,
    text(6pt, fill: luma(90))[New ¶ order (e.g. 2 1 3)]))
#block(below: 1.2em)[
  #set par.line(numbering: none)
  {heading}#text(6.5pt, fill: luma(90))[{subtitle}] #h(4mm) #link(<key>)[#text(8pt, fill: rgb("#c4161c"), weight: "bold")[#underline[How to mark → key]]]
]

{body}

{key}
"""

KEY_TITLE = "Key to the red-pen marks"

# The last page of every edit document: each mark drawn, and what it does.
KEY = """#set page(margin: (left: 7mm, right: 6mm, top: 6mm, bottom: 11mm), background: none)
#set par.line(numbering: none)
#set par(leading: 0.55em, spacing: 0.75em)
#set text(7.4pt)
#let R = rgb("#c4161c")
#let red(body) = text(fill: R, body)
#let above(word, body) = box(baseline: 0pt, stack(dir: ttb, spacing: 1.5pt,
  align(center, text(6pt, fill: R, style: "italic", word)), body))
#let wavy(body) = box(stack(dir: ttb, spacing: 0.5pt, body,
  text(5pt, fill: R, tracking: -0.5pt)[∿∿∿∿∿∿∿∿∿∿∿]))
#let note(body) = text(6.5pt, fill: R, style: "italic", body)
#let row(mark, means) = (mark, means)
#let cell(body) = block(inset: (y: 2.2pt), body)

#heading(outlined: false, numbering: none, text(1.15em)[Key to the red-pen marks]) <key>
#place(top + right, dy: 1mm, link((page: 1, x: 0pt, y: 0pt))[#text(7.5pt, fill: R, weight: "bold")[#underline[← back to the start]]])
#text(6.5pt, fill: luma(80))[Hold the device sideways. Mark the words on the left; write notes in the
column right of the grey line. Any pen. Marks on this page are not read.]

#v(1pt)
#grid(columns: (1fr, 1fr), column-gutter: 6mm,
  table(columns: (31mm, 1fr), stroke: none, inset: (x: 0pt, y: 1.9pt),
    table.header([*Draw*], [*It becomes*]),
    [#strike(stroke: 0.9pt + R)[these words]], [delete],
    [#above("new")[#strike(stroke: 0.9pt + R)[old]] words], [replace (or write it in the margin)],
    [a #above("cold")[#text(11pt, fill: R, weight: "bold")[‸]] day], [insert (a caret in one stroke)],
    [#box(stroke: 0.8pt + R, radius: 4pt, inset: (x: 2pt, y: 1pt))[some words] #note[note]], [a note on those words],
    [#underline(stroke: 0.8pt + R, offset: 1.8pt)[some words] #note[note]], [a note on those words],
    [#wavy[some words]], [rephrase, no note needed],
    [#red[*\\[*]a passage#red[*\\]*] #note[note]], [a note on the passage],
    [#box(stroke: (left: 1.2pt + R), inset: (left: 3pt))[a whole ¶] #note[note]], [a note on the paragraph],
    [#note[order 3 1 2] #text(6pt)[in any margin]], [those ¶ in that order],
  ),
  [
    #table(columns: (31mm, 1fr), stroke: none, inset: (x: 0pt, y: 1.9pt),
      table.header([*Write in the margin*], [*It does*]),
      [#note[cut]], [delete the marked passage],
      [#note[stet]], [undo the strike beside it],
      [#note[→ after 3] · #note[move to start]], [move it there],
      [#note[rephrase] · #note[tighten]], [up to 3 new wordings],
      [#note[simpler] · #note[expand] · #note[awk]], [likewise],
      [#note[example?] · #note[tone: formal]], [likewise],
      [#note[anything else]], [a comment],
    )
    #v(2pt)
    #text(6.4pt)[
      *Also.* A margin note with no mark comments on its line. Writing between lines with no
      caret or strike is flagged to ask about. A mark carried on to the next line is one mark.
      Brackets: about as tall as the line. The order box on page 1 takes an order too. Not read yet: arrows, swaps, case and new-¶ marks;
      write those in the margin.
    ]
  ],
)
"""


@dataclass
class Built:
    path: Path
    meta: dict


def _norm(s: str) -> str:
    s = unicodedata.normalize("NFKC", s)
    s = s.translate(str.maketrans({"“": '"', "”": '"', "‘": "'", "’": "'", "—": "-", "–": "-",
                                   "…": "..."}))
    return s


def _key_page(pdf) -> int | None:
    """The page the key starts on: the last page with its title, counting back."""
    for pno in range(pdf.page_count - 1, -1, -1):
        if KEY_TITLE in pdf[pno].get_text():
            return pno
    return None


def _locate(pdf, src: Source, cols: dict, key_page: int | None = None) -> tuple[list, list, dict]:
    """Where every word of the source landed: (words, lines, paragraph labels).
    Pages from the key on are not the text."""
    text_x0, text_x1 = cols["text"]
    found = []      # (page, x0, y0, x1, y1, text)
    gutter = []     # (page, y_mid, number)
    labels = {}     # para -> (page, x0, y0, x1, y1)
    for pno, page in enumerate(pdf):
        if key_page is not None and pno >= key_page:
            break
        for w in page.get_text("words"):
            x0, y0, x1, y1 = (v * MM_PER_PT for v in w[:4])
            word = w[4]
            if x1 <= text_x0 - 0.3:
                if word.isdigit():
                    gutter.append((pno, (y0 + y1) / 2, int(word)))
                continue
            if x0 >= cols["notes"][0] - 1:
                continue
            if m := re.fullmatch(r"¶(\d+)", word):
                labels[int(m[1])] = (pno, x0, y0, x1, y1)
                continue
            found.append((pno, x0, y0, x1, y1, word))
    want = [_norm(t.text) for t in src.tokens]
    got = [_norm(f[5]) for f in found]
    words = [None] * len(src.tokens)
    sm = difflib.SequenceMatcher(None, want, got, autojunk=False)
    for a, b, size in sm.get_matching_blocks():
        for k in range(size):
            words[a + k] = found[b + k]
    # Lines: words of one page sharing a baseline.
    lines: list[dict] = []
    for ti, w in enumerate(words):
        if w is None:
            continue
        pno, x0, y0, x1, y1, _ = w
        line = next((l for l in reversed(lines[-3:]) if l["page"] == pno
                     and abs(l["y1"] - y1) < 1.2), None)
        if line is None:
            line = {"page": pno, "y0": y0, "y1": y1, "x0": x0, "x1": x1, "tokens": [], "n": 0}
            lines.append(line)
        line["tokens"].append(ti)
        line["y0"], line["y1"] = min(line["y0"], y0), max(line["y1"], y1)
        line["x0"], line["x1"] = min(line["x0"], x0), max(line["x1"], x1)
    for k, line in enumerate(lines):
        mid = (line["y0"] + line["y1"]) / 2
        num = [n for p, y, n in gutter if p == line["page"] and abs(y - mid) < 2.5]
        line["n"] = num[0] if num else k + 1
        line["tokens"].sort(key=lambda t: words[t][1])
    out_words = [None if w is None else [w[0], round(w[1], 2), round(w[2], 2), round(w[3], 2),
                                         round(w[4], 2)] for w in words]
    for line in lines:
        for key in ("y0", "y1", "x0", "x1"):
            line[key] = round(line[key], 2)
    return out_words, lines, labels


def build(text: str, name: str, out_dir: Path, *, device: devices.Device = devices.DEVICES["move"],
          ink_mode: str = "vivid", round_: int = 1, changed: set[int] | None = None,
          practice: list | None = None) -> Built:
    """The edit PDF for a Markdown text, with everything apply needs embedded."""
    import pymupdf

    typst = require("typst")
    src = parse(text, name)
    if not src.tokens:
        raise ValueError("nothing to edit: the file has no text")
    w, h = page_size(device)
    cols = columns(device)
    title = src.title or name
    subtitle = f"Red pen · round {round_} · {dt.date.today().isoformat()}"
    typ = TEMPLATE.format(
        w=w, h=h, left=LEFT, top=TOP, bottom=BOTTOM, text_x1=cols["text"][1],
        notes_x0=cols["notes"][0], notes_w=NOTES_W, order_h=ORDER_BOX_H, font=FONT_PT,
        title_json=json.dumps(title), subtitle=_typst_text(subtitle),
        # A file that starts with its own "# Title" shows that, not the title twice.
        heading="" if src.blocks[0].kind == "heading" and src.blocks[0].level == 1
        else f"#text(1.3em, weight: \"bold\")[{_typst_text(title)}]\n  #linebreak()\n  ",
        body=typst_body(src, changed), key=KEY)
    out_dir.mkdir(parents=True, exist_ok=True)
    doc_name = PREFIX + title + (f" ({round_})" if round_ > 1 else "")
    doc_name = re.sub(r'[\\/:*?"<>|]', "-", doc_name)
    out = out_dir / f"{doc_name}.pdf"
    with tempfile.TemporaryDirectory(prefix="rmsend-edit-") as t:
        tmp = Path(t)
        (tmp / "edit.typ").write_text(typ, encoding="utf-8")
        _run([typst, "compile", str(tmp / "edit.typ"), str(tmp / "out.pdf")], "typst")
        with pymupdf.open(tmp / "out.pdf") as pdf:
            key_page = _key_page(pdf)
            words, lines, labels = _locate(pdf, src, cols, key_page)
            pages = pdf.page_count
        made = tmp / "out.pdf"
        if ink_mode != "normal":
            ink.enhance(made, tmp / "ink.pdf", ink_mode)
            made = tmp / "ink.pdf"
        meta = {"version": LAYOUT_VERSION, "name": name, "title": title, "round": round_,
                "sha": sha(text), "source": text, "device": device.name,
                "page": {"width": w, "height": h}, "columns": cols, "pages": pages,
                "words": words, "lines": lines, "labels": labels, "key_page": key_page,
                "practice": practice or []}
        with pymupdf.open(made) as pdf:
            pdf.set_metadata({**(pdf.metadata or {}), "subject": SUBJECT, "title": doc_name})
            pdf.embfile_add(EMBED_NAME, json.dumps(meta).encode("utf-8"), filename=EMBED_NAME)
            pdf.save(tmp / "final.pdf", garbage=3, deflate=True)
        shutil.move(tmp / "final.pdf", out)
    missing = sum(1 for x in words if x is None)
    if missing:
        meta["missing"] = missing
    return Built(out, meta)


def sha(text: str) -> str:
    return hashlib.sha256(text.encode("utf-8")).hexdigest()


def read_layout(pdf) -> dict | None:
    """The embedded layout of an edit document (a pymupdf Document), or None."""
    if (pdf.metadata or {}).get("subject") != SUBJECT:
        return None
    try:
        return json.loads(pdf.embfile_get(EMBED_NAME))
    except (ValueError, RuntimeError, KeyError):
        return None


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
    cx = meta["page"]["width"] / MM_PER_PT / 2
    out = []
    for line in page.pen_lines:
        pts = [((p.x / rmdoc.SCALE + cx) * MM_PER_PT, p.y / rmdoc.SCALE * MM_PER_PT)
               for p in line.points]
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


# ---------------------------------------------------------------------- reading

PROMPT_VERSION = "1"


def _context(lay: Layout, toks: list[int], around: int = 8) -> str:
    """The printed words of a passage with a few words either side."""
    if not toks:
        return ""
    lo, hi = max(0, min(toks) - around), min(len(lay.src.tokens), max(toks) + around + 1)
    return " ".join(lay.src.tokens[t].text for t in range(lo, hi))


def _words(lay: Layout, toks: list[int]) -> str:
    return " ".join(lay.src.tokens[t].text for t in sorted(toks))


def prompt_replace(old: str, context: str) -> str:
    return ("This is a handwritten correction an author wrote over their own printed draft. "
            f"It replaces the struck-out words \"{old}\" in: \"{context}\". "
            "Transcribe the handwritten words exactly as written. Output only them. "
            "If nothing is legible, output NONE.")


def prompt_insert(before: str, after: str) -> str:
    return ("This is handwriting an author added to their own printed draft, to insert at a "
            f"caret: \"{before} ‸ {after}\". Transcribe the handwritten words exactly as "
            "written. Output only them. If nothing is legible, output NONE.")


def prompt_note(passage: str) -> str:
    return ("This is a handwritten note in the margin of a draft, beside the passage "
            f"\"{passage}\". It may be a proofreading instruction (for example: rephrase, "
            "tighten, simpler, expand, awk, stet, cut, move after ¶3, example?, tone: formal, "
            "or a new paragraph order such as order 3 1 2) "
            "or a short comment. A single word is most likely one of those instructions. "
            "Transcribe it exactly as written, on one line. Output only the text. If nothing is legible, output NONE.")


def prompt_loose(context: str) -> str:
    return ("This is handwriting between the printed lines of a draft, near the words "
            f"\"{context}\". Transcribe it exactly as written, on one line. Output only the "
            "text. If nothing is legible, output NONE.")


PROMPT_ORDER = ("These are handwritten paragraph numbers giving a new order, such as \"2 1 3\" "
                "or \"11 10 12\"; numbers can have two digits. "
                "Output only the numbers, separated by spaces. If nothing is legible, output NONE.")
PROMPT_PAGE = ("This is handwriting on a blank page an author added to their draft. Transcribe "
               "it exactly as written. Output only the transcription. If nothing is legible, "
               "output NONE.")


def read_note(n: Note, prompt: str, read) -> str | None:
    """The text of some handwriting, via read(img, prompt, key); None if unread."""
    from .formnotes import ink_image, ink_key

    lines = [s.line for s in n.strokes]
    key = f"redpen:{PROMPT_VERSION}:{hashlib.sha1(prompt.encode()).hexdigest()[:8]}:{ink_key(lines)}"
    text = read(ink_image(lines), prompt, key)
    if text is None:
        return None
    text = " ".join(text.split())
    return "" if text.upper() in ("NONE", "NONE.") else text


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


# ---------------------------------------------------------------------- rewording

ASKS = {
    "rephrase": "Rephrase it: the same meaning in different words.",
    "tighten": "Tighten it: say the same thing in fewer words.",
    "simpler": "Make it simpler: plainer words and shorter sentences.",
    "expand": "Expand it by a sentence or two, using only ideas already in the note.",
    "awk": "It reads awkwardly: make it read smoothly, keeping the meaning.",
    "example": ("It needs an example. Rewrite it with a placeholder like [example: what kind "
                "of example would help] where the example should go. Never invent the "
                "example yourself."),
}


def rewrite_prompt(doc: str, passage: str, ask: str, n: int = 3) -> str:
    if ask.startswith("tone:"):
        task = f"Rewrite it in a {ask[5:]} tone, keeping the meaning."
    else:
        task = ASKS.get(ask, f"The author's instruction: {ask}")
    count = 1 if ask == "example" else n
    return ("You are helping an author revise their own writing. The whole note, for "
            f"context:\n<<<\n{doc.strip()}\n>>>\n\nThe author marked this passage:\n"
            f"\"{passage}\"\n\n{task}\n\nKeep the author's voice and the Markdown formatting. "
            "Don't add facts that aren't in the note. Write only the new text for the passage, "
            f"not the rest of the note. Give {count} option{'s' if count > 1 else ''}, each on "
            "one line starting with its number (1., 2., 3.).")


def parse_options(reply: str) -> list[str]:
    opts = [m[1].strip().strip('"') for m in re.finditer(r"^\s*\d[.)]\s*(.+)$", reply, re.M)]
    return [o for o in opts if o] or ([reply.strip()] if reply.strip() else [])


# ---------------------------------------------------------------------- practice


def practice() -> tuple[str, list[dict]]:
    """A page to calibrate on: each paragraph says which mark to make, so the
    right answer is known and rmsend can score itself without anyone looking
    at the page."""
    items = [
        ("Strike out the word quickly.", "The fox ran home quickly.",
         {"kind": "delete", "target": "quickly."}),
        ("Strike out cat and write dog above it.", "The cat sat on the mat.",
         {"kind": "replace", "target": "cat", "text": "dog"}),
        ("Strike out big and write large in the margin, level with it.", "We saw a big house.",
         {"kind": "replace", "target": "big", "text": "large"}),
        ("Draw a caret before cold and write very above it.", "It was a cold day.",
         {"kind": "insert", "target": "a ‸ cold", "text": "very"}),
        ("Circle the words sentence is clumsy and write rephrase in the margin.",
         "This sentence is clumsy and long.",
         {"kind": "rewrite", "target": "sentence is clumsy", "text": "rephrase"}),
        ("Draw a wavy line under results were good.", "The results were good overall.",
         {"kind": "rewrite", "target": "results were good", "text": "rephrase"}),
        ("Draw a line down the left of the paragraph below and write example? in the margin.",
         "Paper helps me think. It slows me down.",
         {"kind": "rewrite", "target": "Paper helps me think. It slows me down.", "text": "example"}),
        ("Put square brackets round It is quiet. and write cut in the margin.",
         "Paper is calm. It is quiet. That is good.",
         {"kind": "delete", "target": "It is quiet."}),
        ("Underline the word lovely and write too much? in the margin.", "A lovely, lovely day.",
         {"kind": "comment", "target": "lovely,", "text": "too much?"}),
    ]
    lines = ["# Red pen practice", ""]
    expected = []
    para = 0
    for how, text, want in items:
        lines += [f"### {how}", "", text, ""]
        para += 1
        expected.append({**want, "para": para})
    lines += ["### Write the numbers of the two paragraphs below in the New ¶ order box on "
              "page 1, the other way round.", ""]
    a, b = para + 1, para + 2
    lines += [f"First of the pair (¶{a}).", "", f"Second of the pair (¶{b}).", ""]
    expected.append({"kind": "order", "target": f"¶ {b} {a}", "text": f"{b} {a}"})
    return "\n".join(lines), expected


def _plain(s: str) -> str:
    return " ".join(re.sub(r"[^\w‸ ]", " ", s.lower()).split())


def score(expected: list[dict], changes: list[Change]) -> list[tuple[dict, Change | None, str]]:
    """Each expected mark with the change found for it and a verdict."""
    out = []
    left = list(changes)
    for want in expected:
        match = next((c for c in left if _plain(c.target) == _plain(want["target"])), None)
        if match is None:
            match = next((c for c in left if (_plain(want["target"]) in _plain(c.target)
                          or (_plain(c.target) and _plain(c.target) in _plain(want["target"])))
                          and difflib.SequenceMatcher(None, _plain(c.target),
                                                      _plain(want["target"])).ratio() >= 0.75), None)
        if match is None:
            out.append((want, None, "not found"))
            continue
        left.remove(match)
        got = match.instruction if match.kind == "rewrite" else (
            " ".join(map(str, match.order)) if match.kind == "order" else match.text)
        if match.kind != want["kind"]:
            verdict = f"found, but read as {match.kind}"
        elif want.get("text") and _plain(got) != _plain(want["text"]):
            verdict = f"found, text read as \"{got}\""
        else:
            verdict = "ok"
        out.append((want, match, verdict))
    return out


# ---------------------------------------------------------------------- review


def preview(text: str, edits: list[tuple[int, int, str]], width: int = 50) -> tuple[str, str]:
    """The text round a change, before and after."""
    s = min(e[0] for e in edits)
    e = max(e[1] for e in edits)
    lo = text.rfind("\n", 0, max(0, s - width))
    lo = max(lo + 1, s - width)
    hi = text.find("\n", e + width)
    hi = min(hi if hi >= 0 else len(text), e + width)
    before = text[lo:hi]
    shifted = [(a - lo, b - lo, n) for a, b, n in edits if lo <= a and b <= hi]
    after = apply(before, shifted) if len(shifted) == len(edits) else "(change spans too far to show)"
    pre = "…" if lo > 0 else ""
    post = "…" if hi < len(text) else ""
    return (pre + " ".join(before.split()) + post, pre + " ".join(after.split()) + post)


def review(changes: list[Change], text: str, *, ask=input, say=print, rewrite=None,
           show=None) -> list[list[tuple[int, int, str]]]:
    """Step through the changes; returns the accepted ones as replacements.
    rewrite(change) gives model options for a passage; show(change) opens the
    handwriting for the writer to look at."""
    accepted: list[list[tuple[int, int, str]]] = []
    done: list[tuple[int, int, str]] = []

    def take(edits) -> None:
        if overlaps(done, edits):
            say("  ! overlaps a change already accepted: skipped")
            return
        accepted.append(edits)
        done.extend(edits)
        say("  ✓")

    total = len(changes)
    for i, c in enumerate(changes, 1):
        where = f"line {c.line}" if c.line else (c.target or "")
        say(f"\n[{i}/{total}] {where}  {c.describe()}")
        if c.kind in ("delete", "replace", "insert", "move", "order"):
            edits = primitives(c, text)
            old, new = preview(text, edits)
            say(f"    {old}\n  → {new}")
            choice = _ask(ask, "(a)ccept (s)kip (e)dit (q)uit > ", "asedq")
            if choice == "q":
                break
            if choice == "a":
                take(edits)
            elif choice == "e" and c.kind != "order":
                new_text = ask("  new text: ")
                if c.kind == "insert":
                    edits = [(c.start, c.start, (" " + new_text) if c.text.startswith(" ")
                              else new_text + " ")]
                elif c.kind == "move":
                    edits = primitives(c, text)
                else:
                    old = text[c.start:c.end]
                    lead = old[: len(old) - len(old.lstrip())]
                    trail = old[len(old.rstrip()):]
                    edits = [(c.start, c.end, lead + new_text + trail)]
                take(edits)
            continue
        if c.kind == "rewrite":
            say(f"    \"{_short(c.target, 70)}\"")
            options = c.options or (rewrite(c) if rewrite else [])
            c.options = options
            for k, o in enumerate(options, 1):
                say(f"  {k}  {o}")
            if not options:
                say("  (no model to suggest wordings: keep it as a comment or write your own)")
            keys = "".join(str(k) for k in range(1, len(options) + 1)) + "ekcsq"
            choice = _ask(ask, f"  {'(1-' + str(len(options)) + ') pick ' if options else ''}"
                          "(e)dit (k)eep original (c)omment (s)kip (q)uit > ", keys)
            if choice == "q":
                break
            if choice.isdigit():
                take(primitives(c, text, options[int(choice) - 1]))
            elif choice == "e":
                take(primitives(c, text, ask("  new text: ")))
            elif choice == "c":
                take(primitives(Change("comment", c.start, c.end, f"{c.instruction}",
                                       block_end=c.block_end), text))
            continue
        # comment / unclear
        note = c.text or ("(handwriting not read)" if c.unread else "(nothing legible)")
        say(f"    \"{_short(c.target, 70)}\"\n    note: {note}")
        keys = "ktsq" + ("r" if rewrite and c.kind == "comment" else "") + ("v" if show and c.note else "")
        prompt = "  (k)eep as comment (t)urn into an edit"
        if "r" in keys:
            prompt += " (r)ewrite with this instruction"
        if "v" in keys:
            prompt += " (v)iew the handwriting"
        prompt += " (s)kip (q)uit > "
        while True:
            choice = _ask(ask, prompt, keys)
            if choice == "v":
                show(c)
                continue
            break
        if choice == "q":
            break
        if choice == "k" and c.text:
            take(primitives(Change("comment", c.start, c.end, c.text, block_end=c.block_end), text))
        elif choice == "k":
            say("  nothing to keep")
        elif choice == "t":
            new_text = ask("  replace the passage with: ")
            take([(c.start, c.end, new_text)])
        elif choice == "r":
            r = Change("rewrite", c.start, c.end, instruction=c.text, line=c.line, target=c.target,
                       block_end=c.block_end)
            options = rewrite(r)
            for k, o in enumerate(options, 1):
                say(f"  {k}  {o}")
            keys = "".join(str(k) for k in range(1, len(options) + 1)) + "es"
            pick = _ask(ask, "  pick a number, (e)dit or (s)kip > ", keys)
            if pick.isdigit():
                take(primitives(r, text, options[int(pick) - 1]))
            elif pick == "e":
                take(primitives(r, text, ask("  new text: ")))
    return accepted


def _ask(ask, prompt: str, keys: str) -> str:
    while True:
        answer = (ask(prompt) or "").strip().lower()[:1]
        if answer and answer in keys:
            return answer


# ---------------------------------------------------------------------- state


def state_path() -> Path:
    from .paper import state_dir
    return state_dir() / "edits.json"


def load_state() -> dict:
    try:
        return json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {"files": {}}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=1))


def backup(path: Path, text: str) -> Path:
    from .paper import state_dir
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = state_dir() / "redpen-backup" / f"{path.stem}-{stamp}{path.suffix}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def changed_tokens(text: str, ranges: list[list[int]]) -> set[int]:
    """Words of the text inside ranges changed last round (shown with a ◆)."""
    src = parse(text)
    return {i for i, t in enumerate(src.tokens) if any(t.start < b and a < t.end for a, b in ranges)}


def changed_ranges(old: str, new: str) -> list[list[int]]:
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append([j1, max(j2, j1 + 1)])
    return out
