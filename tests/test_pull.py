"""rmsend pull, tested on files from a Paper Pro Move: real metadata, page
tags and highlights, with every handwritten stroke replaced by a synthetic
straight line (the article PDF is left out)."""

import json
import os
import shutil
import sys
import zipfile
from pathlib import Path

import pytest

from rmsend import config, pull, render, rmdoc

FIX = Path(__file__).parent / "fixtures"
ARTICLE = FIX / "move-article-annotated.rmdoc"
NOTEBOOK = FIX / "move-notebook.rmdoc"
ARTICLE_ID = "127844e2-e466-4f35-a90d-c4c471d7614c"
HIGHLIGHT = ("I thought a model with the capabilities and output quality of GPT-4 "
             "needed a datacenter class server with one or more $40,000+ GPUs")


def test_move_highlight_is_one_passage_with_new_colour_code():
    doc = rmdoc.load(ARTICLE)
    assert doc.id == ARTICLE_ID and doc.file_type == "pdf"
    marked = [p for p in doc.pages if p.has_marks]
    assert [p.index for p in marked] == [5]
    hl = marked[0].glyph_highlights
    assert [h.text for h in hl] == [HIGHLIGHT]
    assert hl[0].colour == "COLOR_14"  # Move colour unknown to rmscene's enum
    assert len(marked[0].pen_lines) == 8  # a margin note (synthetic strokes)


def test_notebook_page_renders():
    doc = rmdoc.load(NOTEBOOK)
    assert doc.file_type == "notebook" and doc.name == "rmsend test"
    assert [p.tags for p in doc.pages] == [["idea"], ["idea"]]  # page tags from the Move
    page = doc.pages[0]
    assert len(page.pen_lines) == 24 and page.pdf_page is None  # 24 synthetic strokes
    img = rmdoc.render_page(doc, page)
    assert img.width > 300 and img.height > 150
    assert img.convert("L").getextrema()[0] < 50  # ink was drawn


@pytest.fixture
def puller(tmp_path, monkeypatch):
    cfg = config.Config(markdown_dir=str(tmp_path / "articles"),
                        notebooks_dir=str(tmp_path / "rough"), ocr_url="http://127.0.0.1:9/v1")
    p = pull.Puller(cfg, state_path=tmp_path / "state.json")
    calls = []

    def fake_read(self, img, prompt, key):
        calls.append(key)
        return "Crazy!" if key.startswith("margin") else "Hello\ngood morning"
    monkeypatch.setattr(pull.Puller, "read", fake_read)
    p.calls = calls
    return p


def test_notebook_note(puller, tmp_path):
    note = puller.process(NOTEBOOK, "/rmsend test")
    assert note == tmp_path / "rough" / "rmsend test.md"
    text = note.read_text()
    assert "## Page 1 #idea" in text and "## Page 2 #idea" in text
    assert "Hello\ngood morning" in text
    assert 'remarkable_id: "19475dcd-6eed-4657-a55e-2ff6dce5f4c7"' in text
    assert len(list((tmp_path / "rough" / "attachments").glob("*.png"))) == 2


def test_article_updates_matching_note_and_keeps_user_text(puller, tmp_path):
    articles = tmp_path / "articles"
    articles.mkdir()
    existing = articles / "Things we learned.md"
    existing.write_text(f'---\ntitle: "T"\nremarkable_id: "{ARTICLE_ID}"\n---\nMy own thoughts.\n')
    for _ in range(2):  # pulling twice replaces the block instead of adding one
        assert puller.process(ARTICLE, "/Inbox/x") == existing
    text = existing.read_text()
    assert text.count(pull.END) == 1
    assert "My own thoughts." in text
    assert f"> {HIGHLIGHT}" in text and "- ✍️ Crazy!" in text


