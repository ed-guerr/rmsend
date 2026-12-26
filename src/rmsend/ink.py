"""Make text in a PDF stand out on a colour e-ink screen.

The Move's screen shows colours pastel and greys pale, so small grey or
coloured text loses contrast, and thin fonts (LaTeX's Latin Modern) look faint.
This rewrites the page drawing instructions, so text stays real text (sharp,
searchable, highlightable):

- dark:  text in grey or near-black becomes black; coloured text becomes darker
         and more saturated. Only text: photos, shading and title bars are left
         alone, and so is light text on dark bars.
- bold:  dark, plus a hairline outline around each letter in its own colour
         (2.5% of the font size), which thickens thin fonts.

Each text-drawing instruction gets its colour (and outline) set just before it
and the previous state put back just after, so nothing else on the page changes.
"""

from __future__ import annotations

import colorsys
import math
from dataclasses import dataclass, field, replace
from pathlib import Path

import pikepdf
from pikepdf import Name, Operator

MODES = ("normal", "dark", "bold")
OUTLINE = 0.025          # outline width as a share of the font size (bold)
SHOW = {"Tj", "TJ", "'", '"'}
DEVICE = {"/DeviceGray": 1, "/DeviceRGB": 3, "/DeviceCMYK": 4,
          "/G": 1, "/RGB": 3, "/CMYK": 4}


# ------------------------------------------------------------------- colours


def to_rgb(values: list[float]) -> tuple[float, float, float] | None:
    if len(values) == 1:
        return (values[0],) * 3
    if len(values) == 3:
        return tuple(values)  # type: ignore[return-value]
    if len(values) == 4:
        c, m, y, k = values
        return ((1 - c) * (1 - k), (1 - m) * (1 - k), (1 - y) * (1 - k))
    return None


def darker(rgb: tuple[float, float, float]) -> tuple[float, float, float] | None:
    """The colour to draw text in instead, or None to leave it."""
    r, g, b = (min(1.0, max(0.0, v)) for v in rgb)
    h, s, v = colorsys.rgb_to_hsv(r, g, b)
    lum = 0.2126 * r + 0.7152 * g + 0.0722 * b
    if lum > 0.8:
        return None  # white or very light: text on a dark bar, or a watermark
    if s < 0.2:
        return (0.0, 0.0, 0.0) if (r, g, b) != (0.0, 0.0, 0.0) else None
    s2, v2 = min(1.0, s * 1.3 + 0.1), min(v, 0.62) * 0.85
    out = colorsys.hsv_to_rgb(h, s2, v2)
    return None if all(abs(a - b) < 0.01 for a, b in zip(out, (r, g, b))) else out


# ---------------------------------------------------------------- the state


Instr = tuple[list, Operator]


@dataclass
class State:
    fill: list[Instr] = field(default_factory=list)    # how to set it again
    fill_rgb: tuple[float, float, float] | None = (0.0, 0.0, 0.0)
    fill_space: str = "/DeviceGray"
    fill_n: int | None = 1
    stroke: list[Instr] = field(default_factory=list)
    stroke_space: str = "/DeviceGray"
    stroke_n: int | None = 1
    width: float = 1.0
    render: int = 0
    font_size: float = 0.0
    tm_scale: float = 1.0


def _num(x) -> float:
    return float(x)


def _space_components(name: str, resources) -> int | None:
    """How many numbers a colour in this space has, if it's a plain device or
    ICC space (patterns, spot colours and indexed spaces are left alone)."""
    if name in DEVICE:
        return DEVICE[name]
    try:
        cs = resources.ColorSpace[name]
    except (AttributeError, KeyError, TypeError):
        return None
    if isinstance(cs, pikepdf.Array) and len(cs) == 2 and cs[0] == Name.ICCBased:
        n = cs[1].get("/N")
        return int(n) if n in (1, 3, 4) else None
    if isinstance(cs, Name) and str(cs) in DEVICE:
        return DEVICE[str(cs)]
    return None


def _rgb_op(rgb, stroke=False) -> Instr:
    return [round(v, 3) for v in rgb], Operator("RG" if stroke else "rg")


# ----------------------------------------------------------------- rewriting


