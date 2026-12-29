"""Red-pen editing of Word files: a real .docx is shown as text, synthetic pen
strokes are drawn on the built page, and the marks must come back as tracked
changes that give the edited text when accepted and the original when rejected."""

import docx
import pymupdf
import pytest

from rmsend import cli, redpen, rmdoc
from rmsend import redpen_docx as RD
from test_redpen import box, doc_of, fake_read, line, page, seg, strike, tok, writing


def make_docx(path):
    d = docx.Document()
    d.add_heading("Quarterly plan", 1)
    p = d.add_paragraph("We will ship the ")
    p.add_run("new editor").bold = True
    p.add_run(" in March, and the *beta* costs $5 [draft].")
    d.add_heading("Risks", 2)
    d.add_paragraph("Hiring is slow this year.", style="List Bullet")
    d.add_paragraph("1. Budget is tight.", style="List Bullet")
    d.add_table(rows=1, cols=2).cell(0, 0).text = "in a table"
    d.add_paragraph("The office move is planned for May.")
    d.add_paragraph("Closing thoughts go here.")
    d.save(path)
    return path


ORIGINAL = """Quarterly plan
We will ship the new editor in March, and the *beta* costs $5 [draft].
Risks
Hiring is slow this year.
1. Budget is tight.
The office move is planned for May.
Closing thoughts go here."""


@pytest.fixture
def word(tmp_path):
    return make_docx(tmp_path / "plan.docx")


@pytest.fixture
def sent(word, tmp_path):
    t = RD.load(word)
    built = redpen.build(t.md, "plan", tmp_path / "out", ink_mode="normal")
    return t, built, redpen.Layout(built.meta)


def body_text(path):
    """The original's text as accepted_text gives it (the table cell is not body text)."""
    return RD.accepted_text(path)


def bring_back(word, sent, lines, answers=None, rewrite=None, out=None, page2=()):
    t, built, lay = sent
    extra = [page(1, 1, list(page2))] if page2 else ()
    marks, notes, warnings = redpen.find_marks(lay, doc_of(built, lines, extra))
    changes = redpen.changes_from(lay, marks, notes, fake_read(answers or {}), warnings)
    current = RD.load(word)
    plan = RD.plan(changes, built.meta["source"], current, rewrite)
    out = out or word.with_name("out.docx")
    RD.write(current, plan, out)
    return changes, plan, out


def test_reads_paragraphs_as_markdown(word):
    t = RD.load(word)
    src = redpen.parse(t.md)
    kinds = [(b.kind, " ".join(src.tokens[i].text for i in b.tokens)) for b in src.blocks]
    assert kinds == [
        ("heading", "Quarterly plan"),
        ("para", "We will ship the new editor in March, and the *beta* costs $5 [draft]."),
        ("heading", "Risks"),
        ("item", "Hiring is slow this year."),
        ("item", "1. Budget is tight."),
        ("para", "The office move is planned for May."),
        ("para", "Closing thoughts go here."),
    ]
    assert t.tables == 1
    bold = [src.tokens[i] for i in src.blocks[1].tokens if src.tokens[i].style == "b"]
    assert [x.text for x in bold] == ["new", "editor"]
    # Every word shown maps back to the characters of the Word file.
    for tk in src.tokens:
        mapped = "".join(t.md[i] for i in range(tk.start, tk.end) if t.locs[i] is not None)
        assert mapped == tk.text


def test_refuses_a_document_with_tracked_changes(word, sent, tmp_path):
    _, _, out = bring_back(word, sent, [strike(sent[2], "slow")])
    with pytest.raises(RD.DocxError, match="tracked changes"):
        RD.load(out)


def test_strike_replace_and_insert_as_tracked_changes(word, sent):
    lay = sent[2]
    b = box(lay, tok(lay, "March,"))
    c = box(lay, tok(lay, "tight."))
    caret = line([(c[0] - 1.6, c[3] + 1.0), (c[0] - 0.8, c[3] - 1.4), (c[0], c[3] + 1.0)])
    lines = [strike(lay, "slow"),
             strike(lay, "March,"), *writing(b[0] + 1, b[1] - 5),
             caret, *writing(c[0] - 4, c[1] - 5)]
    changes, plan, out = bring_back(word, sent, lines, {
        'replaces the struck-out words "March,"': "April,", "to insert at a caret": "really"})
    assert sorted(c.kind for c in changes) == ["delete", "insert", "replace"]
    accepted = RD.accepted_text(out)
    assert "in April, and the *beta* costs $5 [draft]." in accepted
    assert "Hiring is this year." in accepted
    assert "Budget is really tight." in accepted
    assert RD.accepted_text(out, accept=False) == body_text(word)
    # Formatting kept: the bold run is untouched, the original file too.
    d = docx.Document(str(out))
    assert [r.text for r in d.paragraphs[1].runs if r.bold] == ["new editor"]
    assert RD.accepted_text(word) == ORIGINAL


