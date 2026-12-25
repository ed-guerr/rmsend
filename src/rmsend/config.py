"""User settings, read from ~/.config/rmsend/config.toml (every key optional)."""

from __future__ import annotations

import os
import tomllib
from dataclasses import dataclass, fields
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("RMSEND_CONFIG", "~/.config/rmsend/config.toml")).expanduser()

DEFAULT_CONFIG = '''\
# rmsend settings. Command-line flags override these.

# How files reach the device: "cloud" (rmapi), "usb" (USB web interface), or "none".
upload = "cloud"

# Folder on the device for cloud uploads. USB uploads land in the folder the
# device's USB web interface last had open (usually My files).
folder = "/Inbox"

# Default format for web articles and Markdown: "pdf" or "epub".
format = "pdf"

# Wider right margin on generated PDFs, for handwritten notes.
notes_margin = false

# Save each clipped article as Markdown here too ("" to turn off).
markdown_dir = "~/Documents/rmsend/articles"

# Where generated PDFs and EPUBs are kept.
output_dir = "~/Documents/rmsend"
'''


@dataclass
class Config:
    upload: str = "cloud"
    folder: str = "/Inbox"
    format: str = "pdf"
    notes_margin: bool = False
    markdown_dir: str = "~/Documents/rmsend/articles"
    output_dir: str = "~/Documents/rmsend"

    @property
    def markdown_path(self) -> Path | None:
        return Path(self.markdown_dir).expanduser() if self.markdown_dir else None

    @property
    def output_path(self) -> Path:
        return Path(self.output_dir).expanduser()


def load(path: Path | None = None) -> Config:
    """Read the config, writing the commented default on first run."""
    path = path or CONFIG_PATH
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    known = {f.name for f in fields(Config)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    cfg = Config(**data)
    if cfg.upload not in ("cloud", "usb", "none"):
        raise ValueError(f"{path}: upload must be cloud, usb or none, not {cfg.upload!r}")
    if cfg.format not in ("pdf", "epub"):
        raise ValueError(f"{path}: format must be pdf or epub, not {cfg.format!r}")
    return cfg
