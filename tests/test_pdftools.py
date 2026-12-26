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