def test_margin_note_becomes_a_word_comment(word, sent):
    lay = sent[2]
    b = box(lay, tok(lay, "office"))
    under = seg(b[0], b[3] + 0.8, b[2], b[3] + 0.8)
    lines = [under, *writing(lay.cols["notes"][0] + 3, b[1])]
    changes, plan, out = bring_back(word, sent, lines, {"margin": "which office?"})
    assert [c.kind for c in changes] == ["comment"]
    d = docx.Document(str(out))
    texts = [c.text for c in d.comments]
    assert texts == ["red pen: which office?"]
    assert list(d.comments)[0].author == "Red pen"
    assert RD.accepted_text(out) == body_text(word)   # a comment changes no text


def test_rewrite_puts_the_first_option_in_and_the_rest_in_a_comment(word, sent):
    lay = sent[2]
    first, last = box(lay, tok(lay, "Closing")), box(lay, tok(lay, "here."))
    y = first[3] + 0.8
    wavy = line([(first[0] + i * 0.8, y + (0.7 if i % 2 else -0.3))
                 for i in range(int((last[2] - first[0]) / 0.8))])
    assert lay.words[tok(lay, "Closing")][0] == 1   # on the second page
    changes, plan, out = bring_back(word, sent, [], page2=[wavy],
                                    rewrite=lambda c: ["Final thoughts.", "In closing.", "To end."])
    assert [(c.kind, c.instruction) for c in changes] == [("rewrite", "rephrase")]
    assert RD.accepted_text(out).endswith("Final thoughts.")
    d = docx.Document(str(out))
    note = [c.text for c in d.comments][0]
    assert "rephrase" in note and "2) In closing." in note and "3) To end." in note


def test_bar_and_cut_deletes_a_paragraph(word, sent):
    lay = sent[2]
    l = lay.lines[lay.line_of_token[tok(lay, "office")]]
    bar = seg(lay.cols["text"][0] - 1.5, l["y0"] - 0.6, lay.cols["text"][0] - 1.4, l["y1"] + 0.6)
    changes, plan, out = bring_back(word, sent, [bar, *writing(lay.cols["notes"][0] + 3, l["y0"])],
                                    {"margin": "cut"})
    assert [(c.kind, c.whole) for c in changes] == [("delete", True)]
    accepted = RD.accepted_text(out)
    assert "office" not in accepted and accepted.endswith("tight.\nClosing thoughts go here.")
    assert RD.accepted_text(out, accept=False) == body_text(word)


def test_new_order_moves_whole_paragraphs(word, sent):
    lay = sent[2]
    o = lay.cols["order"]
    src = lay.src
    office = src.blocks[src.tokens[tok(lay, "office")].block].para
    closing = src.blocks[src.tokens[tok(lay, "Closing")].block].para
    changes, plan, out = bring_back(word, sent, writing(o[0] + 3, o[1] + 6),
                                    {"paragraph numbers": f"{closing} {office}"})
    assert [c.kind for c in changes] == ["order"]
    accepted = RD.accepted_text(out)
    assert accepted.endswith("Closing thoughts go here.\nThe office move is planned for May.")
    assert RD.accepted_text(out, accept=False) == body_text(word)


def test_cli_send_and_apply_writes_a_copy(word, isolated_config, tmp_path, monkeypatch, capsys):
    uploads = []
    monkeypatch.setattr(cli.upload, "cloud_upload", lambda f, folder, *a: uploads.append((f, folder)) or f.stem)
    assert cli.main(["edit", str(word), "--ink", "normal", "--cloud"]) == 0
    assert "1 table won't be shown" in capsys.readouterr().out
    assert uploads[0][0].name == "Edit - Quarterly plan.pdf"
    built = redpen.Built(uploads[0][0], None)
    with pymupdf.open(built.path) as pdf:
        built.meta = redpen.read_layout(pdf)
    lay = redpen.Layout(built.meta)
    monkeypatch.setattr(rmdoc, "load", lambda p: doc_of(built, [strike(lay, "slow")]))
    before = word.read_bytes()
    assert cli.main(["edit", str(word), "--apply", "--no-ocr", "--rmdoc", str(tmp_path / "x.rmdoc")]) == 0
    out = word.with_name("plan (red pen).docx")
    assert "1 tracked change, 0 comments" in capsys.readouterr().out
    assert word.read_bytes() == before
    assert "Hiring is this year." in RD.accepted_text(out)
    # A second run never overwrites the first copy.
    assert cli.main(["edit", str(word), "--apply", "--no-ocr", "--rmdoc", str(tmp_path / "x.rmdoc")]) == 0
    assert word.with_name("plan (red pen 2).docx").exists()
    assert cli.main(["edit", str(word), "--apply", "--critic", "--no-ocr",
                     "--rmdoc", str(tmp_path / "x.rmdoc")]) == 2
