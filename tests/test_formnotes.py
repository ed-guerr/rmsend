"""Filled-in form copies back as notes: synthetic strokes drawn at known
places on a real form, read by a fake model that says which part it saw."""

import datetime as dt
import hashlib
from types import SimpleNamespace

import pytest
from rmscene import scene_items as si

from rmsend import config, formnotes, forms, pull, rmdoc

TEMPLATE = """---
type: Idea
created: "{{date:YYYY-MM-DD}} {{time:HH:mm}}"
status: open # Options: open closed
rating:
area:
processed: false
---

# {{title}}

## Capture

## Category
- [ ] Task
- [ ] Project Idea

## Options
- Option A
- Option B

## Next Steps
- [ ]

## Quotes

> [!quote]

## Ideas
1.
2.

## Context
- [[ProjectName]]

## Later
-
"""


def stroke(x0, y0, x1, y1, width_mm=91.8):
    """A pen stroke from (x0, y0) to (x1, y1), in mm on the page."""
    width_pt = width_mm / formnotes.MM_PER_PT

    def pt(x, y):
        return si.Point((x / formnotes.MM_PER_PT - width_pt / 2) * rmdoc.SCALE,
                        y / formnotes.MM_PER_PT * rmdoc.SCALE, 0, 0, 0, 0)
    steps = 6
    pts = [pt(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps) for i in range(steps + 1)]
    return si.Line(si.PenColor.BLACK, si.Pen.FINELINER_2, pts, 1.0, 0)


def page(index, pdf_page, lines):
    p = rmdoc.Page(f"p{index}", index, pdf_page, repr([l.points[0] for l in lines]).encode())
    p._tree = SimpleNamespace(root=SimpleNamespace(children={i: l for i, l in enumerate(lines)}))
    return p


def word(box, dy=0.0):
    """Handwriting in a part: a few strokes along its first line, a little above it."""
    x, y, w, h = box
    return [stroke(x + 2 + i * 9, y + 2 + dy, x + 8 + i * 9, y + 4.5 + dy) for i in range(3)]


def tick(box):
    x, y, w, h = box
    return stroke(x + 0.5, y + 1.5, x + w + 0.5, y - 1.5)   # pokes out of the box


@pytest.fixture
def form(tmp_path):
    (tmp_path / "tpl").mkdir()
    (tmp_path / "tpl" / "T.md").write_text(TEMPLATE)
    s = forms.load_settings({"templates": str(tmp_path / "tpl"), "types": {"Idea": "T"}})
    out = forms.build(s, s.types[0], tmp_path / "forms")
    import pymupdf
    with pymupdf.open(out) as pdf:
        meta = forms.read_layout(pdf)
    return out, meta


def region(meta, **want):
    return next(r for r in meta["regions"] if all(r.get(k) == v for k, v in want.items()))


def filled(form, name="Idea - Looper pedal", extra_page=True):
    out, meta = form
    by_page: dict[int, list] = {}

    def add(r, lines):
        by_page.setdefault(r["page"], []).extend(lines)
    add(region(meta, title=True), word(region(meta, title=True)["box"], dy=-2.5))  # sits above the box
    add(region(meta, field="status", value="closed"), [tick(region(meta, field="status", value="closed")["box"])])
    add(region(meta, field="rating", value=4), [tick(region(meta, field="rating", value=4)["box"])])
    add(region(meta, field="area"), word(region(meta, field="area")["box"]))
    add(region(meta, section="Category", item="Project Idea"),
        [tick(region(meta, section="Category", item="Project Idea")["box"])])
    add(region(meta, section="Capture"), word(region(meta, section="Capture")["box"]))
    add(region(meta, section="Options", item="Option B"), word(region(meta, section="Options", item="Option B")["box"]))
    rows = [r for r in meta["regions"] if r.get("section") == "Next Steps"]
    add(rows[0], [tick(rows[0]["check"])] + word(rows[0]["box"], dy=-1))
    add(rows[1], word(rows[1]["box"], dy=-1))
    add(region(meta, section="Quotes"), word(region(meta, section="Quotes")["box"]))
    add(region(meta, section="Ideas", item="2."), word(region(meta, section="Ideas", item="2.")["box"]))
    add(region(meta, section="Context", link="Project name"),
        word(region(meta, section="Context", link="Project name")["box"]))
    pages = [page(i, i, by_page.get(i, [])) for i in range(len(meta["sections"]) - 1)]
    last = len(pages)
    if extra_page:   # a blank page added after the last one: more of "Later"
        pages.append(page(last, None, [stroke(10, 20, 40, 24)]))
    created = int(dt.datetime(2026, 12, 28, 9, 30).timestamp() * 1000)
    return rmdoc.RmDoc("doc-1", name, "pdf", [], pages, out.read_bytes(), created)


