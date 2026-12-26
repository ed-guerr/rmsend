import re

import pymupdf
import pytest

from rmsend import pdftools


def marks(pdf) -> list[int]:
    text = "".join(page.get_text() for page in pymupdf.open(pdf))
    return [int(m) for m in re.findall(r"MARK(\d+)", text)]


def test_reflow_makes_move_shaped_pages_in_reading_order(two_column_pdf, tmp_path):
    out = pdftools.reflow(two_column_pdf, tmp_path / "out.pdf")
    doc = pymupdf.open(out)
    for page in doc:
        assert page.rect.height / page.rect.width == pytest.approx(pdftools.MOVE_ASPECT, rel=1e-3)
    # Every paragraph survives exactly once, left column before right column.
    assert marks(out) == list(range(1, 61))
    # Text remains real text (highlightable), at roughly full size: the page is
    # about one column wide, so a line fills most of it.
    assert len(doc) > len(pymupdf.open(two_column_pdf))


def test_reflow_never_cuts_through_a_line(two_column_pdf, tmp_path):
    out = pdftools.reflow(two_column_pdf, tmp_path / "out.pdf")
    src_lines = [l for p in pymupdf.open(two_column_pdf) for l in p.get_text().splitlines() if l.strip()]
    out_text = "\n".join(p.get_text() for p in pymupdf.open(out))
    missing = [l for l in src_lines if l.strip() not in out_text]
    assert missing == []


def test_reflow_refuses_single_column(one_column_pdf, tmp_path):
    with pytest.raises(pdftools.NotTwoColumn):
        pdftools.reflow(one_column_pdf, tmp_path / "out.pdf")


def test_crop_trims_margins_and_keeps_text(one_column_pdf, tmp_path):
    out = pdftools.crop(one_column_pdf, tmp_path / "out.pdf")
    src, dst = pymupdf.open(one_column_pdf), pymupdf.open(out)
    assert len(dst) == len(src)
    assert dst[0].rect.width < src[0].rect.width - 150  # 1.5in margins each side
    assert marks(out) == marks(one_column_pdf)


def test_reflow_leaves_bottom_strip_clear(two_column_pdf, tmp_path):
    out = pdftools.reflow(two_column_pdf, tmp_path / "out.pdf")
    for page in pymupdf.open(out):
        strip_top = page.rect.height - page.rect.width * pdftools.BOTTOM_RESERVE
        assert all(b[3] <= strip_top + 0.5 for b in page.get_text("blocks"))


def test_reflow_for_paper_pro_uses_its_shape(two_column_pdf, tmp_path):
    from rmsend.devices import DEVICES
    pro = DEVICES["pro"]
    out = pdftools.reflow(two_column_pdf, tmp_path / "pro.pdf", device=pro)
    for page in pymupdf.open(out):
        assert page.rect.height / page.rect.width == pytest.approx(pro.aspect, rel=1e-3)
    assert marks(out) == list(range(1, 61))


# ------------------------------------------------------------------- sideways


def page_words(pdf) -> list[set[str]]:
    return [{w[4] for w in page.get_text("words")} for page in pymupdf.open(pdf)]


def page_of(pages: list[set[str]], word: str) -> int:
    hits = [i for i, words in enumerate(pages) if word in words]
    assert len(hits) == 1, f"{word} on pages {hits}"
    return hits[0]


@pytest.fixture(scope="module")
def sideways_out(book_pdf, tmp_path_factory):
    notes: list[str] = []
    out = pdftools.sideways(book_pdf, tmp_path_factory.mktemp("side") / "side.pdf",
                            report=notes.append)
    return out, notes


def test_sideways_makes_wide_screen_shaped_pages(sideways_out):
    out, notes = sideways_out
    assert notes == []  # every page passed the checks
    doc = pymupdf.open(out)
    assert doc.page_count > 4
    for page in doc:
        assert page.rect.width / page.rect.height == pytest.approx(pdftools.MOVE_ASPECT, rel=1e-3)


def test_sideways_keeps_text_at_print_size(sideways_out, book_pdf):
    """Only content wider than the column (none here) or taller than the screen
    is shrunk: the code box and the long table are cut, not shrunk."""
    out, _ = sideways_out
    src_size = next(s["size"] for b in pymupdf.open(book_pdf)[0].get_text("dict")["blocks"]
                    for l in b.get("lines", []) for s in l["spans"] if "INTRO1" in s["text"])
    for page in pymupdf.open(out):
        for b in page.get_text("dict")["blocks"]:
            for l in b.get("lines", []):
                for s in l["spans"]:
                    if re.search(r"(INTRO|CODE|ROW)\d", s["text"]):
                        assert s["size"] == pytest.approx(src_size, rel=0.02) or "CODE" in s["text"]


