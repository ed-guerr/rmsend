"""Filled-in forms back as notes (see forms.py for how forms are made).

A form's PDF carries its template and where every part of every page is. Pen
strokes are sorted into those parts by where they sit: a stroke on a box is a
tick, anything else belongs to the writing area it is in (handwriting leans
over lines, so near counts too). Each part is read on its own, and the note is
made from the template with every part in its place.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import re
from dataclasses import dataclass, field

from PIL import Image, ImageDraw

from . import rmdoc
from .forms import PREFIX

MM_PER_PT = 25.4 / 72
TICK_MAX_MM = 9.0      # a tick or cross is small; a bigger stroke over a box is writing

ZOOM = 1.6             # ink drawn larger than the page: the model reads it much better


def form_prompt(kind: str, section: str) -> str:
    """For a section's writing: the form and section help the model read it."""
    return (f"This is handwriting from the '{section}' section of a note about {_a(kind)}. "
            "Transcribe it exactly as written. Write only words that are actually written; "
            "never guess or add words. Join the lines of one paragraph into one line, with a "
            "blank line between paragraphs. Output only the transcription. If nothing is "
            "legible, output NONE.")


def field_prompt(kind: str, label: str) -> str:
    """For a title, field or to-do row: a few words."""
    return (f"This is the handwritten '{label}' of a note about {_a(kind)}: a few words. "
            "Transcribe it exactly as written, on one line. Output only the text. If nothing "
            "is legible, output NONE.")


def _a(kind: str) -> str:
    word = kind.lower()
    return ("an " if word[:1] in "aeiou" else "a ") + word


# -------------------------------------------------------------------- strokes


@dataclass
class Part:
    """One region of the form (see forms.layout), with the strokes in it."""
    index: int
    region: dict
    strokes: list = field(default_factory=list)   # writing
    ticks: int = 0                                # strokes on its box
    extra: list = field(default_factory=list)     # blank pages added after it: (page, strokes)

    @property
    def box(self) -> tuple[float, float, float, float]:
        x, y, w, h = self.region["box"]
        return x, y, x + w, y + h

    @property
    def only_box(self) -> bool:
        """Nothing to write, only a box to tick: an option, a check item, a star."""
        r = self.region
        return "value" in r or ("item" in r and r["box"][2] < 5)

    @property
    def tick_box(self) -> tuple[float, float, float, float] | None:
        if self.only_box:
            return self.box
        if "check" in self.region:       # a to-do row's box
            x, y, w, h = self.region["check"]
            return x, y, x + w, y + h
        return None

    @property
    def short(self) -> bool:
        r = self.region
        return bool(r.get("title") or "link" in r or "row" in r or "field" in r)


def stroke_box(line, page_width_pt: float) -> tuple[float, float, float, float]:
    """A stroke's bounding box in mm on the PDF page."""
    cx = page_width_pt / 2
    xs = [(p.x / rmdoc.SCALE + cx) * MM_PER_PT for p in line.points]
    ys = [p.y / rmdoc.SCALE * MM_PER_PT for p in line.points]
    return min(xs), min(ys), max(xs), max(ys)


def _overlap(a, b) -> float:
    w = min(a[2], b[2]) - max(a[0], b[0])
    h = min(a[3], b[3]) - max(a[1], b[1])
    return w * h if w > 0 and h > 0 else 0.0


def _distance(box, x: float, y: float) -> float:
    dx = max(box[0] - x, 0, x - box[2])
    dy = max(box[1] - y, 0, y - box[3])
    return (dx * dx + dy * dy) ** 0.5


