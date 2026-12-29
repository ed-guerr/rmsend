import pymupdf
import pytest

from rmsend import cli, config, devices, forms

DECISION = """---
type: decision
date: "{{date:YYYY-MM-DD}}"
status: active # Options : active closed
---

# {{title}}

## Context
- [[ProjectName]]

~~Summary~~

## Options  Considered
- Option A
- Option B

## Decision

## Why
"""

BOOK = """---
type: book
author:
rating:
---

# {{title}}

>[!summary]- One Sentence Thesis
## Summary

## Quotes

> [!quote]

## Three Ideas
1.
2.
3.

## Category
- [ ] Fiction
- [ ] Non-fiction

## Next
- [ ]
"""


def test_parse_fields_and_sections():
    d = forms.parse(DECISION)
    assert [(f.key, f.kind, f.options) for f in d.fields] == [("status", "choice", ["active", "closed"])]
    assert [(s.name, s.kind) for s in d.sections] == [
        ("Context", "lines"), ("Options Considered", "blocks"), ("Decision", "lines"), ("Why", "lines")]
    assert d.sections[0].links == ["Project name"] and d.sections[1].items == ["Option A", "Option B"]
    b = forms.parse(BOOK)
    assert [(f.key, f.kind) for f in b.fields] == [("author", "text"), ("rating", "stars")]
    kinds = {s.name: (s.kind, s.items, s.lead) for s in b.sections}
    assert kinds["One Sentence Thesis"] == ("lines", [], True)
    assert kinds["Three Ideas"] == ("blocks", ["1.", "2.", "3."], False)
    assert kinds["Category"] == ("checks", ["Fiction", "Non-fiction"], False)
    assert kinds["Next"][0] == "todo" and kinds["Quotes"][0] == "lines"


def test_settings():
    s = forms.load_settings({})
    assert [t.name for t in s.types] == ["Idea", "Research", "Decision", "Book", "Project",
                                       "Meeting", "Interview"]
    assert forms.device_folder(s, forms.find_type(s, "idea")) == "/Forms/Ideas"
    mine = forms.load_settings({"templates": "~/T", "folder": "/Notes/",
                                "types": {"Idea": "Idea Template", "Book": {"template": "Book Template",
                                                                         "color": "#112233"}}})
    assert mine.folder == "/Notes" and mine.types[1].colour == "#112233"
    assert forms.device_folder(mine, mine.types[0]) == "/Notes/Idea"
    for bad in ({"templates": "~/T"}, {"types": {"Idea": {"folder": "x"}}}, {"nope": 1},
                {"types": {"Idea": {"template": "T", "colour": "red"}}}, {"folder": "Forms"}):
        with pytest.raises(ValueError, match=r"\[forms\]"):
            forms.load_settings(bad)
    with pytest.raises(ValueError, match="no form"):
        forms.find_type(s, "recipe")


def _build(tmp_path, text, name="Decision"):
    (tmp_path / "tpl").mkdir(exist_ok=True)
    (tmp_path / "tpl" / f"T_{name}.md").write_text(text)
    s = forms.load_settings({"templates": str(tmp_path / "tpl"), "types": {name: f"T_{name}"}})
    return forms.build(s, s.types[0], tmp_path / "out")


def test_build_a_page_per_section_with_layout_embedded(tmp_path):
    out = _build(tmp_path, DECISION)
    assert out.name == "+ New Decision.pdf"
    with pymupdf.open(out) as pdf:
        assert pdf.page_count == 4
        assert [t[1] for t in pdf.get_toc()] == ["Context", "Options Considered", "Decision", "Why"]
        assert sorted(link["page"] for link in pdf[0].get_links()) == [0, 1, 2, 3]
        assert "Status" in pdf[0].get_text() and "Option B" in pdf[1].get_text()
        meta = forms.read_layout(pdf)
    assert meta["type"] == "Decision" and meta["template"] == DECISION
    regions = meta["regions"]
    assert {r["value"] for r in regions if r.get("field") == "status"} == {"active", "closed"}
    assert [r["page"] for r in regions if r.get("section") == "Why"] == [3]
    assert [r["item"] for r in regions if r.get("section") == "Options Considered"] == ["Option A", "Option B"]
    move = devices.DEVICES["move"]
    for r in regions:   # every region inside the writable part of the page
        x, y, w, h = r["box"]
        assert x >= move.margin_x_mm - 0.01 and x + w <= move.width_mm - move.margin_x_mm + 0.01
        assert y >= move.margin_top_mm and y + h <= move.height_mm - move.margin_bottom_mm + 0.01


