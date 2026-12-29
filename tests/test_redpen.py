"""Red-pen editing: a real edit page is built, synthetic pen strokes are drawn
where the words landed, and a fake model answers for the handwriting."""

import math
from types import SimpleNamespace

import pymupdf
import pytest
from rmscene import scene_items as si

from rmsend import cli, redpen, rmdoc, sent

DRAFT = """---
title: Why I write on paper
---
I think that writing on paper is a **very important** part of how I think.
When I type, I edit while I write and lose the thread.

Screens are distracting. Every app wants something from me, and
notifications are always there in the corner of my eye.

Paper is slow and that is the point.
"""


@pytest.fixture
def built(tmp_path):
    return redpen.build(DRAFT, "draft", tmp_path, ink_mode="normal")


@pytest.fixture
def lay(built):
    return redpen.Layout(built.meta)


def pt(x, y, width=163.2):
    w_pt = width / redpen.MM_PER_PT
    return si.Point((x / redpen.MM_PER_PT - w_pt / 2) * rmdoc.SCALE,
                    y / redpen.MM_PER_PT * rmdoc.SCALE, 0, 0, 0, 0)


def line(points):
    return si.Line(si.PenColor.BLACK, si.Pen.FINELINER_2, [pt(x, y) for x, y in points], 1.0, 0)


def seg(x0, y0, x1, y1, steps=8):
    return line([(x0 + (x1 - x0) * i / steps, y0 + (y1 - y0) * i / steps) for i in range(steps + 1)])


def loop(box, pad=1.5):
    x0, y0, x1, y1 = box
    cx, cy, rx, ry = (x0 + x1) / 2, (y0 + y1) / 2, (x1 - x0) / 2 + pad, (y1 - y0) / 2 + pad
    return line([(cx + rx * math.cos(a / 20 * 2 * math.pi), cy + ry * math.sin(a / 20 * 2 * math.pi))
                 for a in range(21)])


def writing(x, y, n=3):
    """A few letters of handwriting starting at (x, y)."""
    return [line([(x + i * 3, y + 2), (x + i * 3 + 1, y), (x + i * 3 + 2, y + 2)]) for i in range(n)]


def page(index, pdf_page, lines):
    p = rmdoc.Page(f"p{index}", index, pdf_page, repr([l.points[0] for l in lines]).encode())
    p._tree = SimpleNamespace(root=SimpleNamespace(children=dict(enumerate(lines))))
    return p


def doc_of(built, lines, extra_pages=()):
    pdf = built.path.read_bytes()
    pages = [page(0, 0, lines), *extra_pages]
    return rmdoc.RmDoc("doc", built.path.stem, "pdf", [], pages, pdf)


def tok(lay, text, nth=0):
    hits = [i for i, t in enumerate(lay.src.tokens) if t.text == text]
    return hits[nth]


def box(lay, t):
    return lay.word_box(t)


def fake_read(answers):
    seen = []

    def read(img, prompt, key):
        seen.append(prompt)
        for needle, answer in answers.items():
            if needle in prompt:
                return answer
        return "NONE"
    read.seen = seen
    return read


def run(lay, built, lines, answers=None, extra_pages=()):
    marks, notes, warnings = redpen.find_marks(lay, doc_of(built, lines, extra_pages))
    return redpen.changes_from(lay, marks, notes, fake_read(answers or {}), warnings), warnings


def apply_all(changes, text, choice=None):
    edits = []
    for c in changes:
        edits += redpen.primitives(c, text, choice)
    return redpen.apply(text, edits)


# ---------------------------------------------------------------------- source


def test_parse_ties_words_to_the_file():
    src = redpen.parse("---\na: 1\n---\nA **bold** [link](http://x) and [[Note|alias]].\n\n"
                       "- item `code`\n\n## Head\n\n> [!quote] Q\n> said\n")
    words = [t.text for t in src.tokens]
    assert words == ["A", "bold", "link", "and", "alias.", "item", "code", "Head", "Q", "said"]
    bold = src.tokens[1]
    assert src.text[bold.start:bold.end] == "bold" and bold.style == "b"
    assert [b.kind for b in src.blocks] == ["para", "item", "heading", "quote"]
    assert [b.para for b in src.blocks] == [1, 2, 0, 3]