def sort_strokes(meta: dict, doc: rmdoc.RmDoc) -> list[Part]:
    """Every region of the form, with the pen strokes that belong to it."""
    parts = [Part(i, r) for i, r in enumerate(meta["regions"])]
    width_pt = meta["page"]["width"] / MM_PER_PT
    last_area: Part | None = None
    for page in doc.pages:
        strokes = page.pen_lines
        if page.pdf_page is None:
            # A blank page added on the device: more of the section before it.
            if last_area is not None:
                last_area.extra.append((page, strokes))
            continue
        here = [p for p in parts if p.region["page"] == page.pdf_page]
        areas = [p for p in here if not p.only_box]
        sections = [p for p in areas if "section" in p.region and "row" not in p.region]
        if sections:
            last_area = sections[-1]
        for line in strokes:
            b = stroke_box(line, width_pt)
            if max(b[2] - b[0], b[3] - b[1]) <= TICK_MAX_MM:
                hits = [(_overlap(b, _grow(p.tick_box, 1.5)), p) for p in here if p.tick_box]
                hits = [(o, p) for o, p in hits if o > 0]
                if hits:
                    max(hits, key=lambda t: t[0])[1].ticks += 1
                    continue
            cx, cy = (b[0] + b[2]) / 2, (b[1] + b[3]) / 2
            inside = [p for p in areas if _distance(p.box, cx, cy) == 0]
            if inside:
                target = min(inside, key=lambda p: (p.box[2] - p.box[0]) * (p.box[3] - p.box[1]))
            elif areas:
                target = min(areas, key=lambda p: _distance(p.box, cx, cy))
            else:
                continue
            target.strokes.append(line)
    return parts


def _grow(box, by: float):
    return box[0] - by, box[1] - by, box[2] + by, box[3] + by


def ink_image(lines, zoom: float = ZOOM) -> Image.Image:
    """Just the strokes, black on white, cropped to them."""
    xs = [p.x for l in lines for p in l.points]
    ys = [p.y for l in lines for p in l.points]
    pad = 30
    x0, y0 = min(xs) - pad, min(ys) - pad
    size = (int((max(xs) - x0 + pad) * zoom), int((max(ys) - y0 + pad) * zoom))
    img = Image.new("RGB", size, "white")
    rmdoc._draw(ImageDraw.Draw(img, "RGBA"), lines, -x0, -y0, zoom, (0, 0, 0))
    return img


def ink_key(lines) -> str:
    h = hashlib.sha1()
    for l in lines:
        for p in l.points:
            h.update(f"{p.x:.1f},{p.y:.1f};".encode())
        h.update(b"|")
    return h.hexdigest()[:16]


# ---------------------------------------------------------------------- notes


@dataclass
class Values:
    title: str = ""
    fields: dict = field(default_factory=dict)      # key -> text, option(s) or star count
    texts: dict = field(default_factory=dict)       # section -> text
    ticked: dict = field(default_factory=dict)      # section -> set of ticked items
    todos: dict = field(default_factory=dict)       # section -> [(done, text)]
    blocks: dict = field(default_factory=dict)      # section -> {item: text}
    links: dict = field(default_factory=dict)       # section -> {label: text}


def read_values(meta: dict, doc: rmdoc.RmDoc, read) -> Values:
    """Everything written on a form copy. `read(lines, short, label)` reads
    strokes (a few words if short); it is only called for parts with ink."""
    def text(lines, short: bool, label: str) -> str:
        if not lines:
            return ""
        got = (read(lines, short, label) or "").strip()
        if got.upper() == "NONE":
            return ""
        return " ".join(got.split()) if short else got

    v = Values()
    stars = {f["key"] for f in meta["fields"] if f["kind"] == "stars"}
    labels = {f["key"]: f["label"] for f in meta["fields"]}
    for p in sort_strokes(meta, doc):
        r = p.region
        if r.get("title"):
            v.title = text(p.strokes, True, "title")
        elif "field" in r and "value" in r:
            if p.ticks and r["field"] in stars:
                v.fields[r["field"]] = max(v.fields.get(r["field"]) or 0, r["value"])
            elif p.ticks:
                v.fields.setdefault(r["field"], []).append(r["value"])
        elif "field" in r:
            v.fields[r["field"]] = text(p.strokes, True, labels.get(r["field"], r["field"]))
        elif "row" in r:
            v.todos.setdefault(r["section"], []).append(
                (p.ticks > 0, text(p.strokes, True, f"{r['section']} item")))
        elif "link" in r:
            v.links.setdefault(r["section"], {})[r["link"]] = text(p.strokes, True, r["link"])
        elif "item" in r and p.only_box:
            if p.ticks:
                v.ticked.setdefault(r["section"], set()).add(r["item"])
        elif "item" in r:
            v.blocks.setdefault(r["section"], {})[r["item"]] = text(
                p.strokes, False, f"{r['section']}: {r['item']}")
        elif "section" in r:
            texts = [text(p.strokes, False, r["section"])] + [
                text(lines, False, r["section"]) for _, lines in p.extra]
            v.texts[r["section"]] = "\n\n".join(t for t in texts if t)
    return v