def test_article_matched_by_source_url_in_pdf(puller, tmp_path):
    """Articles sent by rmsend carry their URL in the PDF metadata."""
    url = "https://example.com/post"
    pdf = render.to_pdf(render.Doc("Post", "Some text.\n", tmp_path, source=url), tmp_path / "p.pdf")
    work = tmp_path / "doc"
    with zipfile.ZipFile(ARTICLE) as z:
        z.extractall(work)
    # Point the real annotations at page 1 of a one-page PDF.
    content = work / f"{ARTICLE_ID}.content"
    data = json.loads(content.read_text())
    page_id = data["pages"][5]
    data.update(pages=[page_id], redirectionPageMap=[0], pageCount=1)
    content.write_text(json.dumps(data))
    shutil.copy(pdf, work / f"{ARTICLE_ID}.pdf")
    packed = tmp_path / "doc.rmdoc"
    with zipfile.ZipFile(packed, "w") as z:
        for f in work.rglob("*"):
            if f.is_file():
                z.write(f, f.relative_to(work))
    articles = tmp_path / "articles"
    articles.mkdir()
    note = articles / "Post.md"
    note.write_text(f'---\ntitle: "Post"\nsource: "{url}"\n---\n')
    assert puller.process(packed) == note
    assert f'remarkable_id: "{ARTICLE_ID}"' in note.read_text()


# ------------------------------------------------------------ against "rmapi"


@pytest.fixture
def fake_cloud(tmp_path, monkeypatch):
    bin_dir = tmp_path / "bin"
    bin_dir.mkdir()
    log = tmp_path / "rmapi.log"
    listing = [{"id": "19475dcd-6eed-4657-a55e-2ff6dce5f4c7", "name": "rmsend test",
                "type": "DocumentType", "modifiedClient": "2026-12-26T00:48:43Z", "tags": []}]
    (bin_dir / "rmapi").write_text(f"""#!{sys.executable}
import json, shutil, sys
args = sys.argv[1:]
open({str(log)!r}, "a").write(" ".join(args) + "\\n")
if args[:2] == ["-ni", "find"]:
    print("[d] /\\n[d] /trash\\n[f] /rmsend test")
elif args[:3] == ["-ni", "-json", "ls"]:
    print(json.dumps({listing!r}))
elif args[:2] == ["-ni", "get"]:
    shutil.copy({str(NOTEBOOK)!r}, "rmsend test.rmdoc")
else:
    sys.exit(3)
""")
    (bin_dir / "rmapi").chmod(0o755)
    token = tmp_path / "rmapi.conf"
    token.write_text("devicetoken: " + "x" * 60 + "\n")
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("RMAPI_CONFIG", str(token))
    return log


def test_run_is_read_only_incremental_and_retries_unread(fake_cloud, tmp_path, capsys):
    cfg = config.Config(notebooks_dir=str(tmp_path / "rough"), ocr_url="http://127.0.0.1:9/v1")
    state = tmp_path / "state.json"
    # No vision model reachable: the note is written, but the doc is not
    # marked done, so the next pull tries the handwriting again.
    assert pull.Puller(cfg, state_path=state).run() == 0
    assert "not transcribed" in (tmp_path / "rough" / "rmsend test.md").read_text()
    assert json.loads(state.read_text())["docs"] == {}
    calls = fake_cloud.read_text().splitlines()
    assert all(c.split()[1] in ("find", "-json", "get") for c in calls)

    # With handwriting read, the doc is recorded and the next run skips it.
    p = pull.Puller(cfg, state_path=state)
    p.ocr = type("O", (), {"available": lambda s: True,
                           "read": lambda s, img, prompt: "Hello"})()
    p.run()
    assert "Hello" in (tmp_path / "rough" / "rmsend test.md").read_text()
    pull.Puller(cfg, state_path=state, use_ocr=False).run()
    assert "nothing changed" in capsys.readouterr().out


