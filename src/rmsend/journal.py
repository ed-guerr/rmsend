"""Monthly journal: planner pages for writing on, made for a given month.

One PDF per month: a calendar with goals, a habit tracker, a sleep tracker,
an expense ledger, two pages per week and pages for books. Tabs along the top
and the calendar's days link to their pages. Settings live under [journal] in
the config; the page layout is templates/journal.typ.
"""

from __future__ import annotations

import calendar
import datetime as dt
import json
import re
import shutil
import tempfile
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path

from . import devices, ink
from .render import _run, require

HABITS = ["Read", "Exercise", "Water", "Sleep 8", "No phone in bed", "Meditate", "Journal", "Stretch"]
CATEGORIES = {"I": "Income", "H": "Housing", "G": "Groceries", "D": "Dining", "T": "Transport",
              "B": "Bills", "S": "Shopping", "F": "Fun", "O": "Other"}
MAX_HABITS = 20       # beyond this the columns get too narrow to mark on the Move
MAX_CATEGORIES = 12   # the legend has room for four rows of three

# Strong enough to stay clear on the colour e-ink screen. Each section has its
# colour (tab, title, trim), each week its own, and each expense category too;
# income is always green so money in stands apart from money out.
COLOURS = {"month": "#2f6f73", "habits": "#6b3fb0", "sleep": "#1d4fa0", "money": "#1f7a4d",
           "books": "#37474f",
           "weeks": ["#d4570f", "#b3202a", "#a02c7a", "#8a6a00", "#0e7c86", "#4a5aa8"]}
INCOME = "#1f7a4d"
CATEGORY_COLOURS = ["#b3202a", "#d4570f", "#8a6a00", "#1d4fa0", "#a02c7a", "#0e7c86",
                    "#6b3fb0", "#9a4a14", "#4a5aa8", "#5a5a5a", "#2f6f73", "#c2185b"]
HEX = re.compile(r"#[0-9a-fA-F]{6}")


@dataclass
class Settings:
    habits: list = field(default_factory=lambda: list(HABITS))
    categories: dict = field(default_factory=lambda: dict(CATEGORIES))  # letter -> name
    books: int = 6             # book pages, one book each
    expense_pages: int = 3     # ledger pages
    folder: str = "/Journal"   # device folder
    colours: dict = field(default_factory=dict)   # overrides for COLOURS, plus categories
    name: str = "{month_name} {year}"   # the document's name on the device
    review: bool = True        # a month review page after the calendar
    year_pages: bool = True    # January: the year at a glance and the year's goals
    schedule: str = ""         # e.g. "monthly 25 08:00": make the coming month then
    holidays: list = field(default_factory=list)   # countries, e.g. ["US"] or ["US-CA", "MX"]


def load_settings(data: dict | None) -> Settings:
    data = dict(data or {})
    if "colors" in data:
        data["colours"] = data.pop("colors")
    if isinstance(data.get("holidays"), str):
        data["holidays"] = [data["holidays"]] if data["holidays"] else []
    known = {f.name for f in fields(Settings)}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"[journal]: unknown setting(s): {', '.join(sorted(unknown))}")
    s = Settings(**data)
    if not isinstance(s.habits, list) or not all(isinstance(h, str) and h.strip() for h in s.habits):
        raise ValueError("[journal]: habits must be a list of names")
    if len(s.habits) > MAX_HABITS:
        raise ValueError(f"[journal]: at most {MAX_HABITS} habits fit on a page")
    if not isinstance(s.categories, dict) or not all(
            isinstance(k, str) and len(k) <= 2 and isinstance(v, str) for k, v in s.categories.items()):
        raise ValueError('[journal]: categories maps a short letter to a name, e.g. { H = "Housing" }')
    if len(s.categories) > MAX_CATEGORIES:
        raise ValueError(f"[journal]: at most {MAX_CATEGORIES} categories fit in the legend")
    for key, low, high in (("books", 0, 12), ("expense_pages", 0, 6)):
        value = getattr(s, key)
        if not isinstance(value, int) or not low <= value <= high:
            raise ValueError(f"[journal]: {key} must be a whole number from {low} to {high}")
    for code in s.holidays:
        _holiday_calendar(code, 2026)   # raises ValueError for an unknown country
    for key in ("review", "year_pages"):
        if not isinstance(getattr(s, key), bool):
            raise ValueError(f"[journal]: {key} must be true or false")
    if s.schedule:
        from .paper import parse_schedule
        try:
            parse_schedule(s.schedule)
        except ValueError as exc:
            raise ValueError(f"[journal]: {exc}") from None
    if not isinstance(s.colours, dict):
        raise ValueError("[journal]: colours is a table, e.g. { month = \"#2f6f73\" }")
    unknown = set(s.colours) - set(COLOURS) - {"categories"}
    if unknown:
        raise ValueError(f"[journal]: colours has no {', '.join(sorted(unknown))} "
                         f"(it has {', '.join(COLOURS)}, categories)")
    weeks = s.colours.get("weeks", COLOURS["weeks"])
    cats = s.colours.get("categories", {})
    if not isinstance(weeks, list) or not weeks or not isinstance(cats, dict):
        raise ValueError("[journal]: colours.weeks is a list and colours.categories a table")
    for value in [v for k, v in s.colours.items() if k not in ("weeks", "categories")] + weeks + list(cats.values()):
        if not isinstance(value, str) or not HEX.fullmatch(value):
            raise ValueError(f'[journal]: colours must look like "#2f6f73", not {value!r}')
    return s


