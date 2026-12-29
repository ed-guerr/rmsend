"""Forms: pages to write a note on, made from your vault's note templates.

Each template (an Obsidian template like Idea Template.md) becomes a PDF: the
title and front matter fields on the first page, then every `##` section on a
page of its own. On the Move you duplicate the form, rename the copy and
write; `rmsend pull` turns the copy into a note made from the same template.

Python lays out every box here and passes the positions to
templates/form.typ, which only draws them. The same positions, with the
template itself, are embedded in the PDF (rmsend-form.json), so any copy of a
form can be read section by section later, even after the template changes.
"""

from __future__ import annotations

import hashlib
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field
from importlib import resources
from pathlib import Path

from . import devices, ink
from .render import _run, require

LAYOUT_VERSION = 1
EMBED_NAME = "rmsend-form.json"
SUBJECT = "rmsend-form"
FOLDER = "/Forms"
PREFIX = "+ New "
HEX = re.compile(r"#[0-9a-fA-F]{6}")

# The forms that come with rmsend (templates/forms/*.md); [forms] in the
# config points at your own templates instead.
TYPES = {
    "Idea": {"template": "Idea", "folder": "Ideas", "colour": "#d4570f"},
    "Research": {"template": "Research", "folder": "Research", "colour": "#1d4fa0"},
    "Decision": {"template": "Decision", "folder": "Decisions", "colour": "#b3202a"},
    "Book": {"template": "Book", "folder": "Books", "colour": "#1f7a4d"},
    "Project": {"template": "Project", "folder": "Projects", "colour": "#6b3fb0"},
    "Meeting": {"template": "Meeting", "folder": "Meetings", "colour": "#0e7c86"},
    "Interview": {"template": "Interview", "folder": "Interviews", "colour": "#8a6a00"},
}
COLOURS = ["#d4570f", "#1d4fa0", "#b3202a", "#1f7a4d", "#6b3fb0", "#0e7c86", "#8a6a00", "#a02c7a"]

# Front matter that rmsend fills in itself, so there is nothing to write.
AUTO_FIELDS = {"type", "tags", "date", "created", "processed", "aliases", "cssclasses"}

PITCH = 6.0      # writing lines, as in the journal
GAP = 2.5


# -------------------------------------------------------------------- settings


@dataclass
class FormType:
    name: str
    template: str     # file name in the templates folder, with or without .md
    folder: str       # device folder under Settings.folder
    colour: str
    notes: str = ""   # where its notes go: a folder in the vault ("" = notebooks_dir)


@dataclass
class Settings:
    templates: str = ""          # folder of your templates; "" = the ones rmsend comes with
    folder: str = FOLDER
    types: list[FormType] = field(default_factory=list)


def load_settings(data: dict | None) -> Settings:
    data = dict(data or {})
    unknown = set(data) - {"templates", "folder", "types"}
    if unknown:
        raise ValueError(f"[forms]: unknown setting(s): {', '.join(sorted(unknown))}")
    templates = data.get("templates", "")
    folder = data.get("folder", FOLDER)
    if not isinstance(templates, str) or not isinstance(folder, str) or not folder.startswith("/"):
        raise ValueError('[forms]: templates is a folder path and folder a device folder like "/Forms"')
    raw = data.get("types", TYPES if not templates else None)
    if not raw or not isinstance(raw, dict):
        raise ValueError('[forms]: list your forms under types, e.g. '
                         'types = { Idea = { template = "Idea Template", folder = "Ideas" } }')
    types = []
    for i, (name, spec) in enumerate(raw.items()):
        if isinstance(spec, str):
            spec = {"template": spec}
        if not isinstance(spec, dict) or not isinstance(spec.get("template"), str):
            raise ValueError(f"[forms]: types.{name} needs a template")
        bad = set(spec) - {"template", "folder", "colour", "color", "notes"}
        if bad:
            raise ValueError(f"[forms]: types.{name} has unknown key(s): {', '.join(sorted(bad))}")
        colour = spec.get("colour", spec.get("color", COLOURS[i % len(COLOURS)]))
        if not isinstance(colour, str) or not HEX.fullmatch(colour):
            raise ValueError(f'[forms]: types.{name}.colour must look like "#d4570f"')
        sub = spec.get("folder", name)
        if not isinstance(sub, str) or not sub.strip("/ "):
            raise ValueError(f"[forms]: types.{name}.folder must be a folder name")
        notes = spec.get("notes", "")
        if not isinstance(notes, str):
            raise ValueError(f"[forms]: types.{name}.notes is a folder")
        types.append(FormType(name, spec["template"], sub.strip("/"), colour, notes))
    return Settings(templates, folder.rstrip("/") or "/", types)


