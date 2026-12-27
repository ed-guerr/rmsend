import pymupdf
import pytest
from PIL import Image

from rmsend import render


def _doc(tmp_path, body, **kw):
    return render.Doc(title=kw.pop("title", "A Title"), body=body, resource_dir=tmp_path, **kw)


def test_pdf_is_move_sized_with_title_block(tmp_path):
    out = render.to_pdf(_doc(tmp_path, "Hello *world*.\n\n$$E = mc^2$$\n",
                             authors=["Ada Lovelace"], source="https://example.com/a",
                             published="2026-01-02"), tmp_path / "a.pdf")
    page = pymupdf.open(out)[0]
    mm = 25.4 / 72
    assert page.rect.width * mm == pytest.approx(91.8, abs=0.1)
    assert page.rect.height * mm == pytest.approx(163.2, abs=0.1)
    text = page.get_text()
    for expected in ("A Title", "Ada Lovelace", "example.com", "2026-01-02", "Hello"):
        assert expected in text
    assert any(l.get("uri") == "https://example.com/a" for l in page.get_links())


def test_notes_margin_narrows_the_text(tmp_path):
    body = "word " * 400
    plain = render.to_pdf(_doc(tmp_path, body), tmp_path / "p.pdf")
    wide = render.to_pdf(_doc(tmp_path, body), tmp_path / "w.pdf", notes_margin=True)
    right = lambda pdf: max(b[2] for b in pymupdf.open(pdf)[0].get_text("blocks"))  # noqa: E731
    # the text stops well short of where it did (by more than the extra
    # margin minus the usual one), whatever the font's width
    assert right(wide) < right(plain) - 30


def test_images_brackets_missing_remote_and_webp(tmp_path):
    Image.new("RGB", (40, 30), "red").save(tmp_path / "pic.webp")
    Image.new("RGB", (40, 30), "blue").save(tmp_path / "pic.bmp")
    body = ("![alt with [brackets] inside](pic.webp)\n\n"
            "![odd format](pic.bmp)\n\n"
            "![gone](missing.png)\n\n"
            "![remote](https://example.com/x.png)\n\n"
            "Talk to @someone about it.\n")
    out = render.to_pdf(_doc(tmp_path, body), tmp_path / "i.pdf")
    doc = pymupdf.open(out)
    assert sum(len(p.get_images()) for p in doc) == 2
    text = "".join(p.get_text() for p in doc)
    assert "[gone]" in text and "[remote]" in text and "@someone" in text


def test_wide_equation_and_table_stay_on_the_page(tmp_path):
    eq = "$$" + " + ".join(f"x_{{{i}}}^{{{i}}}" for i in range(40)) + "$$\n\n"
    table = "| a | b | c |\n|---|---|---|\n| " + " | ".join(["$\\int_0^\\infty e^{-x^2} dx$"] * 3) + " |\n"
    out = render.to_pdf(_doc(tmp_path, eq + table), tmp_path / "e.pdf")
    for page in pymupdf.open(out):
        for d in page.get_drawings():
            assert d["rect"].x1 <= page.rect.width + 0.5
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                assert l["bbox"][2] <= page.rect.width + 0.5


def test_epub(tmp_path):
    out = render.to_epub(_doc(tmp_path, "# Part\n\nText.\n", source="https://example.com/a"),
                         tmp_path / "a.epub")
    assert out.read_bytes()[:2] == b"PK"


def test_bottom_strip_left_clear_for_device_page_label(tmp_path):
    out = render.to_pdf(_doc(tmp_path, "line of text\n\n" * 300), tmp_path / "b.pdf")
    for page in pymupdf.open(out):
        strip_top = page.rect.height - 13 / 25.4 * 72  # 13 mm
        assert all(b[3] <= strip_top + 0.5 for b in page.get_text("blocks"))


def test_highlight_does_not_hide_text(tmp_path):
    """Regression: highlights were drawn as solid yellow blocks over the text."""
    from pathlib import Path
    from rmsend import rmdoc
    pdf = render.to_pdf(_doc(tmp_path, "word " * 300), tmp_path / "h.pdf")
    doc = rmdoc.load(Path(__file__).parent / "fixtures" / "move-article-annotated.rmdoc")
    doc.pdf = pdf.read_bytes()
    page = next(p for p in doc.pages if p.has_marks)
    page.pdf_page = 0
    img = rmdoc.render_page(doc, page).convert("L")
    r = next(i for i in page._items() if type(i).__name__ == "GlyphRange").rectangles[0]
    cx = pymupdf.open(pdf)[0].rect.width * rmdoc.SCALE / 2
    band = img.crop((int(r.x + cx), int(r.y), int(r.x + cx + r.w), int(r.y + r.h)))
    assert band.getextrema()[0] < 120  # dark text visible under the highlight


def test_paper_pro_page_size(tmp_path):
    from rmsend.devices import DEVICES
    out = render.to_pdf(_doc(tmp_path, "Some text.\n"), tmp_path / "pro.pdf", device=DEVICES["pro"])
    page = pymupdf.open(out)[0]
    mm = 25.4 / 72
    assert page.rect.width * mm == pytest.approx(179.7, abs=0.1)
    assert page.rect.height * mm == pytest.approx(239.6, abs=0.1)
    strip_top = page.rect.height - 16 / mm
    assert all(b[3] <= strip_top + 0.5 for b in page.get_text("blocks"))
