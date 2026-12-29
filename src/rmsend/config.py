"""User settings, read from ~/.config/rmsend/config.toml (every key optional)."""

from __future__ import annotations

import os
import sys
import tomllib
from dataclasses import dataclass, field, fields
from pathlib import Path

CONFIG_PATH = Path(os.environ.get("RMSEND_CONFIG", "~/.config/rmsend/config.toml")).expanduser()

DEFAULT_CONFIG = '''\
# rmsend settings. Command-line flags override these.

# How files reach the device: "cloud" (rmapi), "usb" (USB web interface), or "none".
upload = "cloud"

# Folder on the device for cloud uploads. USB uploads land in the folder the
# device's USB web interface last had open (usually My files).
folder = "/Inbox"

# Which screen PDFs are sized for: "move" (Paper Pro Move, 7.3") or "pro" (Paper Pro, 11.8").
device = "move"

# Default format for web articles and Markdown: "pdf" or "epub".
format = "pdf"

# Contrast for the colour e-ink screen: "normal" (as the PDF has it),
# "dark" (grey text → black, coloured text deeper), "bold" (dark, plus
# slightly thicker letters for thin fonts) or "vivid" (bold, plus stronger
# colours in shapes and pictures, and bolder lines and text in diagrams).
ink = "vivid"

# Wider right margin on generated PDFs, for handwritten notes.
notes_margin = false

# Save each clipped article as Markdown here too, e.g. a folder in your
# Obsidian vault ("" to turn off).
markdown_dir = "~/Documents/rmsend/articles"

# Where generated PDFs and EPUBs are kept.
output_dir = "~/Documents/rmsend"

# --- rmsend pull ------------------------------------------------------------
# Handwritten notebooks become notes here, one note per notebook.
notebooks_dir = "~/Documents/rmsend/notebooks"

# Local vision model that reads handwriting (and translates and summarises):
# llama.cpp's llama-server, or any OpenAI-compatible server you run yourself.
ocr_url = "http://127.0.0.1:8080/v1"
# Start llama-server when a command needs it and it isn't running, and stop it
# afterwards: "off" (you run the server) or "llama-server".
# model_start = "llama-server"
# llama_model = "~/models/Qwen3VL-8B-Instruct-Q8_0.gguf"
# llama_mmproj = "~/models/mmproj-Qwen3VL-8B-Instruct-F16.gguf"   # to read handwriting
# llama_args = ["-c", "8192", "-ngl", "99"]

# --- rmsend paper -----------------------------------------------------------
# Bundles of news articles. Editions tech, world, india, mexico and monthly come
# with rmsend (see `rmsend paper --list`); change them or add your own here.
# [paper]
# folder = "/Daily"          # device folder for bundles
# default = "tech"           # what plain `rmsend paper` makes
#
# [paper.editions.tech]
# schedule = "daily 06:00"   # or "weekdays 06:30", "sat 08:00", "mon,thu 07:00"
# minutes = 45
#
# [paper.editions.mexico]
# translate = "en"           # "off" (default), "en", or "bilingual"; uses the local model above
#
# [paper.editions.monthly]   # about 4 hours in 45-minute sittings
# schedule = "monthly 1 08:00"
#
# [paper.editions.headlines] # top 20 stories with a briefing up front
# schedule = "daily 06:30"
#
# [paper.sources.my-blog]    # a source of your own
# name = "My favourite blog"
# url = "https://example.com/feed.xml"

# --- rmsend journal ---------------------------------------------------------
# A month of planner pages to write on: calendar and goals, habits, sleep,
# expenses, two pages a week, books. `rmsend journal 2027-01` makes one.
# [journal]
# folder = "/Journal"
# habits = ["Read", "Exercise", "Water", "Sleep 8"]          # up to 20
# categories = { I = "Income", H = "Housing", G = "Groceries", O = "Other" }
# books = 6                  # book pages
# expense_pages = 3          # ledger pages
# colours = { money = "#1f7a4d", categories = { I = "#1f7a4d" } }   # change any colour
# name = "{month_name} {year}"   # the document's name on the device
# review = true              # a month review page after the calendar
# year_pages = true          # January: the year at a glance and the year's goals
# schedule = "monthly 25 08:00"   # make next month on the 25th (rmsend schedule install)
# holidays = ["US"]          # public holidays on the calendar: ["US-CA"], ["MX"], ["US", "MX"]

# --- rmsend forms -----------------------------------------------------------
# Note templates as pages to write on: the title and fields first, then a page
# per ## section. On the device, duplicate "+ New Idea" and write on the copy.
# Without [forms], rmsend's own Idea, Research, Decision, Book and Project.
# [forms]
# templates = "~/Notes/Templates"     # your Obsidian templates folder
# folder = "/Forms"                   # each form gets a folder under this
#
# [forms.types]                       # name = template file, device folder, colour
# Idea = { template = "Idea Template", folder = "Ideas" }
# Decision = { template = "Decision Template", folder = "Decisions", colour = "#b3202a" }
'''


