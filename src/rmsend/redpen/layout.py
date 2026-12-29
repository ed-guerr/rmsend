"""The pages sent to the device: wide pages with line and paragraph numbers, a
margin column and the key, built with Typst; and the layout embedded in the PDF
(where every word landed) so marks can be read back.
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
from dataclasses import dataclass
from pathlib import Path

from .. import devices, ink, pagemap
from ..render import _run, _typst_text, require
from .source import Source, Token, parse

LAYOUT_VERSION = 1
KIND = "edit"
SUBJECT = pagemap.subject(KIND)
EMBED_NAME = pagemap.embed_name(KIND)
FOLDER = "/Edits"
PREFIX = "Edit - "
MM_PER_PT = pagemap.MM_PER_PT

# Page geometry in mm, for a page as wide as the device is tall.
LEFT = 11.0          # line numbers sit in the margin left of this
TOP = 7.0
BOTTOM = 11.0        # clear of the device's "page x of y" label
NOTES_W = 44.0       # margin column for notes
GAP = 3.0            # between the text and the margin column
FONT_PT = 10.5
ORDER_BOX_H = 15.0   # the "new order" box at the top of the margin column, page 1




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
          practice: list | None = None, doc_id: str = "") -> Built:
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
        meta = {"version": LAYOUT_VERSION, "id": doc_id, "name": name, "title": title, "round": round_,
                "sha": sha(text), "source": text, "device": device.name,
                "page": {"width": w, "height": h}, "columns": cols, "pages": pages,
                "words": words, "lines": lines, "labels": labels, "key_page": key_page,
                "practice": practice or []}
        with pymupdf.open(made) as pdf:
            pagemap.embed(pdf, KIND, meta, doc_name)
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
    return pagemap.read(pdf, KIND)
