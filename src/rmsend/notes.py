"""Load a Markdown note (Obsidian flavoured or plain) as a renderable Doc."""

from __future__ import annotations

import re
from pathlib import Path

import yaml

from .render import Doc

FRONT_MATTER = re.compile(r"\A---\s*\n(.*?)\n---\s*(?:\n|\Z)", re.S)
IMAGE_EXTS = {".png", ".jpg", ".jpeg", ".gif", ".svg", ".webp", ".avif", ".bmp", ".tif", ".tiff"}
EMBED = re.compile(r"!\[\[([^\]|#]+)(?:#[^\]|]*)?(?:\|([^\]]*))?\]\]")
WIKILINK = re.compile(r"\[\[([^\]|#]*)(?:#([^\]|]*))?(?:\|([^\]]*))?\]\]")
CALLOUT = re.compile(r"^(>\s*)\[!(\w+)\][+-]?[ \t]*(.*)$", re.M)
COMMENT = re.compile(r"%%.*?%%", re.S)


def _vault_root(start: Path) -> Path | None:
    for parent in (start, *start.parents):
        if (parent / ".obsidian").is_dir():
            return parent
    return None


def _find_attachment(name: str, note_dir: Path) -> Path | None:
    direct = note_dir / name
    if direct.is_file():
        return direct
    root = _vault_root(note_dir)
    if root is None:
        return None
    base = Path(name).name
    for match in root.rglob(base):
        if match.is_file() and ".obsidian" not in match.parts:
            return match
    return None


def _strip_link(value: str) -> str:
    return re.sub(r"^\[\[(.*?)(?:\|.*)?\]\]$", r"\1", value.strip())


def obsidian_to_markdown(body: str, note_dir: Path) -> str:
    body = COMMENT.sub("", body)

    def embed(m: re.Match) -> str:
        name, opts = m[1].strip(), m[2] or ""
        if Path(name).suffix.lower() in IMAGE_EXTS:
            found = _find_attachment(name, note_dir)
            if found:
                alt = "" if re.fullmatch(r"\d+(x\d+)?", opts.strip()) else opts.strip()
                return f"![{alt}](<{found.resolve()}>)"
            return f"*\\[missing image: {name}\\]*"
        return f"*\\[embedded: {name}\\]*"

    body = EMBED.sub(embed, body)
    body = WIKILINK.sub(lambda m: (m[3] or m[1] or m[2] or "").strip(), body)
    body = CALLOUT.sub(
        lambda m: f"{m[1]}**{m[2].capitalize()}{': ' + m[3].strip() if m[3].strip() else ''}**",
        body)
    return body


def load_note(path: Path) -> Doc:
    text = path.read_text(encoding="utf-8")
    meta: dict = {}
    m = FRONT_MATTER.match(text)
    if m:
        try:
            meta = yaml.safe_load(m[1]) or {}
        except yaml.YAMLError:
            meta = {}
        if not isinstance(meta, dict):
            meta = {}
        text = text[m.end():]

    title = str(meta.get("title") or "").strip()
    first_h1 = re.match(r"\s*#\s+(.+?)\s*#*\s*\n", text)
    if first_h1 and (not title or first_h1[1].strip() == title):
        title = title or first_h1[1].strip()
        text = text[first_h1.end():]  # the title block already shows it
    title = title or path.stem

    raw_authors = meta.get("author") or meta.get("authors") or []
    if isinstance(raw_authors, str):
        raw_authors = [raw_authors]
    authors = [_strip_link(str(a)) for a in raw_authors if a]

    published = meta.get("published") or meta.get("date") or ""
    return Doc(
        title=title,
        body=obsidian_to_markdown(text, path.parent),
        resource_dir=path.parent,
        authors=authors,
        source=str(meta.get("source") or meta.get("url") or ""),
        published=str(published),
    )