def find_type(s: Settings, name: str) -> FormType:
    for t in s.types:
        if t.name.lower() == name.lower():
            return t
    raise ValueError(f"no form {name!r}: forms are {', '.join(t.name for t in s.types)}")


def template_text(s: Settings, t: FormType) -> str:
    name = t.template if t.template.endswith(".md") else t.template + ".md"
    if s.templates:
        path = Path(s.templates).expanduser() / name
        if not path.is_file():
            raise ValueError(f"[forms]: no template {path}")
        return path.read_text(encoding="utf-8")
    return resources.files("rmsend").joinpath(f"templates/forms/{name}").read_text(encoding="utf-8")


def device_folder(s: Settings, t: FormType) -> str:
    return f"{s.folder.rstrip('/')}/{t.folder}"


def form_name(t: FormType) -> str:
    return f"{PREFIX}{t.name}"


# --------------------------------------------------------------------- parsing


@dataclass
class Field:
    key: str
    label: str
    kind: str = "text"            # text, stars or choice
    options: list[str] = field(default_factory=list)


@dataclass
class Section:
    name: str
    kind: str = "lines"           # lines, todo, blocks or checks
    items: list[str] = field(default_factory=list)   # block labels or check labels
    links: list[str] = field(default_factory=list)   # [[Note]] fields at the top
    lead: bool = False            # a callout before the first section: short, on page 1


@dataclass
class Template:
    fields: list[Field]
    sections: list[Section]


def _label(key: str) -> str:
    words = re.sub(r"(?<=[a-z])(?=[A-Z])", " ", key).replace("_", " ").replace("-", " ").split()
    return " ".join(words).capitalize() if words else key