def test_build_places_every_word(built):
    m = built.meta
    assert m["sha"] == redpen.sha(DRAFT) and m["source"] == DRAFT
    assert all(w is not None for w in m["words"])
    assert [l["n"] for l in m["lines"]] == sorted(l["n"] for l in m["lines"])
    with pymupdf.open(built.path) as pdf:
        assert redpen.read_layout(pdf)["name"] == "draft"
        assert pdf[0].rect.width > pdf[0].rect.height   # a wide page


# ---------------------------------------------------------------------- marks


def strike(lay, *words):
    bs = [box(lay, tok(lay, w)) for w in words]
    y = (bs[0][1] + bs[0][3]) / 2 + 0.3
    return seg(bs[0][0] - 0.5, y, bs[-1][2] + 0.5, y)


def test_strike_deletes(lay, built):
    changes, _ = run(lay, built, [strike(lay, "think", "that")])
    assert [(c.kind, c.target) for c in changes] == [("delete", "think that")]
    assert apply_all(changes, DRAFT).startswith("---\ntitle: Why I write on paper\n---\nI writing on paper")


def test_strike_with_writing_above_replaces_and_keeps_bold(lay, built):
    b = box(lay, tok(lay, "very"))
    lines = [strike(lay, "very", "important"), *writing(b[0] + 2, b[1] - 5)]
    changes, _ = run(lay, built, lines, {'replaces the struck-out words "very important"': "central"})
    assert [(c.kind, c.text) for c in changes] == [("replace", "central")]
    assert "is a **central** part" in apply_all(changes, DRAFT)


def test_strike_with_margin_word_replaces_and_stet_cancels(lay, built):
    b = box(lay, tok(lay, "distracting."))
    margin = lay.cols["notes"][0] + 3
    note = writing(margin, b[1])
    changes, _ = run(lay, built, [strike(lay, "distracting."), *note], {"margin": "noisy."})
    assert [(c.kind, c.text) for c in changes] == [("replace", "noisy.")]
    changes, _ = run(lay, built, [strike(lay, "distracting."), *note], {"margin": "stet"})
    assert changes == []


def test_caret_inserts(lay, built):
    b = box(lay, tok(lay, "lose"))
    x = b[0] - 0.6
    caret = line([(x - 1.2, b[3] + 0.8), (x, b[3] - 1.2), (x + 1.2, b[3] + 0.8)])
    changes, _ = run(lay, built, [caret, *writing(x - 3, b[1] - 5)], {"caret": "slowly"})
    assert [(c.kind, c.text) for c in changes] == [("insert", "slowly ")]
    assert "write and slowly lose the thread" in apply_all(changes, DRAFT)


def test_circle_and_note_asks_for_a_rewrite(lay, built):
    t0, t1 = tok(lay, "Every"), tok(lay, "app")
    b0, b1 = box(lay, t0), box(lay, t1)
    lines = [loop((b0[0], b0[1], b1[2], b1[3])), *writing(lay.cols["notes"][0] + 3, b0[1])]
    changes, _ = run(lay, built, lines, {"margin": "tighten"})
    assert [(c.kind, c.instruction, c.target) for c in changes] == [("rewrite", "tighten", "Every app")]
    assert "is a central" not in apply_all(changes, DRAFT, "Each app")
    assert "Each app wants" in apply_all(changes, DRAFT, "Each app")


def test_wavy_underline_is_rephrase(lay, built):
    b0, b1 = box(lay, tok(lay, "slow")), box(lay, tok(lay, "point."))
    y = b0[3] + 0.8
    wave = line([(b0[0] + i * 0.8, y + (0.7 if i % 2 else -0.3)) for i in range(int((b1[2] - b0[0]) / 0.8))])
    changes, _ = run(lay, built, [wave])
    assert [(c.kind, c.instruction) for c in changes] == [("rewrite", "rephrase")]


