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


def test_vivid_rules():
    r, g, b = ink.vivid((0.4, 0.55, 0.8), stroke=False)        # muted blue: stronger
    assert b - r > 0.8 - 0.4
    assert ink.vivid((0.7, 0.7, 0.7), stroke=False) is None    # grey fill stays
    assert ink.vivid((1.0, 1.0, 1.0), stroke=True) is None     # white stays
    assert ink.vivid((0.6, 0.6, 0.6), stroke=True)[0] < 0.4    # grey line darker
    pale = ink.vivid((0.85, 0.9, 1.0), stroke=False)           # pale tint stays pale
    assert pale and max(pale) == pytest.approx(1.0, abs=0.01)


def test_vivid_shapes(colours_pdf, tmp_path):
    out = tmp_path / "v.pdf"
    ink.enhance(colours_pdf, out, "vivid")
    a, b = pymupdf.open(colours_pdf)[0], pymupdf.open(out)[0]
    assert a.get_text() == b.get_text()
    before = [(d["fill"], d["color"]) for d in a.get_drawings()]
    after = [(d["fill"], d["color"]) for d in b.get_drawings()]
    assert len(before) == len(after)
    grey = [k for k, (f, _) in enumerate(before) if f and abs(f[0] - f[1]) < 0.01 and 0.5 < f[0] < 0.9]
    red = [k for k, (_, c) in enumerate(before) if c and c[0] > 0.9 and c[1] < 0.1]
    assert grey and all(after[k] == before[k] for k in grey)   # grey box untouched
    assert red and all(after[k][1][0] < before[k][1][0] for k in red)  # red deeper


def _picture_pdf(tmp_path):
    """A page with a diagram (white, a pastel box, thin dark lines and a
    CMYK copy of it) and a photo-like picture."""
    import io
    import zlib

    import numpy as np
    import pikepdf
    from PIL import Image, ImageDraw

    # 3 pixels a point, like a 216 dpi figure
    im = Image.new("RGB", (1200, 600), "white")
    d = ImageDraw.Draw(im)
    d.rectangle((60, 60, 540, 300), fill=(220, 232, 250), outline=(70, 110, 200), width=6)
    for y in range(360, 570, 30):
        d.line((60, y, 1140, y), fill=(40, 40, 40), width=4)
    rng = np.random.default_rng(1)
    photo = Image.fromarray((rng.random((600, 1200, 3)) * 80 + 90).astype(np.uint8))
    doc = pymupdf.open()
    page = doc.new_page(width=400, height=650)
    for img, y in ((im, 0), (photo, 220)):
        buf = io.BytesIO()
        img.save(buf, "PNG")
        page.insert_image(pymupdf.Rect(0, y, 400, y + 200), stream=buf.getvalue())
    page.insert_text((10, 640), "Caption text", fontsize=10)
    path = tmp_path / "pics.pdf"
    doc.save(path)
    # Add the diagram again as a CMYK picture.
    with pikepdf.open(path, allow_overwriting_input=True) as pdf:
        cmyk = im.convert("CMYK")
        xo = pdf.make_stream(zlib.compress(cmyk.tobytes()), Type=pikepdf.Name.XObject,
                             Subtype=pikepdf.Name.Image, Width=1200, Height=600,
                             ColorSpace=pikepdf.Name.DeviceCMYK, BitsPerComponent=8,
                             Filter=pikepdf.Name.FlateDecode)
        pg = pdf.pages[0]
        pg.Resources.XObject[pikepdf.Name("/Cmyk")] = xo
        pg.contents_add(pdf.make_stream(b"q 400 0 0 200 0 20 cm /Cmyk Do Q"))
        pdf.save(path)
    return path


def _region(pdf, y0, y1):
    import numpy as np
    pg = pymupdf.open(pdf)[0]
    pix = pg.get_pixmap(matrix=pymupdf.Matrix(3, 3), clip=pymupdf.Rect(0, y0, 400, y1))
    return np.frombuffer(pix.samples, np.uint8).reshape(pix.h, pix.w, pix.n)[..., :3].astype(int)


def test_vivid_pictures(tmp_path):
    src = _picture_pdf(tmp_path)
    out = tmp_path / "v.pdf"
    ink.enhance(src, out, "vivid")
    assert pymupdf.open(out)[0].get_text() == pymupdf.open(src)[0].get_text()
    for y in (0, 430):  # the RGB diagram and its CMYK copy
        a, b = _region(src, y, y + 200), _region(out, y, y + 200)
        dark = lambda x: (255 - x.mean(axis=2)).sum()  # noqa: E731
        assert dark(b) > 1.15 * dark(a)                      # lines thicker
        box_a, box_b = a[90:270, 90:510], b[90:270, 90:510]  # pastel box: same hue, stronger
        sat = lambda x: (x.max(axis=2) - x.min(axis=2)).mean()  # noqa: E731
        assert sat(box_b) > sat(box_a)
        assert box_b[..., 2].mean() >= box_b[..., 0].mean()   # still blue
    pa, pb = _region(src, 220, 420), _region(out, 220, 420)  # photo: not thickened
    # (Thickening takes each pixel's darkest neighbour, which on noise would
    # darken nearly every pixel.)
    assert pb.mean() > pa.mean() - 6
