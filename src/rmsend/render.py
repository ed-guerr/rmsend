"""Markdown → PDF (pandoc + Typst, sized for the Move) or EPUB (pandoc)."""

from __future__ import annotations

import json
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass, field
from pathlib import Path
from urllib.parse import unquote, urlparse

from .devices import DEVICES, Device

TEMPLATE = Path(__file__).parent / "templates" / "page.typ"
# Image types Typst renders directly; anything else is converted to PNG first.
TYPST_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp"}
EPUB_IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg"}

EPUB_CSS = """\
body { font-family: serif; line-height: 1.45; }
h1.title { font-size: 1.5em; margin-bottom: 0.2em; }
div.byline { font-size: 0.85em; color: #555; margin-top: 0; }
pre, code { font-family: monospace; font-size: 0.85em; }
pre { white-space: pre-wrap; background: #f2f2f2; padding: 0.4em; }
blockquote { border-left: 3px solid #aaa; margin-left: 0; padding-left: 0.8em; }
img { max-width: 100%; }
"""


class RenderError(RuntimeError):
    pass


@dataclass
class Doc:
    title: str
    body: str
    resource_dir: Path  # what relative image paths in body are relative to
    authors: list[str] = field(default_factory=list)
    source: str = ""
    published: str = ""
    subject: str = ""  # PDF metadata only (rmsend pull's key); defaults to source
    cover_file: Path | None = None  # a Typst page put before everything (paper covers)

    @property
    def byline(self) -> str:
        host = urlparse(self.source).netloc.removeprefix("www.") if self.source else ""
        return " · ".join(p for p in (host, self.published) if p)


def require(tool: str) -> str:
    path = shutil.which(tool)
    if not path:
        from .system import install_hint
        raise RenderError(f"{tool} is not installed ({install_hint(tool)})")
    return path


def _run(cmd: list[str], what: str) -> None:
    proc = subprocess.run(cmd, capture_output=True, text=True)
    if proc.returncode != 0:
        raise RenderError(f"{what} failed:\n{(proc.stderr or proc.stdout).strip()}")


def _typst_text(value: str) -> str:
    """Escape plain text for Typst markup."""
    return re.sub(r'([\\#*_$@<>\[\]`~"=/+-])', r"\\\1", value)


def _typst_str(value: str) -> str:
    return value.replace("\\", "\\\\").replace('"', '\\"')


def _to_png(src: Path, tmp: Path) -> Path | None:
    from PIL import Image  # imported lazily: only needed for odd formats

    target = tmp / f"img-{len(list(tmp.iterdir()))}.png"
    try:
        with Image.open(src) as im:
            im.save(target)
    except Exception as exc:  # Pillow raises many types for unreadable images
        print(f"  ! image dropped ({exc}): {src.name}", file=sys.stderr)
        return None
    return target


MD_FORMAT = "markdown+mark-yaml_metadata_block-citations"


def _label(alt: list) -> list:
    return [{"t": "Str", "c": "["}, *(alt or [{"t": "Str", "c": "image"}]), {"t": "Str", "c": "]"}]


def prepare_images(ast: dict, base: Path, tmp: Path, *, allowed: set[str],
                   keep_remote: bool, drop_all: bool = False) -> dict:
    """Point every Image in a pandoc AST at a local file the renderer can read.

    Remote images (downloads that failed) become links, missing files become
    an italic [alt] placeholder, and formats the renderer cannot read are
    converted to PNG in `tmp`.
    """
    def fallback(attr, alt, src):
        if src.startswith(("http://", "https://")):
            return {"t": "Link", "c": [attr, _label(alt), [src, ""]]}
        return {"t": "Emph", "c": _label(alt)}

    def fix(node: dict) -> dict:
        attr, alt, (src, title) = node["c"]
        if drop_all:
            return fallback(attr, alt, src)
        if src.startswith(("http://", "https://", "data:")):
            return node if keep_remote and not src.startswith("data:") else fallback(attr, alt, src)
        path = Path(unquote(src))
        path = path if path.is_absolute() else (base / path)
        if not path.is_file():
            return fallback(attr, alt, src)
        if path.suffix.lower() not in allowed:
            converted = _to_png(path, tmp)
            if converted is None:
                return fallback(attr, alt, src)
            path = converted
        return {"t": "Image", "c": [attr, alt, [str(path.resolve()), title]]}

    def walk(value):
        if isinstance(value, list):
            return [walk(v) for v in value]
        if isinstance(value, dict):
            if value.get("t") == "Image":
                return fix(value)
            return {k: walk(v) for k, v in value.items()}
        return value

    return walk(ast)


def _parse(pandoc: str, markdown: str, tmp: Path) -> dict:
    src = tmp / "in.md"
    src.write_text(markdown, encoding="utf-8")
    proc = subprocess.run([pandoc, str(src), "-f", MD_FORMAT, "-t", "json"],
                          capture_output=True, text=True)
    if proc.returncode != 0:
        raise RenderError(f"pandoc failed:\n{proc.stderr.strip()}")
    return json.loads(proc.stdout)


def _write_ast(ast: dict, tmp: Path) -> Path:
    path = tmp / "doc.json"
    path.write_text(json.dumps(ast), encoding="utf-8")
    return path