def parse(text: str) -> Template:
    """The parts of a note template a form needs: front matter fields to fill
    in, and the sections with what kind of writing each one holds."""
    fields_: list[Field] = []
    body = text
    m = re.match(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", text, re.S)
    if m:
        body = text[m.end():]
        for line in m[1].splitlines():
            fm = re.match(r"^([A-Za-z][\w -]*?):\s*(.*)$", line)
            if not fm:
                continue
            key, rest = fm[1].strip(), fm[2]
            value, _, comment = rest.partition(" #")
            value = value.strip().strip("\"'")
            if key.lower() in AUTO_FIELDS or "{{" in value:
                continue
            if key.lower() == "rating":
                fields_.append(Field(key, _label(key), "stars"))
                continue
            opts = re.search(r"options?\s*:?\s*(.*)", comment, re.I)
            if opts and opts[1].split():
                fields_.append(Field(key, _label(key), "choice", opts[1].replace(",", " ").split()))
            else:
                fields_.append(Field(key, _label(key)))

    sections: list[Section] = []
    cur: Section | None = None
    for raw in body.splitlines():
        line = raw.strip()
        if re.match(r"^#\s", line) or not line:
            continue
        if h := re.match(r"^##\s+(.*)$", line):
            cur = Section(" ".join(h[1].split()))
            sections.append(cur)
            continue
        if cur is None:
            if c := re.match(r"^>\s*\[!(\w+)\][+-]?\s*(.*)$", line):
                sections.append(Section(" ".join(c[2].split()) or c[1].capitalize(), lead=True))
            continue
        if h := re.match(r"^###+\s+(.*)$", line):
            cur.kind = "blocks"
            cur.items.append(h[1].strip())
        elif b := re.match(r"^[-*]\s+\[[ xX]?\]\s*(.*)$", line):
            if b[1].strip():
                cur.kind = "checks" if cur.kind in ("lines", "checks") else cur.kind
                cur.items.append(b[1].strip())
            else:
                cur.kind = "todo"
        elif n := re.match(r"^(\d+)[.)]\s*(.*)$", line):
            cur.kind = "blocks"
            cur.items.append(n[2].strip() or f"{n[1]}.")
        elif b := re.match(r"^[-*]\s*(.*)$", line):
            item = b[1].strip()
            if link := re.fullmatch(r"\[\[([^\]|#]+)(?:[|#][^\]]*)?\]\]", item):
                cur.links.append(_label(link[1].strip()))
            elif item:
                cur.kind = "blocks"
                cur.items.append(item)
        # Callouts, struck-out hints and plain text inside a section are left out.
    return Template(fields_, sections)


# ---------------------------------------------------------------------- layout


@dataclass
class Box:
    x: float
    y: float
    w: float
    h: float

    def as_list(self) -> list[float]:
        return [round(v, 2) for v in (self.x, self.y, self.w, self.h)]


def _text_width(text: str, pt: float = 7.0) -> float:
    return len(text) * pt * 0.19 + 1     # mm, roughly, for the form's sans serif


def layout(t: FormType, tpl: Template, device: devices.Device) -> dict:
    """Every element to draw, page by page, and the regions pull reads."""
    W, H = device.width_mm, device.height_mm
    x0, top, bottom = device.margin_x_mm, device.margin_top_mm, H - device.margin_bottom_mm
    width = W - 2 * x0
    lead = [s for s in tpl.sections if s.lead]
    checks = [s for s in tpl.sections if not s.lead and s.kind == "checks"]
    writing = [s for s in tpl.sections if not s.lead and s.kind != "checks"]
    npages = max(1, len(writing))
    pages: list[list[dict]] = [[] for _ in range(npages)]
    regions: list[dict] = []

    def strip(p: int) -> float:
        els = pages[p]
        els.append({"k": "pill", **_xywh(Box(x0, top, _text_width(t.name.upper(), 6) + 5, 4.6)),
                    "text": t.name.upper()})
        if npages > 1:
            tw = 5.0
            for i in range(npages):
                bx = Box(x0 + width - (npages - i) * (tw + 0.8) + 0.8, top, tw, 4.6)
                els.append({"k": "tab", **_xywh(bx), "n": i + 1, "cur": i == p})
        return top + 4.6 + 3.5

    def heading(p: int, y: float, text: str) -> float:
        pages[p].append({"k": "heading", "x": x0, "y": y, "w": width, "h": 6, "text": text})
        return y + 7.5

    def small(p: int, y: float, x: float, text: str) -> None:
        pages[p].append({"k": "small", "x": x, "y": y, "text": text})

    def area(p: int, s: Section, y: float, end: float) -> None:
        els = pages[p]
        for link in s.links:
            small(p, y, x0, link)
            box = Box(x0, y + 2.6, width, 5.4)
            els.append({"k": "line", "x": x0, "y": box.y + box.h, "w": width})
            regions.append({"page": p, "section": s.name, "link": link, "box": box.as_list()})
            y += 10
        if s.kind == "todo":
            rows = int((end - y) // PITCH)
            for r in range(rows):
                ry = y + r * PITCH
                cb = Box(x0, ry + PITCH - 4.0, 3.2, 3.2)
                els.append({"k": "check", **_xywh(cb)})
                els.append({"k": "line", "x": x0 + 5, "y": ry + PITCH, "w": width - 5})
                regions.append({"page": p, "section": s.name, "row": r, "check": cb.as_list(),
                                "box": Box(x0 + 5, ry, width - 5, PITCH).as_list()})
        elif s.kind == "blocks":
            n = len(s.items)
            each = (end - y - GAP * (n - 1)) / n
            for i, item in enumerate(s.items):
                by = y + i * (each + GAP)
                numbered = bool(re.fullmatch(r"\d+\.", item))
                if numbered:
                    els.append({"k": "number", "x": x0, "y": by + 0.5, "text": item.rstrip(".")})
                    box = Box(x0 + 6, by, width - 6, each)
                else:
                    small(p, by, x0, item)
                    box = Box(x0, by + 2.6, width, each - 2.6)
                els.append({"k": "lines", **_xywh(box)})
                regions.append({"page": p, "section": s.name, "item": item, "box": box.as_list()})
        else:
            box = Box(x0, y, width, end - y)
            els.append({"k": "lines", **_xywh(box)})
            regions.append({"page": p, "section": s.name, "box": box.as_list()})

    # Page 1: the title, front matter fields, choices, any lead callout.
    y = strip(0)
    small(0, y, x0, "Title")
    tbox = Box(x0, y + 2.6, width, 2 * PITCH)
    pages[0].append({"k": "lines", **_xywh(tbox), "strong": True})
    regions.append({"page": 0, "title": True, "box": tbox.as_list()})
    y = tbox.y + tbox.h + 3.5

    half = (width - 3) / 2
    col = 0
    for f in tpl.fields:
        wide = f.kind == "choice" and sum(_text_width(o) + 5 for o in f.options) > half
        if wide and col:
            y, col = y + 10, 0
        fx = x0 + col * (half + 3)
        fw = width if wide else half
        small(0, y, fx, f.label)
        if f.kind == "stars":
            for k in range(5):
                sb = Box(fx + k * 5.6, y + 3.0, 4.6, 4.6)
                pages[0].append({"k": "star", **_xywh(sb)})
                regions.append({"page": 0, "field": f.key, "value": k + 1, "box": sb.as_list()})
        elif f.kind == "choice":
            ox = fx
            for o in f.options:
                cb = Box(ox, y + 3.6, 3.2, 3.2)
                pages[0].append({"k": "check", **_xywh(cb)})
                pages[0].append({"k": "text", "x": ox + 4.4, "y": y + 3.7, "text": o})
                regions.append({"page": 0, "field": f.key, "value": o, "box": cb.as_list()})
                ox += _text_width(o) + 7
        else:
            fb = Box(fx, y + 2.6, fw, 5.4)
            pages[0].append({"k": "line", "x": fx, "y": fb.y + fb.h, "w": fw})
            regions.append({"page": 0, "field": f.key, "box": fb.as_list()})
        if wide or col == 1:
            y, col = y + 10, 0
        else:
            col = 1
    if col:
        y += 10

    for s in checks:
        small(0, y, x0, s.name)
        ox, oy = x0, y + 3.6
        for item in s.items:
            w = _text_width(item) + 7
            if ox + w > x0 + width and ox > x0:
                ox, oy = x0, oy + 5
            cb = Box(ox, oy, 3.2, 3.2)
            pages[0].append({"k": "check", **_xywh(cb)})
            pages[0].append({"k": "text", "x": ox + 4.4, "y": oy + 0.1, "text": item})
            regions.append({"page": 0, "section": s.name, "item": item, "box": cb.as_list()})
            ox += w
        y = oy + 3.2 + 3.5

    for s in lead:
        small(0, y, x0, s.name)
        box = Box(x0, y + 2.6, width, 2 * PITCH)
        pages[0].append({"k": "lines", **_xywh(box)})
        regions.append({"page": 0, "section": s.name, "box": box.as_list()})
        y = box.y + box.h + 3.5

    # Every section with writing in it: a page each, the first one under the title.
    for p, s in enumerate(writing):
        if p > 0:
            y = strip(p)
        y = heading(p, y, s.name)
        area(p, s, y, bottom)

    return {"pages": pages, "regions": regions}


def _xywh(b: Box) -> dict:
    return {"x": round(b.x, 2), "y": round(b.y, 2), "w": round(b.w, 2), "h": round(b.h, 2)}


# ----------------------------------------------------------------------- build


def fingerprint(text: str, device: devices.Device, ink_mode: str, t: FormType) -> str:
    key = json.dumps([LAYOUT_VERSION, text, device.name, ink_mode, t.name, t.colour])
    return hashlib.sha256(key.encode()).hexdigest()[:16]


def build(s: Settings, t: FormType, out_dir: Path,
          device: devices.Device = devices.DEVICES["move"], ink_mode: str = "vivid") -> Path:
    """The form's PDF, with its layout and template embedded for pull."""
    import pymupdf

    typst = require("typst")
    text = template_text(s, t)
    tpl = parse(text)
    if not tpl.sections:
        raise ValueError(f"template {t.template} has no ## sections to make pages of")
    plan = layout(t, tpl, device)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{form_name(t)}.pdf"
    data = {"title": form_name(t), "colour": t.colour, "pitch": PITCH, "pages": plan["pages"],
            "page": {"width": device.width_mm, "height": device.height_mm}}
    meta = {"version": LAYOUT_VERSION, "type": t.name, "template_name": t.template,
            "template": text, "device": device.name, "page": data["page"],
            "fields": [f.__dict__ for f in tpl.fields],
            "sections": [s_.__dict__ for s_ in tpl.sections],
            "regions": plan["regions"], "fingerprint": fingerprint(text, device, ink_mode, t)}
    with tempfile.TemporaryDirectory(prefix="rmsend-form-") as tmp_name:
        tmp = Path(tmp_name)
        src = resources.files("rmsend").joinpath("templates/form.typ")
        (tmp / "form.typ").write_text(src.read_text(encoding="utf-8"), encoding="utf-8")
        (tmp / "form.json").write_text(json.dumps(data), encoding="utf-8")
        _run([typst, "compile", str(tmp / "form.typ"), str(tmp / "out.pdf")], "typst")
        made = tmp / "out.pdf"
        if ink_mode != "normal":
            ink.enhance(made, tmp / "ink.pdf", ink_mode)
            made = tmp / "ink.pdf"
        with pymupdf.open(made) as pdf:
            pdf.set_metadata({**(pdf.metadata or {}), "subject": SUBJECT, "title": form_name(t)})
            pdf.embfile_add(EMBED_NAME, json.dumps(meta).encode("utf-8"), filename=EMBED_NAME)
            pdf.save(tmp / "final.pdf", garbage=3, deflate=True)
        shutil.move(tmp / "final.pdf", out)
    return out


def read_layout(pdf) -> dict | None:
    """The embedded layout of a form (a pymupdf Document), or None."""
    if (pdf.metadata or {}).get("subject") != SUBJECT:
        return None
    try:
        return json.loads(pdf.embfile_get(EMBED_NAME))
    except (ValueError, RuntimeError, KeyError):
        return None