@pytest.fixture
def puller(tmp_path, monkeypatch):
    (tmp_path / "vault" / ".obsidian").mkdir(parents=True)
    cfg = config.Config(notebooks_dir=str(tmp_path / "vault" / "rough"),
                        markdown_dir=str(tmp_path / "vault" / "articles"),
                        ocr_url="http://127.0.0.1:9/v1")
    p = pull.Puller(cfg, state_path=tmp_path / "state.json")
    seen = []

    answers = {}

    def fake_read(self, img, prompt, key):   # like the real cache: one answer per stroke set
        seen.append(prompt)
        part = prompt.split("'")[1]
        if part == "Next Steps item":
            answers.setdefault(key, f"step {len([k for k in answers if 'step' in answers[k]]) + 1}")
            return answers[key]
        return {"title": "Looper pedal", "Area": "Music", "Capture": "A pedal\nthat loops.\n\nSecond idea.",
                "Quotes": "To be is to do", "Ideas: 2.": "two", "Options: Option B": "cheaper",
                "Project name": "Pedalboard", "Later": "more later"}.get(part, f"?{part}")
    monkeypatch.setattr(pull.Puller, "read", fake_read)
    p.seen = seen
    return p


def test_strokes_sorted_into_parts(form):
    _, meta = form
    parts = formnotes.sort_strokes(meta, filled(form))
    got = {}
    for p in parts:
        r = p.region
        key = "title" if r.get("title") else (r.get("field"), r.get("section"), r.get("value"),
                                              r.get("item"), r.get("row"), r.get("link"))
        if p.strokes or p.ticks or p.extra:
            got[key] = (len(p.strokes), p.ticks, len(p.extra))
    assert got["title"] == (3, 0, 0)                         # above the box still counts
    assert got[("status", None, "closed", None, None, None)] == (0, 1, 0)
    assert got[("rating", None, 4, None, None, None)] == (0, 1, 0)
    assert got[(None, "Category", None, "Project Idea", None, None)] == (0, 1, 0)
    assert got[(None, "Next Steps", None, None, 0, None)] == (3, 1, 0)   # ticked and written
    assert got[(None, "Next Steps", None, None, 1, None)] == (3, 0, 0)
    assert got[(None, "Later", None, None, None, None)] == (0, 0, 1)    # the added page
    assert sum(len(p.strokes) + p.ticks for p in parts) == sum(len(pg.pen_lines) for pg in filled(form).pages[:-1])


def test_note_from_the_template(puller, form, tmp_path):
    doc = filled(form)
    _, meta = form
    note = puller.form(doc, meta, "/Forms/Ideas/Idea - Looper pedal")
    assert note == tmp_path / "vault" / "rough" / "Looper pedal.md"   # "Idea - " left off
    text = note.read_text()
    assert 'created: "2026-12-28 09:30"' in text
    assert 'status: "closed" # Options: open closed' in text
    assert "rating: 4" in text and 'area: "Music"' in text and "processed: false" in text
    assert 'remarkable_id: "doc-1"' in text and 'remarkable_form: "Idea"' in text
    assert "# Looper pedal\n" in text
    assert "## Capture\n\nA pedal that loops.\n\nSecond idea.\n" in text
    assert "- [ ] Task\n- [x] Project Idea" in text
    assert "- Option A\n- Option B: cheaper" in text
    assert "- [x] step 1\n- [ ] step 2\n" in text
    assert "> [!quote]\n> To be is to do" in text
    assert "1.\n2. two" in text
    assert "- [[Pedalboard]]" in text
    assert "## Later\n- more later" in text
    assert "> [!note]- Handwritten pages" in text and "attachments/" in text
    assert "{{" not in text
    assert "a note about an idea" in puller.seen[0]


def test_pull_again_updates_until_edited(puller, form, tmp_path, capsys):
    _, meta = form
    note = puller.form(filled(form), meta, "")
    first = note.read_text()
    assert puller.form(filled(form), meta, "") == note and note.read_text() == first
    note.write_text(first.replace("processed: false", "processed: true"))
    moved = tmp_path / "vault" / "elsewhere"
    moved.mkdir()
    note.rename(moved / note.name)
    puller.state["forms"].clear()          # found by its id even without the record
    assert puller.form(filled(form), meta, "") == moved / note.name
    assert "left as is" in capsys.readouterr().out
    assert "processed: true" in (moved / note.name).read_text()
    assert not note.exists()


def test_unnamed_copy_takes_the_written_title_and_notes_folder(puller, form, tmp_path, monkeypatch):
    _, meta = form
    puller.cfg.forms = {"types": {"Idea": {"template": "Idea", "notes": "Ideas inbox"}}}
    note = puller.form(filled(form, name="+ New Idea"), meta, "")
    assert note == tmp_path / "vault" / "Ideas inbox" / "Looper pedal.md"


def test_unread_handwriting_waits(puller, form, monkeypatch):
    _, meta = form
    monkeypatch.setattr(pull.Puller, "read", lambda self, img, prompt, key: None)
    assert puller.form(filled(form), meta, "") is None and puller.missed


def test_process_skips_blank_copies_and_finds_forms(puller, form, monkeypatch):
    out, meta = form
    doc = filled(form)
    blank = rmdoc.RmDoc("doc-2", "+ New Idea", "pdf", [], [page(0, 0, [])], out.read_bytes())
    monkeypatch.setattr(rmdoc, "load", lambda path: {"a": doc, "b": blank}[path])
    assert puller.process("b") is None
    assert puller.process("a").name == "Looper pedal.md"


def test_moment_formats():
    when = dt.datetime(2027, 1, 5, 7, 4)
    assert formnotes.moment("YYYY-MM-DD HH:mm", when) == "2027-01-05 07:04"
    assert formnotes.moment("dddd, MMMM D", when) == "Tuesday, January D"
    assert formnotes.fill_placeholders("{{date}} {{time}} {{title}}", "T", when) == "2027-01-05 07:04 T"