def test_underline_with_comment(lay, built):
    b = box(lay, tok(lay, "notifications"))
    lines = [seg(b[0], b[3] + 0.8, b[2], b[3] + 0.9), *writing(lay.cols["notes"][0] + 3, b[1])]
    changes, _ = run(lay, built, lines, {"margin": "which ones?"})
    assert [(c.kind, c.text, c.target) for c in changes] == [("comment", "which ones?", "notifications")]
    out = apply_all(changes, DRAFT)
    assert "eye.\n<!-- red pen: which ones? -->" in out
    critic = redpen.apply(DRAFT, redpen.primitives(changes[0], DRAFT, style="critic"))
    assert "{==notifications==}{>>red pen: which ones?<<}" in critic


def test_bar_and_cut_deletes_the_paragraph(lay, built):
    first, last = lay.lines[lay.line_of_token[tok(lay, "Screens")]], \
        lay.lines[lay.line_of_token[tok(lay, "eye.")]]
    bar = seg(lay.cols["text"][0] - 2, first["y0"], lay.cols["text"][0] - 2, last["y1"])
    lines = [bar, *writing(lay.cols["notes"][0] + 3, first["y0"])]
    changes, _ = run(lay, built, lines, {"margin": "cut"})
    assert [c.kind for c in changes] == ["delete"] and changes[0].whole
    out = apply_all(changes, DRAFT)
    assert "Screens" not in out and "the thread.\n\nPaper is slow" in out


def test_brackets_and_move(lay, built):
    b0, b1 = box(lay, tok(lay, "Paper")), box(lay, tok(lay, "point."))
    open_ = line([(b0[0] - 0.4, b0[1]), (b0[0] - 1.2, b0[1]), (b0[0] - 1.2, b0[3]), (b0[0] - 0.4, b0[3])])
    close = line([(b1[2] + 0.4, b1[1]), (b1[2] + 1.2, b1[1]), (b1[2] + 1.2, b1[3]), (b1[2] + 0.4, b1[3])])
    lines = [open_, close, *writing(lay.cols["notes"][0] + 3, b0[1])]
    changes, _ = run(lay, built, lines, {"margin": "→ start"})
    assert [(c.kind, c.target) for c in changes] == [("move", "Paper is slow and that is the point.")]
    out = apply_all(changes, DRAFT)
    assert out.split("---\n")[2].startswith("Paper is slow and that is the point. I think")


def test_order_box(lay, built):
    o = lay.cols["order"]
    changes, _ = run(lay, built, writing(o[0] + 3, o[1] + 6), {"paragraph numbers": "3 1"})
    assert [(c.kind, c.order) for c in changes] == [("order", [3, 1])]
    out = apply_all(changes, DRAFT)
    body = out.split("---\n")[2]
    assert body.index("Paper is slow") < body.index("Screens") < body.index("I think")


def test_margin_note_beside_a_line(lay, built):
    b = box(lay, tok(lay, "Screens"))
    changes, _ = run(lay, built, writing(lay.cols["notes"][0] + 3, b[1]), {"margin": "nice"})
    assert [(c.kind, c.text) for c in changes] == [("comment", "nice")]


def test_unread_handwriting_is_unclear(lay, built):
    b = box(lay, tok(lay, "very"))
    lines = [strike(lay, "very", "important"), *writing(b[0] + 2, b[1] - 5)]
    marks, notes, warnings = redpen.find_marks(lay, doc_of(built, lines))
    changes = redpen.changes_from(lay, marks, notes, lambda img, p, k: None, warnings)
    assert [c.kind for c in changes] == ["unclear"] and changes[0].unread