def test_sideways_keeps_headings_captions_and_table_headers_together(sideways_out):
    out, _ = sideways_out
    pages = page_words(out)
    assert page_of(pages, "HEADB") == page_of(pages, "AFTERB1:")
    assert page_of(pages, "CAPFIG") in (page_of(pages, "MID1:") - 1, page_of(pages, "MID1:"))
    assert page_of(pages, "CAPTAB") == page_of(pages, "HEADROW") == page_of(pages, "ROW1")


def test_sideways_splits_long_tables_between_rows_only(sideways_out):
    out, _ = sideways_out
    pages = page_words(out)
    for i in (3, 6, 9, 12, 15, 18, 21, 24, 27, 30):  # rows with a two-line note
        assert page_of(pages, f"ROW{i}") == page_of(pages, f"CELLEND{i}")
    assert len({page_of(pages, f"ROW{i}") for i in range(1, 31)}) > 1  # it did split


def test_sideways_cuts_code_boxes_between_lines(sideways_out):
    out, _ = sideways_out
    pages = page_words(out)
    code_pages = {page_of(pages, f"CODE{i}") for i in range(1, 46)}
    assert len(code_pages) > 1


def test_pieces_keep_box_borders(book_pdf):
    """A code box or callout is cut between its lines, but each piece is as
    wide as the box, so its border isn't cut off."""
    src, out, regions, placed = _layout(book_pdf)
    frames = [(i.pno, f) for i in map(pdftools.page_info, src) for f in i.frames]
    assert frames
    for pno, f in frames:
        pieces = [p.clip for p in placed if p.pno == pno and p.clip.intersects(f)]
        assert pieces and all(c.x0 <= f.x0 + 0.5 and c.x1 >= f.x1 - 0.5 for c in pieces)


def test_sideways_turned_pages(book_pdf, tmp_path):
    out = pdftools.sideways(book_pdf, tmp_path / "turned.pdf", rotate=90, report=print)
    doc = pymupdf.open(out)
    assert all(page.rotation == 90 for page in doc)
    # Shown upright: the page's long side runs top to bottom.
    assert doc[0].rect.height > doc[0].rect.width


def _layout(pdf):
    src = pymupdf.open(pdf)
    infos = [pdftools.page_info(p) for p in src]
    frame = pdftools.Frame(400, 225, 10, 10, 10, 30)
    regions = [pdftools.region(i, i.box.x0, i.box.x1, i.items, usable=frame.usable,
                               pix=pdftools.render_gray(src[i.pno])) for i in infos]
    out, placed = pdftools._flow(src, regions, frame, set(), {i.pno: i.box for i in infos})
    return src, out, regions, placed


def test_check_passes_good_output(book_pdf):
    assert pdftools.check(*_layout(book_pdf)) == []


def test_check_catches_a_cut_through_a_line(book_pdf):
    src, out, regions, placed = _layout(book_pdf)
    i = next(i for i, p in enumerate(placed[:-1]) if p.pno == 0 == placed[i + 1].pno)
    nxt = placed[i + 1].clip
    placed[i].clip.y1 = nxt.y0 + 8  # pretend the cut ran through the next line
    problems = pdftools.check(src, out, regions, placed)
    assert any(pr.pno == 0 and "word" in pr.reason for pr in problems)


def test_check_catches_missing_ink(book_pdf):
    src, out, regions, placed = _layout(book_pdf)
    blank = out.new_page(width=400, height=225)
    fig = next(p for p in placed if p.pno == 0 and p.clip.height > 60)
    fig.out_page, fig.target = blank.number, pymupdf.Rect(10, 10, 10 + fig.target.width,
                                                          10 + fig.target.height)
    problems = pdftools.check(src, out, regions, placed)
    assert any(pr.pno == 0 and "ink" in pr.reason for pr in problems)


def test_failed_pages_go_out_cropped(book_pdf, tmp_path, monkeypatch):
    real = pdftools.check
    monkeypatch.setattr(pdftools, "check", lambda *a, **k: [pdftools.Problem(1, "test")]
                        if not a[4:] else real(*a, **k))
    notes = []
    out = pdftools.sideways(book_pdf, tmp_path / "f.pdf", report=notes.append)
    assert notes == ["page 2: test; sending it cropped instead"]
    doc = pymupdf.open(out)
    portrait = [p for p in doc if p.rect.height > p.rect.width]
    assert len(portrait) == 1