LAYOUTS = ("crop", "original", "reflow", "sideways")
# Settings that are gone: still accepted in an old config, with a note.
RETIRED = ("ocr_model", "ocr_api_key_env")


@dataclass
class Config:
    upload: str = "cloud"
    folder: str = "/Inbox"
    format: str = "pdf"
    device: str = "move"
    ink: str = "vivid"
    notes_margin: bool = False
    layout: str = "crop"       # PDFs: crop | original | reflow | sideways (see --layout)
    turned: bool = False       # sideways strips stored as upright pages turned a quarter
    check: bool = True         # compare reflow/sideways output with the original
    save_markdown: bool = True # articles: keep the Markdown note in markdown_dir
    markdown_dir: str = "~/Documents/rmsend/articles"
    output_dir: str = "~/Documents/rmsend"
    notebooks_dir: str = "~/Documents/rmsend/notebooks"
    ocr_url: str = "http://127.0.0.1:8080/v1"
    model_start: str = "off"   # off | llama-server: start the server when needed
    llama_server: str = ""     # path to llama-server ("" = on PATH or Homebrew's)
    llama_model: str = ""      # the .gguf model llama-server loads
    llama_mmproj: str = ""     # its mmproj file (needed to read handwriting)
    llama_args: list = field(default_factory=lambda: ["-c", "8192", "-ngl", "99"])
    paper: dict = field(default_factory=dict)  # [paper] section, see paper.py
    journal: dict = field(default_factory=dict)  # [journal] section, see journal.py
    forms: dict = field(default_factory=dict)  # [forms] section, see forms.py

    @property
    def notebooks_path(self) -> Path:
        return Path(self.notebooks_dir).expanduser()

    @property
    def markdown_path(self) -> Path | None:
        return Path(self.markdown_dir).expanduser() if self.markdown_dir else None

    @property
    def output_path(self) -> Path:
        return Path(self.output_dir).expanduser()

    def model(self, timeout: float = 300):
        """The local model's client (see ocr.py)."""
        from .ocr import Ocr
        return Ocr(self.ocr_url, timeout=timeout)


def load(path: Path | None = None) -> Config:
    """Read the config, writing the commented default on first run."""
    path = path or CONFIG_PATH
    if not path.exists():
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(DEFAULT_CONFIG, encoding="utf-8")
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    retired = sorted(k for k in RETIRED if k in data)
    for k in retired:
        data.pop(k)
    if retired:
        print(f"note: {path}: {', '.join(retired)} {'is' if len(retired) == 1 else 'are'} no "
              "longer used (LM Studio support was removed) and can be deleted", file=sys.stderr)
    if data.get("model_start") == "lmstudio":
        raise ValueError(f'{path}: model_start = "lmstudio" is no longer supported: use '
                         '"llama-server", or start LM Studio yourself and set "off"')
    known = {f.name for f in fields(Config)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{path}: unknown setting(s): {', '.join(sorted(unknown))}")
    cfg = Config(**data)
    if cfg.upload not in ("cloud", "usb", "none"):
        raise ValueError(f"{path}: upload must be cloud, usb or none, not {cfg.upload!r}")
    if cfg.device not in ("move", "pro"):
        raise ValueError(f"{path}: device must be move or pro, not {cfg.device!r}")
    if cfg.ink not in ("normal", "dark", "bold", "vivid"):
        raise ValueError(f"{path}: ink must be normal, dark, bold or vivid, not {cfg.ink!r}")
    if cfg.model_start not in ("off", "llama-server"):
        raise ValueError(f"{path}: model_start must be off or llama-server, "
                         f"not {cfg.model_start!r}")
    if cfg.layout not in LAYOUTS:
        raise ValueError(f"{path}: layout must be {', '.join(LAYOUTS)}, not {cfg.layout!r}")
    if cfg.format not in ("pdf", "epub"):
        raise ValueError(f"{path}: format must be pdf or epub, not {cfg.format!r}")
    from . import forms
    from .journal import load_settings
    from .paper import load_catalog
    try:
        load_catalog(cfg.paper)
        load_settings(cfg.journal)
        forms.load_settings(cfg.forms)
    except ValueError as exc:
        raise ValueError(f"{path}: {exc}") from exc
    return cfg