def test_instruction_words():
    assert redpen.instruction("Tighten") == ("rewrite", "tighten")
    assert redpen.instruction("awk.") == ("rewrite", "awk")
    assert redpen.instruction("example?") == ("rewrite", "example")
    assert redpen.instruction("tone: formal") == ("rewrite", "tone:formal")
    assert redpen.instruction("→ after ¶3") == ("move", "after 3")
    assert redpen.instruction("move to end") == ("move", "end")
    assert redpen.instruction("stet") == ("stet", "")
    assert redpen.instruction("cut") == ("cut", "")
    assert redpen.instruction("which apps?") == ("comment", "which apps?")


# ---------------------------------------------------------------------- applying


def test_remap_follows_the_file():
    old = "one two\nthree four\nfive six\n"
    new = "zero\none two\nthree FOUR\nfive six\n"
    r = redpen.Remap(old, new)
    s = old.index("six")
    assert r.edits([(s, s + 3, "seven")]) == [(new.index("six"), new.index("six") + 3, "seven")]
    f = old.index("four")
    assert r.edits([(f, f + 4, "4")]) is None
    with pytest.raises(redpen.Conflict):
        redpen.apply("abcdef", [(0, 3, "x"), (2, 4, "y")])


def test_review_accepts_skips_and_edits(lay, built):
    lines = [strike(lay, "think", "that"), strike(lay, "distracting.")]
    changes, _ = run(lay, built, lines)
    answers = iter(["a", "e", "noisy."])
    said = []
    accepted = redpen.review(changes, DRAFT, ask=lambda p: next(answers), say=said.append)
    out = redpen.apply(DRAFT, [e for es in accepted for e in es])
    assert "I writing on paper" in out and "Screens are noisy. Every" in out


def test_review_rewrite_options(lay, built):
    b0, b1 = box(lay, tok(lay, "Every")), box(lay, tok(lay, "app"))
    lines = [loop((b0[0], b0[1], b1[2], b1[3])), *writing(lay.cols["notes"][0] + 3, b0[1])]
    changes, _ = run(lay, built, lines, {"margin": "rephrase"})
    answers = iter(["2"])
    accepted = redpen.review(changes, DRAFT, ask=lambda p: next(answers), say=lambda s: None,
                             rewrite=lambda c: ["All apps", "Each app"])
    assert "Each app wants" in redpen.apply(DRAFT, accepted[0])
    assert redpen.parse_options("1. One\n2) Two\n3. Three") == ["One", "Two", "Three"]
    assert "tighten" in redpen.rewrite_prompt(DRAFT, "x", "tighten").lower()


# ---------------------------------------------------------------------- practice


def test_practice_scores(tmp_path):
    text, expected = redpen.practice()
    b = redpen.build(text, "practice", tmp_path, ink_mode="normal", practice=expected)
    assert b.meta["practice"] == expected and not b.meta.get("missing")
    perfect = [redpen.Change(w["kind"], 0, 0, w.get("text", ""), target=w["target"],
                             instruction=w.get("text", ""),
                             order=[int(x) for x in w["text"].split()] if w["kind"] == "order" else [])
               for w in expected]
    assert all(v == "ok" for _, _, v in redpen.score(expected, perfect))
    assert redpen.score(expected, [])[0][2] == "not found"


# ---------------------------------------------------------------------- command


def test_edit_send_and_apply_critic(isolated_config, tmp_path, monkeypatch, capsys):
    note = tmp_path / "draft.md"
    note.write_text(DRAFT)
    uploads = []
    monkeypatch.setattr(cli.upload, "cloud_upload", lambda f, folder, *a: uploads.append((f, folder)) or f.stem)
    assert cli.main(["edit", str(note), "--ink", "normal", "--cloud"]) == 0
    assert uploads[0][1] == "/Edits" and uploads[0][0].name == "Edit - Why I write on paper.pdf"
    doc_id, rec = sent.load().find("edit", str(note.resolve()))
    assert rec["name"] == "Edit - Why I write on paper" and rec["round"] == 1

    built = redpen.Built(uploads[0][0], None)
    with pymupdf.open(built.path) as pdf:
        built.meta = redpen.read_layout(pdf)
    lay = redpen.Layout(built.meta)
    doc = doc_of(built, [strike(lay, "think", "that")])
    monkeypatch.setattr(rmdoc, "load", lambda p: doc)
    note.write_text("New first line.\n" + DRAFT)   # edited since sending: still fits
    assert cli.main(["edit", str(note), "--apply", "--critic", "--no-ocr",
                     "--rmdoc", str(tmp_path / "x.rmdoc")]) == 0
    out = note.read_text()
    assert out.startswith("New first line.\n") and "I {--think that--} writing" in out
    assert "backup" in capsys.readouterr().out


