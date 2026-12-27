"""Paper covers: a coloured masthead and the articles' lead pictures.

Two layouts:
- collage (daily papers): masthead, the lead story's picture and headline,
  then the other stories in rows of two pictures with their headlines;
- mosaic (papers read in sittings, like the monthly): every picture edge to
  edge, with the masthead as a band across them.

Pictures keep close to their own shape: each row is as tall as its pictures
need to fill the width side by side, so little is cut off. What must be cut is
taken from the busy part of the picture (edges, colour, skin), and diagrams,
logos and text cards are shown whole on their own background instead.
"""

from __future__ import annotations

import io
import math
from dataclasses import dataclass
from pathlib import Path
from urllib.parse import urljoin

import numpy as np
from PIL import Image, ImageOps

from .figures import is_graphic

MM = 72 / 25.4             # points in a millimetre
PX_PER_PT = 264 / 72       # the Move's 264 ppi; plenty for the Pro too
SANS = '("Avenir Next", "Helvetica Neue", "DejaVu Sans")'
# Dark enough to stay strong on the colour e-ink screen.
COLOURS = {"tech": "#1d5fd1", "world": "#1f7a4d", "india": "#d4570f", "mexico": "#b3202a",
           "monthly": "#e0621a", "weekend": "#6b3fb0"}
PALETTE = ["#1d5fd1", "#1f7a4d", "#b3202a", "#6b3fb0", "#0e7c86", "#e0621a"]
MAX_BYTES = 15_000_000
GAP = 5.0                  # points between pictures


def colour_for(edition_id: str, chosen: str = "") -> str:
    if chosen:
        return chosen
    first = edition_id.split("+")[0]
    return COLOURS.get(first) or PALETTE[sum(map(ord, first)) % len(PALETTE)]


# ------------------------------------------------------------------ pictures


def lead_image_url(html: str, base: str) -> str:
    """The picture a page offers for link previews (og:image, twitter:image)."""
    from bs4 import BeautifulSoup
    end = html.lower().find("</head>")
    soup = BeautifulSoup(html[:end] if end > 0 else html[:300_000], "html.parser")
    for attrs in ({"property": "og:image"}, {"name": "og:image"}, {"name": "twitter:image"},
                  {"property": "twitter:image"}, {"property": "og:image:url"}):
        tag = soup.find("meta", attrs=attrs)
        if tag and (tag.get("content") or "").strip():
            url = urljoin(base, tag["content"].strip())
            if url.startswith(("http://", "https://")):
                return url
    return ""


@dataclass
class Pic:
    index: int             # which article
    image: Image.Image
    kind: str              # photo | graphic | logo

    @property
    def aspect(self) -> float:
        return self.image.width / self.image.height


def classify(im: Image.Image) -> str:
    small = im.convert("RGB")
    small.thumbnail((300, 300))
    a = np.asarray(small).astype(np.int16)
    white = (a.min(axis=2) > 235).mean()
    if a.std() < 12 or (is_graphic(small) and white > 0.5):
        return "logo"
    return "graphic" if is_graphic(small) else "photo"


def load_picture(data: bytes) -> Image.Image | None:
    try:
        im = Image.open(io.BytesIO(data))
        im = ImageOps.exif_transpose(im)
        if im.mode in ("RGBA", "LA", "P"):
            im = im.convert("RGBA")
            back = Image.new("RGB", im.size, "white")
            back.paste(im, mask=im.getchannel("A"))
            im = back
        im = im.convert("RGB")
    except Exception:  # noqa: BLE001 - any undecodable picture is just left out
        return None
    if min(im.size) < 200 or not 0.4 <= im.width / im.height <= 3.5:
        return None
    im.thumbnail((1600, 1600))
    return im


def fetch_pictures(urls: list[str], session, report=print) -> list[Pic]:
    pics = []
    for i, url in enumerate(urls):
        if not url:
            continue
        try:
            r = session.get(url, timeout=20)
            r.raise_for_status()
            data = r.content
        except Exception as exc:  # noqa: BLE001 - a missing picture leaves a gap, not an error
            report(f"  cover: no picture for article {i + 1} ({type(exc).__name__})")
            continue
        im = load_picture(data[:MAX_BYTES]) if len(data) <= MAX_BYTES else None
        if im is not None:
            pics.append(Pic(i, im, classify(im)))
    return pics