def test_highlight_colours():
    from rmscene import scene_items as si
    assert rmdoc.highlight_hex(si.PenColor.GREEN, None) == "#a8e6a1"
    assert rmdoc.highlight_hex(si.PenColor.HIGHLIGHT, (12, 200, 99, 255)) == "#0cc863"  # stored colour wins
    # Move codes, calibrated on the device; black RGBA means "not set"
    assert rmdoc.highlight_hex(si.PenColor(14), (0, 0, 0, 255)) == "#9cc7ff"  # blue
    assert rmdoc.highlight_hex(si.PenColor(15), (0, 0, 0, 255)) == "#ffc078"  # orange
    assert rmdoc.highlight_hex(si.PenColor(16), (0, 0, 0, 255)) == "#d0d0d0"  # gray
    assert rmdoc.highlight_hex(si.PenColor(99), (0, 0, 0, 255)) == rmdoc.DEFAULT_HIGHLIGHT
    doc = rmdoc.load(ARTICLE)
    hl = next(p for p in doc.pages if p.has_marks).glyph_highlights[0]
    assert hl.hex.startswith("#") and len(hl.hex) == 7


def test_paper_highlights_go_to_their_article(puller, tmp_path, monkeypatch):
    """A daily paper: the highlight on page 6 belongs to the second article,
    whose note is made from the copy kept with the paper."""
    folder = tmp_path / "paper"
    (folder / "attachments").mkdir(parents=True)
    (folder / "attachments" / "pic-1.jpg").write_bytes(b"jpeg")
    (folder / "attachments" / "unused.jpg").write_bytes(b"jpeg")
    note_b = ('---\ntitle: "Second"\nsource: "https://b.example/2"\ntags:\n  - "daily-paper"\n---\n'
              f"Intro.\n\n![](attachments/pic-1.jpg)\n\n{HIGHLIGHT} and more.\n")
    manifest = {"name": "Tech Paper - 2026-12-26", "folder": str(folder), "articles": [
        {"title": "First", "url": "https://a.example/1", "first_page": 0, "last_page": 3,
         "note": "---\ntitle: First\n---\nA\n"},
        {"title": "Second", "url": "https://b.example/2", "first_page": 4, "last_page": 9,
         "note": note_b}]}
    monkeypatch.setattr(pull, "paper_manifest", lambda doc: manifest)
    puller.process(ARTICLE, "/Daily/Tech Paper - 2026-12-26")
    articles = tmp_path / "articles"
    assert sorted(p.name for p in articles.glob("*.md")) == ["Second.md"]
    text = (articles / "Second.md").read_text()
    assert 'remarkable_paper: "Tech Paper - 2026-12-26"' in text
    assert "### Page 6" in text and f"> {HIGHLIGHT}" in text
    assert '<mark class="rmsend"' in text  # highlighted in the article text too
    assert (articles / "attachments" / "pic-1.jpg").exists()
    assert not (articles / "attachments" / "unused.jpg").exists()
    # pulling again updates the same note
    puller.process(ARTICLE, "/Daily/Tech Paper - 2026-12-26")
    assert sorted(p.name for p in articles.glob("*.md")) == ["Second.md"]


def test_rmsend_documents_are_dispatched_by_kind(monkeypatch, tmp_path):
    from types import SimpleNamespace
    calls = []
    monkeypatch.setitem(pull.KINDS, "test", lambda self, doc, marked, entry: calls.append(entry) or (True, "done"))
    doc = SimpleNamespace(pages=[], file_type="pdf")
    monkeypatch.setattr(pull.rmdoc, "load", lambda path: doc)
    monkeypatch.setattr(pull, "document_kind", lambda d: "test")
    puller = pull.Puller.__new__(pull.Puller)
    assert puller.process(tmp_path / "x.rmdoc", "/Somewhere/x") == "done"
    assert calls == ["/Somewhere/x"]
    # A kind pull doesn't know is treated like any other document.
    monkeypatch.setattr(pull, "document_kind", lambda d: "something-new")
    cleared = []
    monkeypatch.setattr(pull.Puller, "clear_marks", lambda self, d: cleared.append(d))
    assert puller.process(tmp_path / "x.rmdoc") is None and cleared == [doc]
