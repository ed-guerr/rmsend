"""The page map: device ink against PDF points, and embedded layouts."""

from types import SimpleNamespace

import pymupdf
import pytest

from rmsend import forms, pagemap, redpen


def test_ink_and_pdf_points_round_trip():
    w = 300.0
    for x, y in ((0, 0), (150, 200), (299.5, 10)):
        ix, iy = pagemap.pt_to_ink(x, y, w)
        assert pagemap.ink_to_pt(ix, iy, w) == (pytest.approx(x), pytest.approx(y))
    # The ink origin is the page's horizontal centre.
    assert pagemap.pt_to_ink(w / 2, 0, w) == (0, 0)


def test_line_box_in_mm():
    w = 100 / pagemap.MM_PER_PT     # a 100 mm wide page
    pts = [SimpleNamespace(x=x, y=y) for x, y in
           (pagemap.pt_to_ink(10 / pagemap.MM_PER_PT, 20 / pagemap.MM_PER_PT, w),
            pagemap.pt_to_ink(30 / pagemap.MM_PER_PT, 25 / pagemap.MM_PER_PT, w))]
    box = pagemap.line_box_mm(SimpleNamespace(points=pts), w)
    assert [round(v, 6) for v in box] == [10, 20, 30, 25]
    assert pagemap.page_width_pt({"page": {"width": 100}}) == w


def test_embedded_layouts_keep_their_names(tmp_path):
    # Documents already on the device were made with these exact names.
    assert (forms.SUBJECT, forms.EMBED_NAME) == ("rmsend-form", "rmsend-form.json")
    assert (redpen.SUBJECT, redpen.EMBED_NAME) == ("rmsend-edit", "rmsend-edit.json")
    pdf = pymupdf.open()
    pdf.new_page()
    pagemap.embed(pdf, "edit", {"a": 1}, "Edit - x")
    pdf.save(tmp_path / "x.pdf")
    with pymupdf.open(tmp_path / "x.pdf") as back:
        assert pagemap.kind_of(back) == "edit"
        assert pagemap.read(back, "edit") == {"a": 1}
        assert pagemap.read(back, "form") is None
        assert back.metadata["title"] == "Edit - x"
    plain = pymupdf.open()
    plain.set_metadata({"subject": "rmsend-paper:2026-12-30-Tech Paper"})
    assert pagemap.kind_of(plain) == "paper"
    plain.set_metadata({"subject": "https://example.com/a"})
    assert pagemap.kind_of(plain) is None