def test_build_book_layout(tmp_path):
    out = _build(tmp_path, BOOK, "Book")
    with pymupdf.open(out) as pdf:
        meta = forms.read_layout(pdf)
        assert pdf.page_count == 4          # Summary, Quotes, Three Ideas, Next
        first = pdf[0].get_text()
        assert "One Sentence Thesis" in first and "Fiction" in first and "Rating" in first
    regions = meta["regions"]
    assert [r["value"] for r in regions if r.get("field") == "rating"] == [1, 2, 3, 4, 5]
    assert all(r["page"] == 0 for r in regions if r.get("section") in ("Category", "One Sentence Thesis"))
    rows = [r for r in regions if r.get("section") == "Next"]
    assert len(rows) > 15 and all("check" in r for r in rows)


def test_bundled_forms_build(tmp_path):
    s = forms.load_settings({})
    for t in s.types:
        with pymupdf.open(forms.build(s, t, tmp_path)) as pdf:
            assert forms.read_layout(pdf)["type"] == t.name
            assert pdf.page_count == len([x for x in forms.parse(forms.template_text(s, t)).sections
                                          if not x.lead and x.kind != "checks"])


def test_meeting_and_interview_forms():
    s = forms.load_settings({})
    meeting = forms.parse(forms.template_text(s, forms.find_type(s, "Meeting")))
    assert [(f.key, f.kind) for f in meeting.fields] == [
        ("attendees", "text"), ("project", "text"), ("kind", "choice")]
    assert [(x.name, x.kind) for x in meeting.sections] == [
        ("Agenda", "blocks"), ("Notes", "lines"), ("Decisions", "lines"),
        ("Actions", "todo"), ("Follow-up", "lines")]
    interview = forms.parse(forms.template_text(s, forms.find_type(s, "Interview")))
    assert [(f.key, f.kind) for f in interview.fields][-2:] == [("stage", "choice"), ("rating", "stars")]
    assert [(x.name, x.kind) for x in interview.sections] == [
        ("Prep", "blocks"), ("Their Questions", "lines"), ("My Questions", "lines"),
        ("Impressions", "blocks"), ("Next Steps", "todo"), ("Follow-up", "blocks")]


def test_not_a_form(two_column_pdf):
    with pymupdf.open(two_column_pdf) as pdf:
        assert forms.read_layout(pdf) is None


def test_cli_sends_each_form_once(isolated_config, tmp_path, monkeypatch, capsys):
    sent = []
    monkeypatch.setattr(cli, "send", lambda f, how, folder, **kw: sent.append((f.name, folder)) or "ok")
    assert cli.main(["forms", "idea", "book", "--cloud"]) == 0
    assert sent == [("+ New Idea.pdf", "/Forms/Ideas"), ("+ New Book.pdf", "/Forms/Books")]
    assert cli.main(["forms", "idea", "--cloud"]) == 0
    assert len(sent) == 2 and "unchanged" in capsys.readouterr().out
    assert cli.main(["forms", "idea", "--cloud", "--again"]) == 0
    assert len(sent) == 3
    assert cli.main(["forms", "--list"]) == 0
    assert "Decision  (Decision -> /Forms/Decisions)" in capsys.readouterr().out
    assert cli.main(["forms", "recipe"]) == 2


def test_config_checks_forms(isolated_config):
    isolated_config.write_text(isolated_config.read_text() + '\n[forms]\nfolder = "Forms"\n')
    with pytest.raises(ValueError, match="forms"):
        config.load(isolated_config)