# ------------------------------------------------------------------ cropping


def energy(im: Image.Image) -> np.ndarray:
    """Where the interest is: edges, colour and skin tones, at low resolution."""
    small = im.convert("RGB")
    small.thumbnail((200, 200))
    a = np.asarray(small).astype(np.float32) / 255
    g = a @ np.array([0.299, 0.587, 0.114], dtype=np.float32)
    edges = np.zeros_like(g)
    edges[:, 1:] += np.abs(np.diff(g, axis=1))
    edges[1:, :] += np.abs(np.diff(g, axis=0))
    hi, lo = a.max(axis=2), a.min(axis=2)
    sat = np.where(hi > 0.05, (hi - lo) / np.maximum(hi, 1e-6), 0)
    r, gg, b = a[..., 0], a[..., 1], a[..., 2]
    skin = (r > 0.37) & (gg > 0.16) & (b > 0.08) & (r > gg) & (r > b) & (r - np.minimum(gg, b) > 0.06)
    return edges * 4 + sat * 0.35 + skin * 1.2


def _best_window(profile: np.ndarray, win: int) -> int:
    n = len(profile)
    if win >= n:
        return 0
    c = np.concatenate([[0.0], np.cumsum(profile)])
    sums = c[win:] - c[:-win]
    pos = np.arange(len(sums))
    mid = (len(sums) - 1) / 2
    sums = sums * (1 - 0.15 * np.abs(pos - mid) / max(mid, 1))  # slight pull to the centre
    return int(np.argmax(sums))


def smart_crop(im: Image.Image, aspect: float) -> Image.Image:
    """The window of the given shape holding the most of the picture's interest."""
    w, h = im.size
    if abs(w / h - aspect) / aspect < 0.02:
        return im
    e = energy(im)
    k = e.shape[1] / w
    if w / h > aspect:          # too wide: slide across
        cw = round(h * aspect)
        x = round(_best_window(e.sum(axis=0), max(1, round(cw * k))) / k)
        x = min(max(x, 0), w - cw)
        return im.crop((x, 0, x + cw, h))
    ch = round(w / aspect)      # too tall: slide down, favouring the top (heads, headlines)
    rows = e.sum(axis=1) * np.linspace(1.4, 0.7, e.shape[0])
    y = round(_best_window(rows, max(1, round(ch * k))) / k)
    y = min(max(y, 0), h - ch)
    return im.crop((0, y, w, y + ch))


