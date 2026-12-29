"""Words under a freehand highlighter stroke: only those."""

from types import SimpleNamespace

import pymupdf
from rmscene import scene_items as si

from rmsend import pagemap, rmdoc


def test_only_the_words_under_the_stroke(one_column_pdf):
    pdf = pymupdf.open(one_column_pdf)
    width = pdf[0].rect.width
    w = next(pymupdf.Rect(x[:4]) for x in pdf[0].get_text("words") if x[4] == "MARK7.")
    y = (w.y0 + w.y1) / 2
    pts = [si.Point(*pagemap.pt_to_ink(x, y, width), 0, 0, 0, 0) for x in (w.x0 + 1, w.x1 - 1)]
    line = si.Line(si.PenColor.YELLOW, si.Pen.HIGHLIGHTER_2, pts, 1.0, 0)
    page = rmdoc.Page("p", 0, 0, b"x")
    page._tree = SimpleNamespace(root=SimpleNamespace(children={0: line}))
    assert [t for t, _ in rmdoc.marker_text(page, pdf)] == ["MARK7."]


def test_points_box():
    box = rmdoc.points_box([pymupdf.Point(100, 200), pymupdf.Point(150, 205)])
    assert box == pymupdf.Rect(100, 200, 150, 205)