def _metadata_file(doc: Doc, tmp: Path) -> Path:
    meta = {"title": doc.title or "Untitled"}
    if doc.authors:
        meta["author"] = doc.authors
    if doc.published:
        meta["date"] = doc.published
    path = tmp / "meta.json"
    path.write_text(json.dumps(meta, ensure_ascii=False), encoding="utf-8")
    return path


def _auto_table_columns(typ: Path) -> None:
    """pandoc fixes table columns at percentages, so wide cells (equations,
    long words) spill into their neighbours on a narrow page. Auto columns
    share the width by content, and the template shrinks what still won't fit."""
    text = typ.read_text(encoding="utf-8")
    fixed = re.sub(r"columns: \(((?:\d+(?:\.\d+)?%,?\s*)+)\)",
                   lambda m: "columns: (" + ", ".join(["auto"] * m[1].count("%")) + ")", text)
    if fixed != text:
        typ.write_text(fixed, encoding="utf-8")


DESCENT = 0.3  # deepest descender of the text fonts, as a share of the font size


def _page_vars(device: Device, notes_margin: bool) -> list[str]:
    right = device.notes_margin_mm if notes_margin else device.margin_x_mm
    values = {
        "page-width": f"{device.width_mm}mm", "page-height": f"{device.height_mm}mm",
        "margin-left": f"{device.margin_x_mm}mm", "margin-right": f"{right}mm",
        "margin-top": f"{device.margin_top_mm}mm",
        # Typst ends the text area at the last line's baseline, so descenders
        # (g, p, y) hang below the margin: leave room for them above the strip
        # the device draws its page label in, whatever the font.
        "margin-bottom": f"{device.margin_bottom_mm}mm + {round(device.font_pt * DESCENT, 2)}pt",
        "font-size": f"{device.font_pt}pt",
    }
    return [arg for k, v in values.items() for arg in ("-V", f"{k}={v}")]


def _tag_pdf(path: Path, doc: Doc) -> None:
    """Record the source URL in the PDF so `rmsend pull` can find the note."""
    import pymupdf

    with pymupdf.open(path) as pdf:
        meta = dict(pdf.metadata or {})
        meta.update({"subject": doc.subject or doc.source, "creator": "rmsend"})
        pdf.set_metadata(meta)
        pdf.saveIncr()


def to_pdf(doc: Doc, out: Path, *, notes_margin: bool = False,
           device: Device = DEVICES["move"]) -> Path:
    pandoc, typst = require("pandoc"), require("typst")
    with tempfile.TemporaryDirectory(prefix="rmsend-") as t:
        tmp = Path(t)
        (tmp / "img").mkdir()
        parsed = _parse(pandoc, doc.body, tmp)
        meta = _metadata_file(doc, tmp)
        out.parent.mkdir(parents=True, exist_ok=True)
        for attempt in ("images", "no-images"):
            ast = prepare_images(parsed, doc.resource_dir, tmp / "img",
                                 allowed=TYPST_IMAGE_EXTS, keep_remote=False,
                                 drop_all=attempt == "no-images")
            src_typ = tmp / "doc.typ"
            cmd = [pandoc, str(_write_ast(ast, tmp)), "-f", "json", "-t", "typst",
                   "--template", str(TEMPLATE), "--metadata-file", str(meta),
                   *_page_vars(device, notes_margin),
                   "-o", str(src_typ)]
            if doc.byline:
                cmd += ["-V", f"byline={_typst_text(doc.byline)}"]
            if doc.source:
                cmd += ["-V", f"source={_typst_str(doc.source)}"]
            if doc.cover_file:
                cmd += ["-V", f"cover-file={_typst_str(str(doc.cover_file))}"]
            _run(cmd, "pandoc")
            _auto_table_columns(src_typ)
            try:
                _run([typst, "compile", "--root", "/", str(src_typ), str(out)], "typst")
                _tag_pdf(out, doc)
                return out
            except RenderError as exc:
                if attempt == "no-images" or "image" not in str(exc).lower():
                    raise
                print("  ! an image could not be rendered; building the PDF without images",
                      file=sys.stderr)
    raise AssertionError("unreachable")


def to_epub(doc: Doc, out: Path) -> Path:
    pandoc = require("pandoc")
    with tempfile.TemporaryDirectory(prefix="rmsend-") as t:
        tmp = Path(t)
        (tmp / "img").mkdir()
        ast = prepare_images(_parse(pandoc, doc.body, tmp), doc.resource_dir, tmp / "img",
                             allowed=EPUB_IMAGE_EXTS, keep_remote=True)
        if doc.byline or doc.source:
            line = " · ".join([*([doc.byline] if doc.byline else []),
                               *([f"[Original](<{doc.source}>)"] if doc.source else [])])
            byline = _parse(pandoc, f"::: byline\n{line}\n:::\n", tmp)["blocks"]
            ast["blocks"] = byline + ast["blocks"]
        css = tmp / "epub.css"
        css.write_text(EPUB_CSS, encoding="utf-8")
        out.parent.mkdir(parents=True, exist_ok=True)
        _run([pandoc, str(_write_ast(ast, tmp)), "-f", "json", "-t", "epub3",
              "--metadata-file", str(_metadata_file(doc, tmp)), "--css", str(css),
              "--resource-path", str(doc.resource_dir), "--split-level=2",
              "-o", str(out)], "pandoc (epub)")
    return out
