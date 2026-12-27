import numpy as np
import pymupdf
from PIL import Image, ImageDraw

from rmsend import cover, devices, render


def _photo(w, h, spot):
    """Grainy grey picture with one busy, colourful patch at `spot` (x, y fractions)."""
    rng = np.random.default_rng(1)
    a = (rng.normal(120, 8, (h, w, 3))).clip(0, 255).astype(np.uint8)
    im = Image.fromarray(a)
    d = ImageDraw.Draw(im)
    x, y = int(spot[0] * w), int(spot[1] * h)
    for i in range(0, 60, 6):
        d.rectangle((x - 30 + i, y - 30, x - 27 + i, y + 30), fill=(220, 40, 40))
    return im


def test_lead_image_url():
    html = ('<html><head><meta property="og:image" content="/img/lead.jpg">'
            '</head><body><img src="x.png"></body></html>')
    assert cover.lead_image_url(html, "https://site.com/a/b") == "https://site.com/img/lead.jpg"
    assert cover.lead_image_url("<html><head></head></html>", "https://site.com") == ""


def test_smart_crop_keeps_the_interesting_part():
    im = _photo(900, 300, (0.8, 0.5))          # wide, busy patch on the right
    out = cover.smart_crop(im, 1.0)
    assert out.size == (300, 300)
    a = np.asarray(out)
    assert ((a[..., 0] > 200) & (a[..., 1] < 80)).sum() > 200   # the red patch is in
    tall = _photo(300, 900, (0.5, 0.15))       # tall, patch near the top
    out = cover.smart_crop(tall, 1.5)
    a = np.asarray(out)
    assert out.size == (300, 200) and ((a[..., 0] > 200) & (a[..., 1] < 80)).sum() > 200


def test_graphics_are_shown_whole():
    card = Image.new("RGB", (1200, 630), "white")
    ImageDraw.Draw(card).text((50, 300), "A TITLE CARD", fill="black")
    pic = cover.Pic(0, card, cover.classify(card))
    assert pic.kind in ("graphic", "logo")
    out = cover.fit(pic, 0.8)                  # a tall tile: padded, not cut
    assert abs(out.width / out.height - 0.8) < 0.01 and out.width == 1200


def test_justify_fills_the_height():
    aspects = [1.9, 1.5, 0.8, 1.33, 1.9, 1.0, 1.78, 1.5, 1.2]
    rows = cover.justify(aspects, 260, 380)
    assert sorted(i for r in rows for i in r) == list(range(9))
    heights = [(260 - 5 * (len(r) - 1)) / sum(aspects[i] for i in r) for r in rows]
    assert 0.8 < (sum(heights) + 5 * (len(rows) - 1)) / 380 < 1.25


def test_clamp_title():
    t = "A very long headline that goes on and on about something rather important indeed"
    out = cover.clamp_title(t, 120, 8.5, 2)
    assert out.endswith("…") and len(out) < len(t)
    assert cover.clamp_title("Short", 120, 8.5, 2) == "Short"


def _render_cover(tmp_path, kind, n):
    stories = [cover.Story(f"Story number {i} about things", "Source", 5 + i) for i in range(n)]
    pics = [cover.Pic(i, _photo(1200, 630 if i % 3 else 900, (0.3 + 0.1 * (i % 5), 0.4)), "photo")
            for i in range(n)]
    dev = devices.get("move")
    typ = cover.build(kind, "Tech", "#1d5fd1", "Saturday, December 26, 2026", "7 articles · 45 min",
                      stories, pics, tmp_path / "cover", dev)
    f = tmp_path / "cover" / "cover.typ"
    f.write_text(typ)
    doc = render.Doc(title="T", body="Contents", resource_dir=tmp_path, cover_file=f)
    out = render.to_pdf(doc, tmp_path / f"{kind}.pdf", device=dev)
    return pymupdf.open(out)


def test_collage_and_mosaic_render_on_one_page(tmp_path):
    for kind, n in (("collage", 7), ("mosaic", 9)):
        doc = _render_cover(tmp_path, kind, n)
        assert doc.page_count == 2                       # the cover, then the paper
        assert "TECH" in doc[0].get_text() and "Contents" in doc[1].get_text()
        assert len(doc[0].get_images()) >= (5 if kind == "collage" else 9)


def test_masthead_name_and_colour_settings():
    from rmsend import paper
    cat = paper.load_catalog({"editions": {"tech": {"masthead": "Daily Tech", "color": "#123456"}}})
    e = cat.editions["tech"]
    assert e.masthead == "Daily Tech" and e.colour == "#123456" and e.cover == "mosaic"
    assert paper.load_catalog({"editions": {"tech": {"cover": "auto"}}}).editions["tech"].cover == "mosaic"
    import pytest
    with pytest.raises(ValueError, match="colour"):
        paper.load_catalog({"editions": {"tech": {"colour": "blue"}}})


def test_long_masthead_fits(tmp_path):
    stories = [cover.Story(f"Story {i}", "Source", 5) for i in range(6)]
    pics = [cover.Pic(i, _photo(1200, 630, (0.5, 0.5)), "photo") for i in range(6)]
    dev = devices.get("move")
    typ = cover.build("mosaic", "Daily Technology News", "#123456", "Saturday, December 26, 2026",
                      "6 articles · 45 min", stories, pics, tmp_path / "cover", dev)
    f = tmp_path / "cover" / "cover.typ"
    f.write_text(typ)
    out = render.to_pdf(render.Doc(title="T", body="x", resource_dir=tmp_path, cover_file=f),
                        tmp_path / "m.pdf", device=dev)
    page = pymupdf.open(out)[0]
    words = [w for w in page.get_text("words") if w[4] in ("DAILY", "NEWS")]
    assert len(words) == 2 and max(w[2] for w in words) <= page.rect.width
