"""Make pictures in a PDF stand out on a colour e-ink screen (ink = "vivid").

Figures in books are mostly pictures, so the text and lines in them are pixels
that the text outline (ink = "bold") can't reach. Each picture is decoded,
changed and written back:

- colours are made more saturated, with a little more contrast;
- in diagrams and screenshots (mostly white, few colours) dark lines and
  letters are thickened by about as much as "bold" thickens text: each pixel
  takes the darkest colour within a small radius. The radius is set in page
  points, so it is the same on the page whatever the picture's resolution.
  Photos only get the colour change, as thickening would smudge them.

Pictures this can't safely rewrite are left alone: spot colours, palettes,
black-and-white (fax) images, masks, colour-keyed transparency, 16-bit, JPEG
2000 and CMYK JPEGs.
"""

from __future__ import annotations

import io
import math
import zlib

import numpy as np
import pikepdf
import pymupdf
from PIL import Image, ImageEnhance
from pikepdf import Name

THICKEN = 0.2            # at most this many points added around dark strokes
SHARE = 0.2              # ... and at most this share of the typical stroke width
                         # (on each side, so strokes get up to 40% heavier)
DARK = 150               # only colours darker than this (0–255) spread
WEIGHTS = np.array([0.2126, 0.7152, 0.0722], dtype=np.float32)


def scales(src) -> dict[int, float]:
    """Pixels per point for each picture, where it's drawn largest."""
    out: dict[int, float] = {}
    with pymupdf.open(src) as doc:
        for page in doc:
            for info in page.get_image_info(xrefs=True):
                xref, w = info.get("xref", 0), pymupdf.Rect(info["bbox"]).width
                if xref and w > 1:
                    ppp = info["width"] / w
                    out[xref] = min(out.get(xref, ppp), ppp)
    return out