def pad_to(im: Image.Image, aspect: float) -> Image.Image:
    """The whole picture on a background of its own edge colour."""
    a = np.asarray(im.convert("RGB"))
    edge = np.concatenate([a[0], a[-1], a[:, 0], a[:, -1]])
    colour = tuple(int(v) for v in np.median(edge, axis=0))
    w, h = im.size
    if w / h > aspect:
        size = (w, round(w / aspect))
    else:
        size = (round(h * aspect), h)
    back = Image.new("RGB", size, colour)
    back.paste(im, ((size[0] - w) // 2, (size[1] - h) // 2))
    return back


def fit(pic: Pic, aspect: float) -> Image.Image:
    off = abs(pic.aspect - aspect) / aspect
    if pic.kind != "photo" and off > 0.12:
        return pad_to(pic.image, aspect)
    return smart_crop(pic.image, aspect)


def save_tile(pic: Pic, w_pt: float, h_pt: float, folder: Path, name: str) -> Path:
    im = fit(pic, w_pt / h_pt)
    target = (max(1, round(w_pt * PX_PER_PT)), max(1, round(h_pt * PX_PER_PT)))
    if im.width > target[0]:
        im = im.resize(target, Image.LANCZOS)
    folder.mkdir(parents=True, exist_ok=True)
    path = folder / f"{name}.jpg"
    im.save(path, quality=85)
    return path.resolve()


# ------------------------------------------------------------------ layouts


@dataclass
class Story:
    title: str
    source: str
    minutes: int


def _str(s: str) -> str:
    return '"' + s.replace("\\", "\\\\").replace('"', '\\"').replace("\n", " ") + '"'


def clamp_title(title: str, width_pt: float, size_pt: float, lines: int) -> str:
    """Cut a title to about `lines` lines at this width, at a word."""
    per_line = width_pt / (size_pt * 0.5)
    limit = int(per_line * lines * 0.9)
    if len(title) <= limit:
        return title
    cut = title[:limit].rsplit(" ", 1)[0].rstrip(",;:–—-")
    return cut + "…"


def _lines(title: str, width_pt: float, size_pt: float) -> int:
    return max(1, math.ceil(len(title) / (width_pt / (size_pt * 0.5))))


def _source(s: Story) -> str:
    return _str(f"{s.source.upper()} · {s.minutes} min")


def masthead(name: str, colour: str, left: str, right: str, width: float, height: float,
             radius: float = 2) -> str:
    """The coloured band: the name as large as fits (up to 34pt), the date and
    what's inside along the bottom."""
    big = f'weight: "bold", tracking: 0.8pt, top-edge: "cap-height", bottom-edge: "baseline"'
    return f"""block(width: {width}pt, height: {height}pt, fill: rgb("{colour}"), radius: {radius}pt,
  inset: (x: 9pt, y: 7pt), {{
  set text(fill: white, font: {SANS})
  place(top + left, layout(room => {{
    let w = measure(text(size: 34pt, {big}, {_str(name.upper())})).width
    text(size: calc.min(34pt, 34pt * (room.width / w) * 0.98), {big}, {_str(name.upper())})
  }}))
  place(bottom + left, text(size: 8.5pt, weight: "medium", {_str(left)}))
  place(bottom + right, text(size: 8.5pt, weight: "bold", {_str(right)}))
}})"""


def _picture(path: Path, w: float, h: float) -> str:
    return f'box(width: {w:.2f}pt, height: {h:.2f}pt, clip: true, image({_str(str(path))}, width: 100%, height: 100%, fit: "cover"))'


def collage(name: str, colour: str, left: str, right: str, stories: list[Story],
            pics: list[Pic], folder: Path, page_w: float, page_h: float,
            margin: tuple[float, float, float]) -> str:
    """Masthead, lead story with its picture, then rows of two; headlines
    without a picture listed below. Without pictures: a cover of headlines."""
    mx, mt, mb = margin
    W, H = page_w - 2 * mx, page_h - mt - mb
    by_index = {p.index: p for p in pics if p.kind != "logo"}
    out = [masthead(name, colour, left, right, W, 58), "v(8pt)"]
    used_h = 58 + 8
    shown: set[int] = set()

    order = sorted(by_index, key=lambda i: (by_index[i].kind != "photo", i))
    lead_i = order[0] if order else None
    s = stories[lead_i if lead_i is not None else 0]
    size = 18 if lead_i is None else (13.5 if _lines(s.title, W, 13.5) <= 2 else 12)
    title = clamp_title(s.title, W, size, 3)
    title_h = 7 + _lines(title, W, size) * size * 1.3 + 3 + 9
    caption_h = 3 + 2 * 8.5 * 1.38 + 9

    # Rows of two first: the lead picture takes the room they leave.
    pairs, rest = [], [i for i in sorted(by_index) if i != lead_i]
    while len(rest) >= 2:
        pa, pb = by_index[rest[0]], by_index[rest[1]]
        wa, wb = (min(max(p.aspect, 0.8), 2.0) for p in (pa, pb))
        h = min(max((W - GAP) / (wa + wb), 46), 60)
        w1 = (W - GAP) * wa / (wa + wb)
        pairs.append(((pa, w1), (pb, W - GAP - w1), h))
        rest = rest[2:]
    lead_h = 0.0
    while True:
        rows_h = sum(8 + h + caption_h for *_, h in pairs)
        room = H - used_h - title_h - rows_h - 8
        if lead_i is None:
            break
        aspect = min(max(by_index[lead_i].aspect, 1.3), 2.2)
        lead_h = min(W / aspect, H * 0.36, room)
        if lead_h >= 70 or not pairs:
            break
        pairs.pop()
    if lead_i is not None and lead_h < 60:
        lead_i, size = None, 18
        title = clamp_title(stories[0].title, W, size, 3)
    if lead_i is not None:
        out.append(f"block(above: 0pt, {_picture(save_tile(by_index[lead_i], W, lead_h, folder, 'lead'), W, lead_h)})")
        used_h += lead_h
    s = stories[lead_i if lead_i is not None else 0]
    out.append(f'block(above: 7pt, below: 2pt, text(size: {size}pt, weight: "bold", hyphenate: false, {_str(title)}))')
    out.append(f"block(above: 3pt, text(font: {SANS}, size: 7pt, fill: luma(70), {_source(s)}))")
    used_h += title_h
    shown.add(lead_i if lead_i is not None else 0)

    for (pa, w1), (pb, w2), h in (pairs if lead_i is not None else []):
        shown.update((pa.index, pb.index))
        used_h += 8 + h + caption_h
        cells = []
        for p, w in ((pa, w1), (pb, w2)):
            st = stories[p.index]
            cells.append(f"""box(width: {w:.2f}pt, {{
  {_picture(save_tile(p, w, h, folder, f"t{p.index}"), w, h)}
  block(above: 3pt, below: 0pt, height: {2 * 8.5 * 1.38:.1f}pt, clip: true, text(size: 8.5pt, weight: "bold", hyphenate: false, {_str(clamp_title(st.title, w, 8.5, 2))}))
  block(above: 1pt, text(font: {SANS}, size: 6.5pt, fill: luma(70), {_source(st)}))
}})""")
        out.append(f"block(above: 8pt, below: 0pt, grid(columns: 2, column-gutter: {GAP}pt, {', '.join(cells)}))")

    others = [i for i in range(len(stories)) if i not in shown]
    tail = "none"
    if others:
        size = 10.5 if lead_i is not None else 12
        items = ", ".join(f"({_str(clamp_title(stories[i].title, W, size, 2))}, {_source(stories[i])})"
                          for i in others)
        # Typst measures each headline and stops at the last one that fits.
        tail = f"""layout(room => {{
    let left = room.height - 12pt
    let shown = ()
    for (t, src) in ({items},) {{
      let it = block(above: 0pt, below: 0pt, width: room.width, {{
        block(above: 0pt, below: 1.5pt, text(size: {size}pt, weight: "bold", hyphenate: false, t))
        block(above: 0pt, below: 6pt, text(font: {SANS}, size: 6.5pt, fill: luma(70), src))
      }})
      let h = measure(it).height
      if h > left {{ break }}
      left -= h
      shown.push(it)
    }}
    if shown.len() > 0 {{
      block(above: 10pt, below: 6pt, line(length: 100%, stroke: 0.8pt + rgb("{colour}")))
      for it in shown {{ it }}
    }}
  }})"""

    top = "{\n    " + "\n    ".join(out) + "\n  }"
    cells = f"{top},\n  {tail}"
    return f"""#page(margin: (x: {mx:.2f}pt, top: {mt:.2f}pt, bottom: {mb:.2f}pt))[
#set par(leading: 0.42em, spacing: 0pt)
#block(height: {H:.2f}pt, clip: true, breakable: false, grid(columns: 1fr,
  rows: (auto, 1fr),
  {cells}
))
]
"""


def justify(aspects: list[float], width: float, height: float, gap: float = GAP) -> list[list[int]]:
    """Split pictures (in order) into rows that, each filling the width at its
    pictures' own shapes, come closest to the height together."""
    n = len(aspects)
    best, best_err = [list(range(n))], float("inf")
    for r in range(1, n + 1):
        rows = _partition(aspects, r)
        total = sum((width - gap * (len(row) - 1)) / sum(aspects[i] for i in row) for row in rows)
        total += gap * (len(rows) - 1)
        err = abs(math.log(total / height))
        if err < best_err:
            best, best_err = rows, err
    return best


def _partition(aspects: list[float], r: int) -> list[list[int]]:
    """Consecutive groups with sums of aspects as even as possible (r groups)."""
    n = len(aspects)
    pre = [0.0]
    for a in aspects:
        pre.append(pre[-1] + a)
    target = pre[-1] / r
    inf = float("inf")
    cost = [[inf] * (r + 1) for _ in range(n + 1)]
    back = [[0] * (r + 1) for _ in range(n + 1)]
    cost[0][0] = 0.0
    for i in range(1, n + 1):
        for k in range(1, min(r, i) + 1):
            for j in range(k - 1, i):
                c = cost[j][k - 1] + (pre[i] - pre[j] - target) ** 2
                if c < cost[i][k]:
                    cost[i][k], back[i][k] = c, j
    rows, i = [], n
    for k in range(r, 0, -1):
        j = back[i][k]
        rows.append(list(range(j, i)))
        i = j
    return rows[::-1]


def mosaic(name: str, colour: str, left: str, right: str, pics: list[Pic], folder: Path,
           page_w: float, page_h: float, bottom: float) -> str:
    """Every picture edge to edge, the masthead as a band a third of the way down."""
    usable = [p for p in pics if p.kind != "logo"]
    if len(usable) < 4:
        usable = pics
    usable = usable[:9]      # the first stories' pictures: more would make tiny tiles
    aspects = [min(max(p.aspect, 0.75), 2.2) for p in usable]
    n = len(usable)
    if n <= 7:
        # A daily: the lead story's picture alone on top, then pairs.
        rows = ([[0]] if n % 2 else []) + [[i, i + 1] for i in range(n % 2, n - 1, 2)]
    else:
        rows = justify(aspects, page_w, page_h - bottom - 80)
    natural = [(page_w - GAP * (len(r) - 1)) / sum(aspects[i] for i in r) for r in rows]
    room = page_h - bottom - GAP * len(rows)
    # The band takes up the slack (within reason) so pictures keep their shape.
    band = min(max(room - sum(natural), 62.0), 84.0)
    scale = (room - band) / sum(natural)
    heights = [h * scale for h in natural]
    band_after = max(0, round(len(rows) / 3) - 1) if len(rows) > 1 else -1
    out = []
    if band_after < 0:
        out.append(masthead(name, colour, left, right, page_w, band, 0))
    for n, (row, h) in enumerate(zip(rows, heights)):
        widths = [(page_w - GAP * (len(row) - 1)) * aspects[i] / sum(aspects[j] for j in row)
                  for i in row]
        cells = [_picture(save_tile(usable[i], w, h, folder, f"m{usable[i].index}"), w, h)
                 for i, w in zip(row, widths)]
        out.append(f"grid(columns: {len(row)}, column-gutter: {GAP}pt, {', '.join(cells)})")
        if n == band_after:
            out.append(masthead(name, colour, left, right, page_w, band, 0))
    body = f"\n  v({GAP}pt)\n  ".join(out)
    return f"""#page(margin: (x: 0pt, top: 0pt, bottom: {bottom:.2f}pt))[
#set par(spacing: 0pt)
#block(height: {page_h - bottom:.2f}pt, clip: true, breakable: false, {{
  {body}
}})
]
"""


def build(kind: str, name: str, colour: str, left: str, right: str, stories: list[Story],
          pics: list[Pic], folder: Path, device) -> str:
    """Typst for the cover page. kind: collage or mosaic (mosaic needs at
    least three pictures, else it's a collage)."""
    page_w, page_h = device.width_mm * MM, device.height_mm * MM
    bottom = device.margin_bottom_mm * MM + 3
    if kind == "mosaic" and len(pics) >= 3:
        return mosaic(name, colour, left, right, pics, folder, page_w, page_h, bottom)
    return collage(name, colour, left, right, stories, pics, folder, page_w, page_h,
                   (device.margin_x_mm * MM, device.margin_top_mm * MM, bottom))