def plain_text(v: Values) -> str:
    """What was written, in reading order: to compare with what you meant."""
    out = [v.title] if v.title else []
    out += [str(x) for x in v.fields.values() if isinstance(x, str) and x]
    for sec, t in v.texts.items():
        out.append(t)
    for sec, rows in v.todos.items():
        out += [t for _, t in rows if t]
    for group in (v.blocks, v.links):
        for sec, items in group.items():
            out += [t for t in items.values() if t]
    return "\n\n".join(o for o in out if o.strip())


MOMENT = [("YYYY", "%Y"), ("YY", "%y"), ("MMMM", "%B"), ("MMM", "%b"), ("MM", "%m"),
          ("DD", "%d"), ("dddd", "%A"), ("ddd", "%a"), ("HH", "%H"), ("mm", "%M"), ("ss", "%S")]


def moment(fmt: str, when: dt.datetime) -> str:
    """Obsidian's {{date:YYYY-MM-DD}} formats."""
    out, i = "", 0
    while i < len(fmt):
        for token, code in MOMENT:
            if fmt.startswith(token, i):
                out += when.strftime(code)
                i += len(token)
                break
        else:
            out += fmt[i]
            i += 1
    return out


def fill_placeholders(text: str, title: str, when: dt.datetime) -> str:
    def date(m):
        return moment(m[1] or "YYYY-MM-DD", when)

    def time(m):
        return moment(m[1] or "HH:mm", when)
    text = re.sub(r"\{\{\s*title\s*\}\}", lambda _: title, text)
    text = re.sub(r"\{\{\s*date(?::([^}]*))?\s*\}\}", date, text)
    return re.sub(r"\{\{\s*time(?::([^}]*))?\s*\}\}", time, text)


def _yaml(value) -> str:
    import json
    return str(value) if isinstance(value, int) else json.dumps(value, ensure_ascii=False)


def _front(text: str, values: Values, extra: dict) -> str:
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if not m:
        head = "\n".join(f"{k}: {_yaml(v)}" for k, v in extra.items())
        return f"---\n{head}\n---\n\n{text.lstrip()}"
    lines = []
    for line in m[1].splitlines():
        fm = re.match(r"^([A-Za-z][\w -]*?):(\s*)(.*)$", line)
        if fm and fm[1].strip() in values.fields and values.fields[fm[1].strip()] not in ("", None, []):
            value = values.fields[fm[1].strip()]
            comment = ""
            if " #" in fm[3]:
                comment = " #" + fm[3].split(" #", 1)[1]
            if isinstance(value, list):
                value = ", ".join(value)
            line = f"{fm[1]}: {_yaml(value)}{comment}"
        lines.append(line)
    keys = {l.split(":", 1)[0].strip() for l in lines if ":" in l}
    lines += [f"{k}: {_yaml(v)}" for k, v in extra.items() if k not in keys]
    return "---\n" + "\n".join(lines) + "\n---\n" + text[m.end():]


def _paragraphs(text: str) -> list[str]:
    return [" ".join(p.split()) for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]


