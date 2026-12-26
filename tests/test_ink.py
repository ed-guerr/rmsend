import subprocess

import pymupdf
import pytest

from rmsend import ink
from rmsend.pdftools import ink as ink_amount
from rmsend.pdftools import render_gray

TYP = r"""
#set page(width: 12cm, height: 8cm, margin: 1cm)
#set text(size: 11pt)
Plain black BLACKTEXT words.

#text(fill: luma(100))[Grey GREYTEXT words.]

#text(fill: rgb("#3b82f6"))[Blue BLUETEXT words.]

#box(fill: black, inset: 4pt, text(fill: white)[WHITETEXT on a bar])

#rect(fill: luma(180), width: 3cm, height: 0.6cm)
#line(length: 5cm, stroke: 3pt + rgb("#ff0000"))
"""


@pytest.fixture(scope="module")
def colours_pdf(tmp_path_factory):
    d = tmp_path_factory.mktemp("ink")
    (d / "c.typ").write_text(TYP)
    subprocess.run(["typst", "compile", str(d / "c.typ"), str(d / "c.pdf")], check=True)
    return d / "c.pdf"


def span_colours(pdf) -> dict[str, int]:
    out = {}
    for b in pymupdf.open(pdf)[0].get_text("dict")["blocks"]:
        for line in b.get("lines", []):
            for s in line["spans"]:
                for word in s["text"].split():
                    out[word] = s["color"]
    return out


def test_darker_rules():
    assert ink.darker((0.4, 0.4, 0.4)) == (0, 0, 0)          # grey text → black
    assert ink.darker((0.15, 0.15, 0.15)) == (0, 0, 0)       # near-black → black
    assert ink.darker((0.0, 0.0, 0.0)) is None               # already black
    assert ink.darker((1.0, 1.0, 1.0)) is None               # white on a bar stays
    r, g, b = ink.darker((0.23, 0.51, 0.96))                 # blue: darker, still blue
    assert b > r and b > g and max(r, g, b) < 0.6


def test_dark_changes_only_text(colours_pdf, tmp_path):
    out = tmp_path / "dark.pdf"
    assert ink.enhance(colours_pdf, out, "dark") > 0
    before, after = span_colours(colours_pdf), span_colours(out)
    assert after["GREYTEXT"] == 0 and before["GREYTEXT"] != 0
    assert after["BLACKTEXT"] == 0
    assert after["WHITETEXT"] == before["WHITETEXT"] == 0xFFFFFF
    blue = after["BLUETEXT"]
    assert blue != before["BLUETEXT"] and (blue & 0xFF) > (blue >> 16)
    # Same text, same drawings: the grey box and the red line are untouched.
    a, b = pymupdf.open(colours_pdf)[0], pymupdf.open(out)[0]
    assert a.get_text() == b.get_text()
    assert [(d["fill"], d["color"]) for d in a.get_drawings()] == \
           [(d["fill"], d["color"]) for d in b.get_drawings()]


def test_bold_thickens_and_restores_state(colours_pdf, tmp_path):
    dark, bold = tmp_path / "dark.pdf", tmp_path / "bold.pdf"
    ink.enhance(colours_pdf, dark, "dark")
    ink.enhance(colours_pdf, bold, "bold")
    d, b = pymupdf.open(dark)[0], pymupdf.open(bold)[0]
    assert ink_amount(render_gray(b), b.rect) > 1.05 * ink_amount(render_gray(d), d.rect)
    # Drawings after the text keep their own stroke colour and width.
    assert [(x["color"], x.get("width")) for x in d.get_drawings()] == \
           [(x["color"], x.get("width")) for x in b.get_drawings()]
    assert d.get_text() == b.get_text()


def test_normal_leaves_it_alone(colours_pdf, tmp_path):
    out = tmp_path / "n.pdf"
    assert ink.enhance(colours_pdf, out, "normal") == 0
    assert span_colours(out) == span_colours(colours_pdf)


def test_unknown_mode():
    with pytest.raises(ValueError):
        ink.enhance("x.pdf", "y.pdf", "loud")