def colours_for(s: Settings) -> dict:
    """Section and week colours, defaults with the config's changes."""
    return {**COLOURS, **{k: v for k, v in s.colours.items() if k != "categories"}}


def category_colours(s: Settings) -> list[str]:
    chosen = s.colours.get("categories", {})
    out, i = [], 0
    for key, name in s.categories.items():
        if key in chosen:
            out.append(chosen[key])
        elif name.strip().lower() == "income":
            out.append(INCOME)
        else:
            out.append(CATEGORY_COLOURS[i % len(CATEGORY_COLOURS)])
            i += 1
    return out


def parse_month(text: str | None, today: dt.date | None = None) -> tuple[int, int]:
    """'2026-12', '12' (this year), 'next', 'this' or nothing (this month)."""
    today = today or dt.date.today()
    text = (text or "this").strip().lower()
    if text == "this":
        return today.year, today.month
    if text == "next":
        return (today.year + 1, 1) if today.month == 12 else (today.year, today.month + 1)
    m = re.fullmatch(r"(\d{4})-(\d{1,2})", text) or re.fullmatch(r"()(\d{1,2})", text)
    if m and 1 <= int(m.group(2)) <= 12:
        return int(m.group(1) or today.year), int(m.group(2))
    raise ValueError(f"month should look like 2026-12, 12, this or next, not {text!r}")


# Shorter names, to fit a calendar square.
SHORT = {"Martin Luther King Jr. Day": "MLK Day", "Washington's Birthday": "Presidents' Day",
         "Juneteenth National Independence Day": "Juneteenth", "Thanksgiving Day": "Thanksgiving",
         "(observed)": "(obs.)"}


def _holiday_calendar(code: str, year: int):
    import holidays

    if not isinstance(code, str) or not code:
        raise ValueError('[journal]: holidays lists country codes, e.g. ["US"] or ["US-CA"]')
    country, _, subdiv = code.upper().partition("-")
    try:
        return holidays.country_holidays(country, subdiv=subdiv or None, years=year)
    except NotImplementedError:
        raise ValueError(f"[journal]: no holidays known for {code!r} (use a code like US, "
                         f"MX, IN or GB, or US-CA for a state)") from None


def holiday_names(s: Settings, years: list[int]) -> dict[str, str]:
    """Public holidays of the chosen countries: {"2026-12-25": "Christmas Day"}."""
    out: dict[str, list[str]] = {}
    for code in s.holidays:
        for year in years:
            for day, name in _holiday_calendar(code, year).items():
                for long, short in SHORT.items():
                    name = name.replace(long, short)
                names = out.setdefault(day.isoformat(), [])
                if name not in names:
                    names.append(name)
    return {day: " / ".join(names) for day, names in sorted(out.items())}


def review_in(s: Settings, month: int) -> bool:
    """The month review page; January has the year pages instead."""
    return s.review and month != 1


def coming_month(today: dt.date) -> tuple[int, int]:
    """The month a scheduled journal is for: this one in its first half (a
    schedule on the 1st), the next one after that (on the 25th, say)."""
    return parse_month("this" if today.day < 15 else "next", today)


def title_for(s: Settings, year: int, month: int) -> str:
    return s.name.format(year=year, month=f"{month:02d}", month_name=calendar.month_name[month])


def weeks_in(year: int, month: int) -> int:
    lead = dt.date(year, month, 1).weekday()
    return -(-(lead + calendar.monthrange(year, month)[1]) // 7)


def page_count(s: Settings, year: int, month: int) -> int:
    """January's year pages, the calendar and its review (not in January), habits, sleep, the
    ledger, two pages a week, the books."""
    year_pages = 2 if s.year_pages and month == 1 else 0
    return (year_pages + 3 + review_in(s, month) + s.expense_pages + 2 * weeks_in(year, month)
            + s.books)


def build(s: Settings, year: int, month: int, out_dir: Path,
          device: devices.Device = devices.DEVICES["move"], ink_mode: str = "vivid") -> Path:
    """The month's PDF, with the same contrast step as everything else rmsend
    sends (`ink`: vivid by default, for the colour e-ink screen)."""
    typst = require("typst")
    title = title_for(s, year, month)
    out_dir.mkdir(parents=True, exist_ok=True)
    out = out_dir / f"{title}.pdf"
    data = {
        "year": year, "month": month, "title": title, "colours": colours_for(s), "habits": s.habits,
        "categories": [[k, v, c] for (k, v), c in zip(s.categories.items(), category_colours(s))],
        "books": s.books, "expense_pages": s.expense_pages, "review": review_in(s, month),
        "holidays": holiday_names(s, [year - 1, year, year + 1]),
        "year_pages": s.year_pages and month == 1,
        "page": {"width": device.width_mm, "height": device.height_mm, "x": device.margin_x_mm,
                 "top": device.margin_top_mm, "bottom": device.margin_bottom_mm},
    }
    with tempfile.TemporaryDirectory(prefix="rmsend-journal-") as t:
        tmp = Path(t)
        template = resources.files("rmsend").joinpath("templates/journal.typ")
        (tmp / "journal.typ").write_text(template.read_text(encoding="utf-8"), encoding="utf-8")
        (tmp / "journal.json").write_text(json.dumps(data), encoding="utf-8")
        _run([typst, "compile", str(tmp / "journal.typ"), str(tmp / "out.pdf")], "typst")
        made = tmp / "out.pdf"
        if ink_mode != "normal":
            ink.enhance(made, tmp / "ink.pdf", ink_mode)
            made = tmp / "ink.pdf"
        shutil.move(made, out)
    return out