def rewrite(instructions, resources, *, darken: bool, outline: bool) -> tuple[list, int]:
    """New instructions for one content stream, and how many text-drawing
    instructions were changed."""
    out: list = []
    st = State()
    stack: list[State] = []
    changed = 0
    for item in instructions:
        if isinstance(item, pikepdf.ContentStreamInlineImage):
            out.append(item)
            continue
        operands, op = item.operands, str(item.operator)
        instr = (list(operands), item.operator)

        if op == "q":
            stack.append(replace(st, fill=list(st.fill), stroke=list(st.stroke)))
        elif op == "Q" and stack:
            st = stack.pop()
        elif op in ("g", "rg", "k"):
            st.fill_space = {"g": "/DeviceGray", "rg": "/DeviceRGB", "k": "/DeviceCMYK"}[op]
            st.fill_n = len(operands)
            st.fill_rgb = to_rgb([_num(x) for x in operands])
            st.fill = [instr]
        elif op in ("G", "RG", "K"):
            st.stroke_space = {"G": "/DeviceGray", "RG": "/DeviceRGB", "K": "/DeviceCMYK"}[op]
            st.stroke_n = len(operands)
            st.stroke = [instr]
        elif op == "cs":
            st.fill_space = str(operands[0])
            st.fill_n = _space_components(st.fill_space, resources)
            st.fill_rgb = (0.0, 0.0, 0.0) if st.fill_n else None
            st.fill = [instr]
        elif op == "CS":
            st.stroke_space = str(operands[0])
            st.stroke_n = _space_components(st.stroke_space, resources)
            st.stroke = [instr]
        elif op in ("sc", "scn"):
            nums = [x for x in operands if not isinstance(x, Name)]
            st.fill_rgb = (to_rgb([_num(x) for x in nums])
                           if st.fill_n and len(nums) == st.fill_n else None)
            st.fill = [i for i in st.fill if str(i[1]) == "cs"] + [instr]
        elif op in ("SC", "SCN"):
            st.stroke = [i for i in st.stroke if str(i[1]) == "CS"] + [instr]
        elif op == "w":
            st.width = _num(operands[0])
        elif op == "Tr":
            st.render = int(operands[0])
        elif op == "Tf":
            st.font_size = abs(_num(operands[1]))
        elif op == "Tm":
            a, b, c, d = (_num(x) for x in operands[:4])
            st.tm_scale = math.sqrt(abs(a * d - b * c)) or 1.0
        elif op == "BT":
            st.tm_scale = 1.0

        if op not in SHOW or st.render in (3, 7) or st.render >= 4:
            out.append(item)
            continue

        new_fill = darker(st.fill_rgb) if darken and st.fill_rgb is not None else None
        stroke_it = outline and st.font_size > 0
        if new_fill is None and not stroke_it:
            out.append(item)
            continue
        colour = new_fill or st.fill_rgb
        before: list[Instr] = []
        after: list[Instr] = []
        if new_fill is not None:
            before.append(_rgb_op(new_fill))
            after += st.fill or [([0], Operator("g"))]
        if stroke_it and colour is not None:
            before += [_rgb_op(colour, stroke=True),
                       ([round(OUTLINE * st.font_size * st.tm_scale, 4)], Operator("w")),
                       ([2], Operator("Tr"))]
            after += (st.stroke or [([0], Operator("G"))]) + [
                ([st.width], Operator("w")), ([st.render], Operator("Tr"))]
        out += [pikepdf.ContentStreamInstruction(o, p) for o, p in before]
        out.append(item)
        out += [pikepdf.ContentStreamInstruction(o, p) for o, p in after]
        changed += 1
    return out, changed


def _forms(resources):
    try:
        xobjects = resources.XObject
    except (AttributeError, KeyError):
        return
    for _, xo in xobjects.items():
        if isinstance(xo, pikepdf.Stream) and xo.get("/Subtype") == Name.Form:
            yield xo


def enhance(src: Path, out: Path, mode: str = "dark") -> int:
    """Write a copy of src with text made to stand out (see MODES); returns how
    many text-drawing instructions changed."""
    if mode not in MODES:
        raise ValueError(f"ink must be one of {', '.join(MODES)}")
    return rewrite_pdf(src, out, darken=mode != "normal", outline=mode == "bold")


def rewrite_pdf(src: Path, out: Path, *, darken: bool, outline: bool) -> int:
    """darken: recolour grey and coloured text; outline: thicken letters. The
    outline can be added in a second pass (after layout) without darkening
    twice."""
    changed = 0
    with pikepdf.open(src) as pdf:
        if darken or outline:
            done: set = set()
            for page in pdf.pages:
                res = page.obj.get("/Resources", pikepdf.Dictionary())
                new, n = rewrite(pikepdf.parse_content_stream(page), res,
                                 darken=darken, outline=outline)
                if n:
                    page.obj.Contents = pdf.make_stream(pikepdf.unparse_content_stream(new))
                    changed += n
                todo = list(_forms(res))
                while todo:
                    form = todo.pop()
                    key = form.objgen
                    if key in done:
                        continue
                    done.add(key)
                    fres = form.get("/Resources", res)
                    new, n = rewrite(pikepdf.parse_content_stream(form), fres,
                                     darken=darken, outline=outline)
                    if n:
                        form.write(pikepdf.unparse_content_stream(new))
                        changed += n
                    todo += list(_forms(fres))
        pdf.save(out)
    return changed