def is_graphic(im: Image.Image) -> bool:
    """A diagram, chart or screenshot rather than a photo: mostly flat areas
    (neighbouring pixels alike), and mostly white or a few colours. Photos
    and grain have few flat areas even when their colours are few."""
    small = im.convert("RGB")
    small.thumbnail((400, 400))
    a = np.asarray(small).astype(np.int16)
    if a.shape[0] < 2 or a.shape[1] < 2:
        return False
    flat = (np.abs(a[:, 1:] - a[:, :-1]).max(axis=2) <= 6).mean()
    if flat < 0.55:
        return False
    px = a.reshape(-1, 3)
    if (px.min(axis=1) > 235).mean() > 0.3:
        return True
    q = (px // 32).astype(np.int32)
    _, counts = np.unique(q[:, 0] * 64 + q[:, 1] * 8 + q[:, 2], return_counts=True)
    return np.sort(counts)[::-1][:16].sum() / len(px) > 0.85


def _spread(a: np.ndarray, lum: np.ndarray, r: int) -> np.ndarray:
    """Each pixel takes the colour of the darkest (dark enough) pixel within r."""
    if r <= 0:
        return a
    h, w = lum.shape
    pa = np.pad(a, ((r, r), (r, r), (0, 0)), mode="edge")
    pl = np.pad(np.where(lum < DARK, lum, 1e9), r, mode="edge")
    best, best_l = a.copy(), lum.copy()
    for dy in range(-r, r + 1):
        for dx in range(-r, r + 1):
            if (dx or dy) and dx * dx + dy * dy <= r * r + r:
                sl = pl[r + dy:r + dy + h, r + dx:r + dx + w]
                m = sl < best_l
                best_l[m] = sl[m]
                best[m] = pa[r + dy:r + dy + h, r + dx:r + dx + w][m]
    return best


def stroke_width(im: Image.Image) -> float:
    """Typical width in pixels of dark lines and letter stems: the median
    length of dark runs along rows (long runs, filled areas, left out)."""
    a = np.asarray(im.convert("L")) < DARK
    if not a.any():
        return 0.0
    pad = np.pad(a, ((0, 0), (1, 1))).astype(np.int8)
    d = np.diff(pad, axis=1)
    starts, ends = np.nonzero(d == 1), np.nonzero(d == -1)
    runs = ends[1] - starts[1]
    runs = runs[runs <= 12]
    return float(np.median(runs)) if len(runs) else 0.0


def thicken(im: Image.Image, radius_px: float) -> Image.Image:
    """Spread dark strokes by radius_px pixels (fractions blend two radii)."""
    if radius_px < 0.15:
        return im
    a = np.asarray(im)
    gray = a.ndim == 2
    rgb = np.stack([a] * 3, axis=-1) if gray else a
    lum = (rgb.astype(np.float32) @ WEIGHTS)
    hi = math.ceil(radius_px)
    frac = radius_px - (hi - 1)
    lo_img = _spread(rgb, lum, hi - 1).astype(np.float32)
    hi_img = _spread(rgb, lum, hi).astype(np.float32)
    out = np.clip(lo_img + (hi_img - lo_img) * frac + 0.5, 0, 255).astype(np.uint8)
    return Image.fromarray(out[..., 0] if gray else out)


def boost(im: Image.Image, ppp: float | None) -> Image.Image:
    graphic = is_graphic(im)
    if im.mode == "RGB":
        im = ImageEnhance.Color(im).enhance(1.5 if graphic else 1.25)
    im = ImageEnhance.Contrast(im).enhance(1.1 if graphic else 1.05)
    if graphic and ppp:
        im = thicken(im, min(THICKEN * ppp, SHARE * stroke_width(im)))
    return im


def _filters(obj) -> list[str]:
    f = obj.get("/Filter")
    if f is None:
        return []
    return [str(x) for x in f] if isinstance(f, pikepdf.Array) else [str(f)]


def _via_mupdf(fdoc, xref: int) -> Image.Image:
    """Decode a CMYK picture the way the page is drawn (MuPDF's colour
    management), since a plain CMYK → RGB formula shifts the colours."""
    pix = pymupdf.Pixmap(fdoc, xref)
    if pix.alpha:
        pix = pymupdf.Pixmap(pix, 0)
    if pix.colorspace is None or pix.colorspace.n != 3:
        pix = pymupdf.Pixmap(pymupdf.csRGB, pix)
    return Image.frombytes("RGB", (pix.width, pix.height), pix.samples)


def rewrite_image(obj: pikepdf.Stream, ppp: float | None, fdoc) -> bool:
    """Boost one picture in place; fdoc is the same file opened in MuPDF."""
    if obj.get("/ImageMask") or "/Decode" in obj or isinstance(obj.get("/Mask"), pikepdf.Array):
        return False
    if int(obj.get("/BitsPerComponent", 0)) != 8:
        return False
    filters = _filters(obj)
    if filters not in ([], ["/FlateDecode"], ["/DCTDecode"]):
        return False
    try:
        img = pikepdf.PdfImage(obj)
        if img.is_separation or img.is_device_n:
            return False
        mode = img.mode
        if mode not in ("RGB", "L", "CMYK", "P") or (mode == "CMYK" and filters == ["/DCTDecode"]):
            return False
        base = str(img.palette[0]) if img.indexed else mode
        if base == "CMYK":
            im = _via_mupdf(fdoc, obj.objgen[0])
        elif base in ("RGB", "L"):
            im = img.as_pil_image()
        else:
            return False
    except Exception:  # anything pikepdf can't decode stays as it is
        return False
    # pikepdf adds the soft mask as alpha; only the colours are rewritten and
    # the mask stays in the PDF as it is.
    if im.mode == "LA":
        im = im.convert("L")
    elif im.mode in ("RGBA", "CMYK", "P", "PA"):
        im = im.convert("RGB")
    if im.mode not in ("RGB", "L") or im.width < 8 or im.height < 8:
        return False
    im = boost(im, ppp)

    if mode != im.mode:   # CMYK and palette pictures come back as plain RGB
        obj.ColorSpace = Name.DeviceRGB
    if filters == ["/DCTDecode"]:
        buf = io.BytesIO()
        im.save(buf, "JPEG", quality=92)
        obj.write(buf.getvalue(), filter=Name.DCTDecode)
    else:
        obj.write(zlib.compress(im.tobytes(), 6), filter=Name.FlateDecode)
    for key in ("/DecodeParms",):
        if key in obj:
            del obj[key]
    obj.BitsPerComponent = 8
    return True


def _images(resources, seen: set):
    """Picture objects reachable from these resources (and forms in them)."""
    try:
        xobjects = resources.XObject
    except (AttributeError, KeyError):
        return
    for _, xo in xobjects.items():
        if not isinstance(xo, pikepdf.Stream) or xo.objgen in seen:
            continue
        seen.add(xo.objgen)
        if xo.get("/Subtype") == Name.Image:
            yield xo
        elif xo.get("/Subtype") == Name.Form:
            yield from _images(xo.get("/Resources", pikepdf.Dictionary()), seen)


def boost_images(pdf: pikepdf.Pdf, src) -> int:
    """Rewrite every picture in pdf (opened from src, unchanged); returns how
    many changed."""
    ppp = scales(src)
    seen: set = set()
    changed = 0
    with pymupdf.open(src) as fdoc:
        for page in pdf.pages:
            for obj in list(_images(page.obj.get("/Resources", pikepdf.Dictionary()), seen)):
                changed += rewrite_image(obj, ppp.get(obj.objgen[0]), fdoc)
    return changed