def _section_body(name: str, body: list[str], kind: str, v: Values) -> list[str]:
    """A template section's lines with what was written put in."""
    text = v.texts.get(name, "").strip()
    out: list[str] = []
    placed = False
    for line in body:
        s = line.strip()
        if kind == "checks" and (m := re.match(r"^([-*]\s+)\[[ xX]?\]\s*(.+)$", s)):
            mark = "x" if m[2].strip() in v.ticked.get(name, set()) else " "
            out.append(f"{m[1]}[{mark}] {m[2].strip()}")
            continue
        if kind == "todo" and re.fullmatch(r"[-*]\s+\[[ xX]?\]\s*", s):
            rows = [(d, t) for d, t in v.todos.get(name, []) if t or d]
            if rows:
                out += [f"- [{'x' if d else ' '}] {t}".rstrip() for d, t in rows]
                continue
        if kind == "blocks":
            if (m := re.match(r"^(\d+)[.)]\s*(.*)$", s)) and not m[2].strip():
                written = v.blocks.get(name, {}).get(f"{m[1]}.", "")
                out.append(f"{m[1]}. {' '.join(_paragraphs(written))}".rstrip())
                continue
            if (m := re.match(r"^([-*])\s+(.+)$", s)) and not m[2].startswith("[["):
                written = " ".join(_paragraphs(v.blocks.get(name, {}).get(m[2].strip(), "")))
                out.append(f"- {m[2].strip()}: {written}" if written else line)
                continue
            if (m := re.match(r"^###+\s+(.+)$", s)):
                out.append(line)
                written = v.blocks.get(name, {}).get(m[1].strip(), "")
                out += [*_paragraphs(written)] if written else []
                continue
        if (m := re.fullmatch(r"[-*]\s+\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]", s)):
            from .forms import _label
            written = " ".join(v.links.get(name, {}).get(_label(m[1].strip()), "").split())
            out.append(f"- [[{written}]]" if written else line)
            continue
        if text and not placed:
            if re.fullmatch(r">\s*\[!quote\][+-]?.*", s, re.I):
                out.append(line)
                for i, p in enumerate(_paragraphs(text)):
                    out += ([">"] if i else []) + [f"> {p}"]
                placed = True
                continue
            if re.fullmatch(r"[-*]\s*", s):
                out += [f"- {p}" for p in _paragraphs(text)]
                placed = True
                continue
        out.append(line)
    if text and not placed and kind not in ("checks",):
        paras = _paragraphs(text)
        # Right under the heading, before the template's other lines.
        lead = 0
        while lead < len(out) and not out[lead].strip():
            lead += 1
        out = ["", *("\n\n".join(paras).split("\n")), ""] + out[lead:]
    return out


def make_note(meta: dict, v: Values, when: dt.datetime, extra: dict, pictures: list[str]) -> str:
    """The note: the form's template, filled in."""
    text = fill_placeholders(meta["template"], v.title, when)
    text = _front(text, v, extra)
    kinds = {s["name"]: s["kind"] for s in meta["sections"]}
    leads = {s["name"] for s in meta["sections"] if s.get("lead")}
    lines = text.split("\n")
    out: list[str] = []
    i = 0
    # Front matter as is.
    if lines and lines[0].strip() == "---":
        end = lines.index("---", 1) if "---" in lines[1:] else 0
        out, i = lines[: end + 1], end + 1
    while i < len(lines):
        line = lines[i]
        h = re.match(r"^##\s+(.*)$", line)
        c = re.match(r"^>\s*\[!(\w+)\][+-]?\s*(.*)$", line.strip())
        if c and (" ".join(c[2].split()) or c[1].capitalize()) in leads and not any(
                re.match(r"^##\s", l) for l in out):
            name = " ".join(c[2].split()) or c[1].capitalize()
            out.append(line)
            out += [f"> {p}" for p in _paragraphs(v.texts.get(name, ""))]
            i += 1
            continue
        if not h:
            out.append(line)
            i += 1
            continue
        name = " ".join(h[1].split())
        j = i + 1
        while j < len(lines) and not re.match(r"^##\s", lines[j]):
            j += 1
        out.append(line)
        out += _section_body(name, lines[i + 1:j], kinds.get(name, "lines"), v)
        i = j
    text = "\n".join(out).rstrip() + "\n"
    text = re.sub(r"\n{3,}", "\n\n", text)
    if pictures:
        text += "\n> [!note]- Handwritten pages\n" + "\n".join(
            f"> ![Page {n}]({ref})" for n, ref in pictures) + "\n"
    return text


def note_name(doc_name: str, form_type: str, title: str, when: dt.datetime) -> str:
    """The copy's name on the device, without a leading "Idea - "; an untouched
    "+ New Idea" copy is named after what was written as its title."""
    name = re.sub(rf"^\s*{re.escape(form_type)}\s*[-–—:]\s*", "", doc_name, flags=re.I).strip()
    if not name or name.startswith(PREFIX.strip()) or name.lower().startswith(f"{PREFIX}{form_type}".lower()):
        name = title or f"{form_type} {when:%Y-%m-%d %H%M}"
    return name