def test_pull_leaves_red_pen_documents_alone(built, isolated_config, tmp_path, monkeypatch, capsys):
    from rmsend import config, pull
    doc = doc_of(built, [seg(20, 30, 40, 30)])
    assert pull.is_red_pen(doc)
    monkeypatch.setattr(pull.rmdoc, "load", lambda path: doc)
    p = pull.Puller(config.load(), use_ocr=False, state_path=tmp_path / "s.json")
    assert p.process(tmp_path / "x.rmdoc") is None
    assert "red-pen document" in capsys.readouterr().out


# ------------------------------------------------- shapes seen on the device


def test_scribbled_strike_is_one_delete(lay, built):
    b = box(lay, tok(lay, "lose"))
    y = (b[1] + b[3]) / 2
    zig = line([(b[0], y), (b[2], y + 0.3), (b[0] + 0.3, y + 0.1), (b[2] - 0.2, y + 0.4)])
    back = line([(b[2], y + 0.2), (b[0], y + 0.1), (b[2], y + 0.3)])
    changes, _ = run(lay, built, [zig, back])
    assert [(c.kind, c.target) for c in changes] == [("delete", "lose")]


def test_short_bar_beside_a_one_line_paragraph(lay, built):
    l = lay.lines[lay.line_of_token[tok(lay, "slow")]]
    bar = seg(lay.cols["text"][0] - 1.5, l["y0"] - 0.6, lay.cols["text"][0] - 1.4, l["y1"] + 0.6)
    lines = [bar, *writing(lay.cols["notes"][0] + 3, l["y0"])]
    changes, _ = run(lay, built, lines, {"margin": "tighten"})
    assert [(c.kind, c.instruction, c.target) for c in changes] == [
        ("rewrite", "tighten", "Paper is slow and that is the point.")]


def test_bracket_in_two_strokes(lay, built):
    b0, b1 = box(lay, tok(lay, "Every")), box(lay, tok(lay, "me,"))
    spine = seg(b0[0] - 1.0, b0[1] - 0.3, b0[0] - 1.0, b0[3] + 0.3)
    feet = line([(b0[0] - 1.0, b0[1] - 0.3), (b0[0] + 0.2, b0[1] - 0.3)])
    close = line([(b1[2] + 0.4, b1[1]), (b1[2] + 1.4, b1[1]), (b1[2] + 1.4, b1[3]), (b1[2] + 0.4, b1[3])])
    lines = [spine, feet, close, *writing(lay.cols["notes"][0] + 3, b0[1])]
    changes, _ = run(lay, built, lines, {"margin": "cut"})
    assert [(c.kind, c.target) for c in changes] == [
        ("delete", "Every app wants something from me,")]


def test_misread_keywords_and_split_numbers():
    assert redpen.instruction("√eph-asc") == ("rewrite", "rephrase")
    assert redpen.instruction("tigthen") == ("rewrite", "tighten")
    assert redpen.instruction("cute")[0] == "comment"   # never a fuzzy cut
    valid = lambda n: 1 <= n <= 12
    assert redpen._fix_order([1, 1, 10], valid) == [11, 10]
    assert redpen._fix_order([2, 1, 3], valid) == [2, 1, 3]


def _wave(x0, x1, y):
    return line([(x0 + i * 0.8, y + (0.7 if i % 2 else -0.3)) for i in range(int((x1 - x0) / 0.8))])


def test_wavy_line_over_two_lines_is_one_rephrase(lay, built):
    # A paragraph that wraps: one stroke under the end of a line, one under the start of the next.
    li = next(i for i in range(len(lay.lines) - 1)
              if lay.src.tokens[lay.lines[i]["tokens"][-1]].block
              == lay.src.tokens[lay.lines[i + 1]["tokens"][0]].block)
    a, b = lay.lines[li], lay.lines[li + 1]
    mid = box(lay, a["tokens"][len(a["tokens"]) // 2])
    stop = box(lay, b["tokens"][1])
    lines = [_wave(mid[0], a["x1"], a["y1"] + 0.8), _wave(b["x0"], stop[2], b["y1"] + 0.8)]
    changes, _ = run(lay, built, lines)
    want = a["tokens"][len(a["tokens"]) // 2:] + b["tokens"][:2]
    assert [(c.kind, c.instruction) for c in changes] == [("rewrite", "rephrase")]
    assert changes[0].target == " ".join(lay.src.tokens[t].text for t in want)


def test_wide_two_stroke_bracket(lay, built):
    b0, b1 = box(lay, tok(lay, "Every")), box(lay, tok(lay, "me,"))
    top = seg(b0[0] - 0.3, b0[1] - 1.5, b0[0] + 2.3, b0[1] - 0.9)       # the foot, 3.1 mm wide in all
    spine = line([(b0[0] - 0.8, b0[1] - 0.9), (b0[0] - 0.5, b0[3] + 1.3), (b0[0] + 1.4, b0[3] + 1.3)])
    close = line([(b1[2] + 0.4, b1[1]), (b1[2] + 1.4, b1[1]), (b1[2] + 1.4, b1[3]), (b1[2] + 0.4, b1[3])])
    lines = [top, spine, close, *writing(lay.cols["notes"][0] + 3, b0[1])]
    changes, _ = run(lay, built, lines, {"margin": "cut"})
    assert [(c.kind, c.target) for c in changes] == [("delete", "Every app wants something from me,")]


def test_every_edit_document_ends_with_a_key(built):
    meta = built.meta
    assert meta["key_page"] == meta["pages"] - 1
    with pymupdf.open(built.path) as pdf:
        assert redpen.KEY_TITLE in pdf[meta["key_page"]].get_text()
        assert [l.get("page") for l in pdf[0].get_links()] == [meta["key_page"]]   # page 1 → key
        assert [l.get("page") for l in pdf[meta["key_page"]].get_links()] == [0]  # and back
    # The key's words are not the text: no word or line of the draft is placed on it.
    assert all(w is None or w[0] < meta["key_page"] for w in meta["words"])
    assert all(l["page"] < meta["key_page"] for l in meta["lines"])


def test_marks_on_the_key_are_not_read(lay, built):
    key = built.meta["key_page"]
    scribbles = [seg(20, 30, 60, 30), seg(30, 40, 70, 40), *writing(130, 40)]
    marks, notes, _ = redpen.find_marks(lay, doc_of(built, [], [page(1, key, scribbles)]))
    assert marks == [] and notes == []


def test_order_can_be_written_in_any_margin():
    assert redpen.instruction("order 3 1 2") == ("order", "3 1 2")
    assert redpen.instruction("¶3 ¶1 ¶2") == ("order", "3 1 2")
    assert redpen.instruction("new order: 2, 1") == ("order", "2 1")
    assert redpen.instruction("3 1") == ("order", "3 1")
    assert redpen.instruction("2020")[0] == "comment"          # one number is not an order
    assert redpen.instruction("move after 3") == ("move", "after 3")


def test_order_note_beside_any_line(lay, built):
    b = box(lay, tok(lay, "notifications"))
    changes, _ = run(lay, built, writing(lay.cols["notes"][0] + 3, b[1]), {"margin": "order 3 1"})
    assert [(c.kind, c.order) for c in changes] == [("order", [3, 1])]
    body = apply_all(changes, DRAFT).split("---\n")[2]
    assert body.index("Paper is slow") < body.index("Screens") < body.index("I think")
