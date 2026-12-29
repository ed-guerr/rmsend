"""rmsend paper: a daily bundle of articles from news feeds, as one PDF.

An *edition* (tech, world, india, mexico, monthly, or your own) names its sources, how
long the bundle should take to read and, optionally, when it should be made.
Sources and default editions ship in rmsend/sources/*.toml; the config's
[paper] section adds to or changes them.

Each bundle opens with a contents page whose entries jump to the articles.
Articles already sent never come again, the same story from two sources comes
once, and articles saved with `rmsend queue URL` come first. A manifest of
where each article sits in the PDF lets `rmsend pull` file highlights under
the right article.
"""

from __future__ import annotations

import datetime as dt
import email.utils
import json
import os
import re
import shutil
import sys
import time
import tomllib
from dataclasses import dataclass, field, fields
from importlib import resources
from pathlib import Path
from urllib.parse import parse_qsl, urlencode, urlparse, urlunparse

import requests
from bs4 import BeautifulSoup
from PIL import Image

from . import webclip

WPM = 230                 # reading speed for "N min"
MIN_WORDS = 200           # shorter is a teaser, a paywall or a video page
MAX_TRIES = 30            # articles fetched at most while filling one bundle
KEEP_DAYS = 90            # how long sent links and manifests are remembered
WAIT_DAYS = 45            # how long a passed-on long read waits for a long-read paper
IMAGE_PX = 1200           # pictures wider than this are shrunk (the Move is 954 px wide)


def state_dir() -> Path:
    """Next to pull's state (RMSEND_STATE names pull's file, for tests too)."""
    pull_state = os.environ.get("RMSEND_STATE", "~/.local/state/rmsend/pull.json")
    return Path(pull_state).expanduser().parent


# ------------------------------------------------------------------ catalog


@dataclass
class Source:
    id: str
    name: str = ""
    kind: str = "rss"          # rss | hackernews
    url: str = ""
    language: str = "en"
    min_points: int = 250      # hackernews only
    days: float = 1.5          # hackernews only: stories from this many days back
    max_age_days: float = 2
    limit: int = 3             # most articles from this source in one bundle
    max_minutes: int = 0       # longest article to take (0: the edition's)
    read: bool = True          # false: counts towards top stories, never fetched (paywalls)
    skip: list[str] = field(default_factory=list)   # title patterns (regex, any case)
    skip_topics: list[str] = field(default_factory=list)  # feed categories to leave out
                                                          # (whole name, regex, any case)
    keep_topics: list[str] = field(default_factory=list)  # ...unless it also has one of these


@dataclass
class Edition:
    id: str
    title: str = ""
    sources: list[str] = field(default_factory=list)
    minutes: int = 45
    schedule: str = ""         # e.g. "daily 06:00", "weekdays 06:30", "sat 08:00"
    skip: list[str] = field(default_factory=list)
    skip_topics: list[str] = field(default_factory=list)
    keep_topics: list[str] = field(default_factory=list)
    translate: str = "off"     # off | en | bilingual (non-English sources)
    max_minutes: int = 0       # longest article (0: half of minutes)
    min_minutes: int = 0       # shortest article (0: no limit)
    sitting_minutes: int = 0   # split into parts of about this long (0: one part)
    long_reads: bool = False   # takes articles too long for other editions
    max_age_days: float = 0    # look back this far in every source (0: each source's own)
    cover: str = "mosaic"      # mosaic | collage | off
    colour: str = ""           # the masthead's colour, e.g. "#1d5fd1" (default: by edition)
    masthead: str = ""         # the name on the cover, e.g. "Daily Tech" (default: title)
    name: str = ""             # the document's name ("" = [paper] name), e.g. "{date} {title}"
    folder: str = ""           # device folder for this edition ("" = [paper] folder); may use
                               # {year}, {month} (01-12) and {month_name}: "/Daily/{year}-{month}"
    summaries: bool = False    # a briefing up front: a summary of each article, linking to it
    articles: bool = True      # false: the briefing only, without the articles
    rank: str = "turns"        # turns (sources take turns) | coverage (top stories, see headlines.py)
    top: int = 0               # rank = coverage: how many stories (0: 20)

    @property
    def longest(self) -> int:
        return self.max_minutes or max(5, self.minutes // 2)


@dataclass
class Settings:
    folder: str = "/Daily"
    name: str = "{year}-{month}-{day}-{title} Paper"   # date first, so papers sort by day
    default: str = "tech"
    summaries: bool | str = True   # false: never; true: editions that ask; "all": every paper


def folder_for(edition: "Edition", settings: Settings, day: dt.date) -> str:
    """The device folder a paper goes to: the edition's, else [paper] folder,
    with {year}, {month} and {month_name} filled in."""
    pattern = edition.folder or settings.folder
    try:
        return pattern.format(year=f"{day.year}", month=f"{day.month:02d}",
                              month_name=day.strftime("%B"))
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError(f"folder {pattern!r}: use {{year}}, {{month}} or {{month_name}} "
                         f"({exc})") from None


def wants_summaries(edition: "Edition", settings: Settings, override: bool | None = None) -> bool:
    if override is not None:
        return override
    return settings.summaries == "all" or (settings.summaries is True and edition.summaries)


@dataclass
class Catalog:
    settings: Settings
    sources: dict[str, Source]
    editions: dict[str, Edition]


def _build(cls, ident: str, data: dict, where: str):
    known = {f.name for f in fields(cls)} - {"id"}
    unknown = set(data) - known
    if unknown:
        raise ValueError(f"{where}: unknown setting(s): {', '.join(sorted(unknown))}")
    return cls(id=ident, **data)


def load_catalog(user: dict | None = None) -> Catalog:
    """The shipped packs, then the config's [paper] section on top."""
    sources: dict[str, dict] = {}
    editions: dict[str, dict] = {}
    for f in sorted(resources.files("rmsend.sources").iterdir(), key=lambda p: p.name):
        if not f.name.endswith(".toml"):
            continue
        data = tomllib.loads(f.read_text(encoding="utf-8"))
        for sid, s in data.get("sources", {}).items():
            sources[sid] = dict(s)
        if "edition" in data:
            editions[f.name[:-5]] = dict(data["edition"])
    user = dict(user or {})
    for sid, s in user.pop("sources", {}).items():
        sources[sid] = {**sources.get(sid, {}), **s}
    for eid, e in user.pop("editions", {}).items():
        e = dict(e)
        if "color" in e:            # either spelling
            e["colour"] = e.pop("color")
        editions[eid] = {**editions.get(eid, {}), **e}
    unknown = set(user) - {f.name for f in fields(Settings)}
    if unknown:
        raise ValueError(f"[paper]: unknown setting(s): {', '.join(sorted(unknown))}")
    settings = Settings(**user)
    if settings.summaries not in (True, False, "all"):
        raise ValueError('[paper]: summaries must be false, true or "all"')
    cat = Catalog(
        settings,
        {sid: _build(Source, sid, s, f"[paper.sources.{sid}]") for sid, s in sources.items()},
        {eid: _build(Edition, eid, e, f"[paper.editions.{eid}]") for eid, e in editions.items()},
    )
    for s in cat.sources.values():
        s.name = s.name or s.id
        if s.kind not in ("rss", "hackernews"):
            raise ValueError(f"[paper.sources.{s.id}]: kind must be rss or hackernews")
        if s.kind == "rss" and not s.url:
            raise ValueError(f"[paper.sources.{s.id}]: needs a url")
    for e in cat.editions.values():
        e.title = e.title or e.id.capitalize()
        missing = [s for s in e.sources if s not in cat.sources]
        if missing:
            raise ValueError(f"[paper.editions.{e.id}]: unknown source(s): {', '.join(missing)}")
        if e.translate not in ("off", "en", "bilingual"):
            raise ValueError(f"[paper.editions.{e.id}]: translate must be off, en or bilingual")
        if e.schedule:
            parse_schedule(e.schedule)  # raises on a typo
        if e.folder:
            folder_for(e, settings, dt.date(2026, 1, 1))  # raises on an unknown {name}
        try:
            doc_name(e, dt.date(2026, 1, 1), settings)
        except ValueError as exc:
            where = f"[paper.editions.{e.id}]" if e.name else "[paper]"
            raise ValueError(f"{where}: {exc}") from None
        if e.rank not in ("turns", "coverage"):
            raise ValueError(f"[paper.editions.{e.id}]: rank must be turns or coverage")
        if not e.articles and not e.summaries:
            e.summaries = True      # a briefing-only paper is all summaries
        if e.cover == "auto":       # the old default
            e.cover = "mosaic"
        if e.cover not in ("collage", "mosaic", "off"):
            raise ValueError(f"[paper.editions.{e.id}]: cover must be mosaic, collage or off")
        if e.colour and not re.fullmatch(r"#[0-9a-fA-F]{6}", e.colour):
            raise ValueError(f"[paper.editions.{e.id}]: colour must look like \"#1d5fd1\"")
    return cat


def combine(cat: Catalog, names: list[str]) -> Edition:
    """One edition, or several joined with + ("tech+mexico")."""
    parts = [n for name in names for n in name.split("+") if n] or [cat.settings.default]
    for n in parts:
        if n not in cat.editions:
            raise ValueError(f"no edition {n!r} (have: {', '.join(sorted(cat.editions))})")
    eds = [cat.editions[n] for n in parts]
    if len(eds) == 1:
        return eds[0]
    return Edition(
        id="+".join(parts), title=" + ".join(e.title for e in eds),
        sources=list(dict.fromkeys(s for e in eds for s in e.sources)),
        minutes=sum(e.minutes for e in eds),
        skip=[p for e in eds for p in e.skip],
        skip_topics=[p for e in eds for p in e.skip_topics],
        keep_topics=[p for e in eds for p in e.keep_topics],
        translate=next((e.translate for e in eds if e.translate != "off"), "off"),
        max_minutes=max(e.longest for e in eds),
        min_minutes=min(e.min_minutes for e in eds),
        sitting_minutes=max(e.sitting_minutes for e in eds),
        long_reads=any(e.long_reads for e in eds),
        max_age_days=max(e.max_age_days for e in eds),
        cover=eds[0].cover, colour=eds[0].colour,  # masthead: the joined title
        summaries=any(e.summaries for e in eds), articles=all(e.articles for e in eds),
        rank=eds[0].rank, top=max(e.top for e in eds), folder=eds[0].folder, name=eds[0].name)


# ----------------------------------------------------------------- schedule

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_SETS = {"daily": set(range(7)), "weekdays": set(range(5)), "weekends": {5, 6}}


def parse_schedule(text: str):
    """'daily 06:00', 'weekdays 06:30', 'weekends 08:00', 'mon,thu 07:00' or
    'monthly 1 08:00' (day of the month; a day past a month's end means its
    last day). Returns (matches(date) -> bool, time)."""
    m = re.fullmatch(r"\s*(monthly\s+(\d{1,2})|[a-z,]+)\s+(\d{1,2}):(\d{2})\s*", text.lower())
    if not m:
        raise ValueError(f"schedule {text!r}: write it like 'daily 06:00', 'mon,thu 07:00' "
                         "or 'monthly 1 08:00'")
    hour, minute = int(m[3]), int(m[4])
    if hour > 23 or minute > 59:
        raise ValueError(f"schedule {text!r}: no such time")
    at = dt.time(hour, minute)
    if m[2]:
        monthday = int(m[2])
        if not 1 <= monthday <= 31:
            raise ValueError(f"schedule {text!r}: no day {monthday} in a month")

        def monthly(day: dt.date) -> bool:
            last = (day.replace(day=28) + dt.timedelta(days=4)).replace(day=1) - dt.timedelta(days=1)
            return day.day == min(monthday, last.day)
        return monthly, at
    days: set[int] = set()
    for word in m[1].split(","):
        if word in DAY_SETS:
            days |= DAY_SETS[word]
        elif word[:3] in DAYS:
            days.add(DAYS.index(word[:3]))
        else:
            raise ValueError(f"schedule {text!r}: unknown day {word!r}")
    return (lambda day: day.weekday() in days), at


def last_slot(schedule: str, now: dt.datetime) -> dt.datetime:
    """The most recent scheduled time at or before now."""
    matches, at = parse_schedule(schedule)
    for back in range(63):
        day = (now - dt.timedelta(days=back)).date()
        slot = dt.datetime.combine(day, at, tzinfo=now.tzinfo)
        if matches(day) and slot <= now:
            return slot
    raise ValueError(f"schedule {schedule!r} never comes")


def next_slot(schedule: str, now: dt.datetime) -> dt.datetime:
    matches, at = parse_schedule(schedule)
    for ahead in range(63):
        day = (now + dt.timedelta(days=ahead)).date()
        slot = dt.datetime.combine(day, at, tzinfo=now.tzinfo)
        if matches(day) and slot > now:
            return slot
    raise ValueError(f"schedule {schedule!r} never comes")


def is_due(edition: Edition, state: dict, now: dt.datetime) -> bool:
    """Due if its last scheduled time has passed since it was last made. A Mac
    that was asleep makes it on waking; days missed make one bundle, not
    several. Never made yet: only if the slot was in the last 12 hours, so
    turning the schedule on in the evening doesn't send a paper at once."""
    if not edition.schedule:
        return False
    slot = last_slot(edition.schedule, now)
    last = state.get("scheduled", {}).get(edition.id)
    if last is None:
        return now - slot < dt.timedelta(hours=12)
    return dt.datetime.fromisoformat(last) < slot


# -------------------------------------------------------------------- state


HISTORY = "history.json"     # articles sent, the queue, long reads waiting, schedule runs


def load_state() -> dict:
    """The papers' history (history.json; paper.json before it, read once)."""
    state = {}
    for name in (HISTORY, "paper.json"):
        try:
            state = json.loads((state_dir() / name).read_text())
            break
        except (OSError, ValueError):
            continue
    for key, empty in (("sent", {}), ("queue", []), ("waiting", []), ("scheduled", {}),
                       ("results", {})):
        state.setdefault(key, empty)
    return state


def save_state(state: dict) -> None:
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["sent"] = {u: d for u, d in state["sent"].items() if d >= cutoff}
    path = state_dir() / HISTORY
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(".tmp")
    tmp.write_text(json.dumps(state, indent=1))
    tmp.replace(path)


def norm_url(url: str) -> str:
    """The same article whatever tracking bits are on its link."""
    p = urlparse(url.strip())
    query = [(k, v) for k, v in parse_qsl(p.query)
             if not k.lower().startswith(("utm_", "fbclid", "gclid", "ref", "source", "smid"))]
    host = p.netloc.lower().removeprefix("www.")
    return urlunparse(("https", host, p.path.rstrip("/") or "/", "", urlencode(query), ""))


def queue_add(urls: list[str], edition: str | None) -> int:
    state = load_state()
    have = {norm_url(q["url"]) for q in state["queue"]}
    added = 0
    for url in urls:
        url = url if "://" in url else "https://" + url
        if norm_url(url) not in have:
            state["queue"].append({"url": url, "edition": edition,
                                   "added": dt.date.today().isoformat()})
            have.add(norm_url(url))
            added += 1
    save_state(state)
    return added


# ------------------------------------------------------------------- feeds


@dataclass
class Candidate:
    source: Source
    title: str
    url: str
    published: dt.datetime | None = None
    points: int | None = None
    comments: int | None = None
    discussion: str = ""
    queued: bool = False       # saved by you (rmsend queue)
    waiting: bool = False      # passed on: too long for an earlier paper
    also: list = field(default_factory=list)       # top stories: the other outlets carrying it
    also_urls: list = field(default_factory=list)  # ...and their links
    topics: list = field(default_factory=list)     # the feed's categories for it


def _when(text: str) -> dt.datetime | None:
    text = (text or "").strip()
    if not text:
        return None
    try:
        d = email.utils.parsedate_to_datetime(text)
    except (TypeError, ValueError):
        try:
            d = dt.datetime.fromisoformat(text.replace("Z", "+00:00"))
        except ValueError:
            return None
    return d if d.tzinfo else d.replace(tzinfo=dt.timezone.utc)


def parse_feed(source: Source, xml: bytes) -> list[Candidate]:
    """RSS, RDF or Atom items as candidates."""
    soup = BeautifulSoup(xml, "xml")
    out = []
    for item in soup.find_all(["item", "entry"]):
        title = item.find("title")
        href = ""
        for link in item.find_all("link"):
            if link.get("href") and link.get("rel", "alternate") == "alternate":
                href = link["href"]
                break
            if link.text.strip():
                href = link.text.strip()
                break
        if not href and (guid := item.find("guid")) and guid.text.startswith("http"):
            href = guid.text.strip()
        if not title or not href:
            continue
        date = next((_when(t.text) for t in (item.find(n) for n in
                     ("pubDate", "published", "updated", "date")) if t is not None), None)
        topics = [" ".join((c.get("term") or c.text or "").split())
                  for c in item.find_all("category")]
        out.append(Candidate(source, " ".join(title.text.split()), href, date,
                             topics=[t for t in topics if t]))
    return out


def skipper(source: Source, edition: Edition):
    """skipped(candidate) -> the reason to leave it out, or "" to keep it:
    a title matching a `skip` pattern, or a feed category matching
    `skip_topics` when none matches `keep_topics`."""
    titles = [re.compile(p, re.I) for p in source.skip + edition.skip]
    topics = [re.compile(p, re.I) for p in source.skip_topics + edition.skip_topics]
    keep = [re.compile(p, re.I) for p in source.keep_topics + edition.keep_topics]

    def skipped(c: Candidate) -> str:
        if any(p.search(c.title) for p in titles):
            return "title"
        if any(p.fullmatch(t) for t in c.topics for p in keep):
            return ""
        hit = next((t for t in c.topics for p in topics if p.fullmatch(t)), None)
        return f"topic: {hit}" if hit else ""
    return skipped


def fetch_source(source: Source, session: requests.Session, now: dt.datetime) -> list[Candidate]:
    if source.kind == "hackernews":
        since = int(now.timestamp() - source.days * 86400)
        r = session.get("https://hn.algolia.com/api/v1/search", timeout=20, params={
            "tags": "story", "hitsPerPage": 100,
            "numericFilters": f"created_at_i>{since},points>{source.min_points}"})
        r.raise_for_status()
        hits = sorted(r.json().get("hits", []), key=lambda h: -(h.get("points") or 0))
        return [Candidate(source, h["title"], h["url"], _when(h.get("created_at", "")),
                          h.get("points"), h.get("num_comments"),
                          f"https://news.ycombinator.com/item?id={h['objectID']}")
                for h in hits if h.get("url")]  # text-only posts (Ask HN...) have no article
    r = session.get(source.url, timeout=20)
    r.raise_for_status()
    found = parse_feed(source, r.content)
    return sorted(found, key=lambda c: c.published or now, reverse=True)


def _words(title: str) -> set[str]:
    return {w for w in re.findall(r"\w+", title.lower()) if len(w) > 3}


def same_story(a: str, b: str) -> bool:
    wa, wb = _words(a), _words(b)
    if len(wa) < 4 or len(wb) < 4:
        return False
    return len(wa & wb) / len(wa | wb) >= 0.5


def candidates(edition: Edition, cat: Catalog, session: requests.Session, state: dict,
               now: dt.datetime, report=print) -> list[Candidate]:
    """In the order they should be tried: your queue, then (for long-read
    editions) articles passed on as too long for an earlier paper, then the
    sources in turn (each one's best first)."""
    sent = state["sent"]
    queued = [Candidate(Source("queue", "Saved for later", max_age_days=1e9), q["url"],
                        q["url"], queued=True)
              for q in state["queue"] if q.get("edition") in (None, *edition.id.split("+"))]
    waiting_urls = {norm_url(w["url"]) for w in state.get("waiting", [])}
    if edition.long_reads:
        fits = lambda w: (edition.min_minutes * WPM <= w["words"] <= edition.longest * WPM)  # noqa: E731
        queued += [Candidate(Source("waiting", w["source"], max_age_days=1e9, limit=10**6),
                             w["title"], w["url"], waiting=True)
                   for w in state.get("waiting", [])
                   if fits(w) and norm_url(w["url"]) not in sent]
    lists = []
    for sid in edition.sources:
        source = cat.sources[sid]
        try:
            found = fetch_source(source, session, now)
        except (requests.RequestException, ValueError) as exc:
            report(f"! {source.name}: {exc}")
            continue
        skipped = skipper(source, edition)
        fresh = [c for c in found
                 if norm_url(c.url) not in sent and norm_url(c.url) not in waiting_urls
                 and not skipped(c)
                 and (c.published is None
                      or now - c.published <= dt.timedelta(
                          days=edition.max_age_days or source.max_age_days))]
        lists.append(fresh)
    order: list[Candidate] = list(queued)
    depth = max((len(lst) for lst in lists), default=0)
    for i in range(depth):
        for lst in lists:
            if i < len(lst):
                order.append(lst[i])
    seen_urls: set[str] = set()
    kept: list[Candidate] = []
    for c in order:
        key = norm_url(c.url)
        if key in seen_urls or any(same_story(c.title, k.title) for k in kept if not c.queued):
            continue
        seen_urls.add(key)
        kept.append(c)
    return kept


# ---------------------------------------------------------------- articles


@dataclass
class Article:
    candidate: Candidate
    clip: webclip.Clip
    words: int
    translated: bool = False
    title_en: str = ""         # bilingual: the English title, shown under the original
    image_url: str = ""        # the page's preview picture (for the cover)
    summary: str = ""          # for the briefing

    @property
    def minutes(self) -> int:
        return max(1, round(self.words / WPM))


END_OF_FREE = re.compile(
    r"^#+\s*(this post is for paid subscribers|keep reading with a \d+-day free trial"
    r"|this (post|episode) is for paid subscribers)\b", re.I | re.M)
FURNITURE = re.compile(r"^#+\s*(discussion about this (post|video|episode|podcast)\b|ready for more\?)",
                       re.I | re.M)


def tidy_body(body: str, title: str) -> str:
    """Drop a repeated title or standfirst (sites often put the summary in the
    page twice), and what follows a newsletter's comments heading. A post cut
    off at a paywall says where the free part ends."""
    if m := FURNITURE.search(body):
        body = body[:m.start()]
    if m := END_OF_FREE.search(body):
        body = body[:m.start()].rstrip() + ("\n\n*The rest of this post is for paid "
                                            "subscribers; the free part ends here.*")
    blocks = [b for b in re.split(r"\n{2,}", body.strip()) if b.strip()]
    out: list[str] = []
    for b in blocks:
        flat = " ".join(b.split()).strip("*_# ")
        if out and flat == " ".join(out[-1].split()).strip("*_# "):
            continue
        if not out and flat.lower() == title.lower().strip():
            continue
        out.append(b)
    return "\n\n".join(out)


def shrink_images(folder: Path, max_px: int = IMAGE_PX) -> None:
    """Photos straight from news sites are often 2000-4000 px wide: shrink
    them to what the screen can show, which keeps the bundle small."""
    if not folder.is_dir():
        return
    for f in folder.iterdir():
        if f.suffix.lower() not in (".jpg", ".jpeg", ".png", ".webp"):
            continue
        try:
            with Image.open(f) as im:
                if im.width <= max_px:
                    continue
                im.load()
                small = im.resize((max_px, round(im.height * max_px / im.width)), Image.LANCZOS)
        except (OSError, ValueError):
            continue
        if f.suffix.lower() in (".jpg", ".jpeg"):
            small.convert("RGB").save(f, "JPEG", quality=85)
        else:
            small.save(f)


def clean_title(title: str, source: str, url: str) -> str:
    """Drop the site's name from the end of a headline: "Essay | Aeon Essays",
    "Love (Stanford Encyclopedia of Philosophy)", "Story - BBC News"."""
    host = urlparse(url).netloc.lower().removeprefix("www.").split(".")[0]
    names = {w for w in re.findall(r"[a-z]{4,}", f"{source} {host}".lower())} | {host}

    def is_site(part: str) -> bool:
        words = set(re.findall(r"[a-z]{4,}", part.lower()))
        return (bool(words & names) or host in re.findall(r"[a-z0-9]+", part.lower())
                or part.lower().replace(" ", "") == host)

    t = title.strip()
    for _ in range(2):
        m = re.fullmatch(r"(.{2,}?)\s*\(([^()]{3,60})\)", t)
        if m and is_site(m[2]):
            t = m[1].strip()
            continue
        m = re.fullmatch(r"(.{12,}?)\s+(?:\||–|—|-|·)\s+([^|–—·]{2,60})", t)
        if m and (is_site(m[2]) or (" | " in t and len(m[2].split()) <= 4)):
            t = m[1].strip()
            continue
        break
    return t


def clip(c: Candidate, session: requests.Session, work: Path) -> Article | None:
    html, final = webclip.fetch(c.url, session, 30)
    page = webclip.parse_page(html, final, keep_data_images=True)
    webclip.download_images(page.article, final, work / "attachments", work, session, 30,
                            page.svgs)
    result = page.finish()
    result.title = clean_title(result.title or c.title, c.source.name, final)
    if c.queued:
        c.title = result.title or c.title
    result.body = tidy_body(result.body, result.title)
    words = len(re.findall(r"\w+", result.body))
    if words < MIN_WORDS:
        return None
    from .cover import lead_image_url
    return Article(c, result, words, image_url=lead_image_url(html, final))


def choose(order: list[Candidate], minutes: int, fetch, report=print, *, longest: int = 0,
           shortest: int = 0, pass_up_to: int = 0) -> tuple[list[Article], list[Article]]:
    """Fill the reading time in order; returns (picked, passed on).

    - Saved articles (rmsend queue) always come, whatever their length.
    - Any other article must fit the time left (with 15% slack) and be no
      longer than `longest` minutes (or its source's max_minutes) and no
      shorter than `shortest`.
    - An article too long here but no longer than `pass_up_to` minutes is
      passed on, for a long-read edition to take later.
    - A source's articles stop at its limit."""
    budget = minutes * WPM
    picked: list[Article] = []
    passed: list[Article] = []
    used = 0
    per_source: dict[str, int] = {}
    tries = 0
    max_tries = max(MAX_TRIES, minutes * 20 // 45)
    for c in order:
        if not c.queued and (budget - used < 150 or tries >= max_tries):
            break
        if not c.queued and per_source.get(c.source.id, 0) >= c.source.limit:
            continue
        tries += 1
        try:
            art = fetch(c)
        except (requests.RequestException, ValueError, OSError) as exc:
            report(f"! skipped {c.title[:60]} ({exc})")
            continue
        if art is None:
            report(f"! skipped {c.title[:60]} (too short: a teaser or paywall)")
            continue
        if not c.queued:
            cap = c.source.max_minutes or longest
            if cap and art.minutes > cap:
                if pass_up_to > cap and art.minutes <= pass_up_to and not c.waiting:
                    passed.append(art)
                    report(f"> {c.source.name}: {art.clip.title[:60]} ({art.minutes} min) "
                           "saved for a long-read paper")
                else:
                    report(f"! skipped {art.clip.title[:60]} ({art.minutes} min: too long)")
                continue
            if art.minutes < shortest:
                continue
            if used + art.words > budget * 1.15:
                continue
        picked.append(art)
        used += art.words
        if not c.queued:
            per_source[c.source.id] = per_source.get(c.source.id, 0) + 1
        report(f"+ {c.source.name}: {art.clip.title[:70]} ({art.minutes} min)")
    return picked, passed


# ------------------------------------------------------------- translation

TRANSLATE_PROMPT = (
    "Translate each numbered block below from {lang} into English. Keep the Markdown "
    "(links, emphasis, lists) and the numbers as they are. Answer with every block, each "
    "starting with its marker [[n]], and nothing else.\n\n{blocks}")
LANGS = {"es": "Spanish", "pt": "Portuguese", "fr": "French", "de": "German", "it": "Italian",
         "hi": "Hindi"}


def _translatable(block: str) -> bool:
    b = block.strip()
    return bool(b) and not b.startswith(("![", "```", "~~~", "<", "|")) and re.search(r"[^\W\d_]{3}", b)


def translate_blocks(blocks: list[str], lang: str, ask, max_words: int = 500) -> list[str | None]:
    """English for each block (None where the model gave none). ask(prompt)
    returns the model's answer. Blocks go in groups of about max_words."""
    out: list[str | None] = [None] * len(blocks)
    todo = [i for i, b in enumerate(blocks) if _translatable(b)]
    groups, cur, n = [], [], 0
    for i in todo:
        w = len(blocks[i].split())
        if cur and n + w > max_words:
            groups.append(cur)
            cur, n = [], 0
        cur.append(i)
        n += w
    if cur:
        groups.append(cur)
    for group in groups:
        text = "\n\n".join(f"[[{k + 1}]] {blocks[i]}" for k, i in enumerate(group))
        answer = ask(TRANSLATE_PROMPT.format(lang=LANGS.get(lang, lang), blocks=text))
        answer = re.sub(r"<think>.*?</think>", "", answer, flags=re.S)
        for m in re.finditer(r"\[\[(\d+)\]\]\s*(.*?)(?=\[\[\d+\]\]|\Z)", answer, re.S):
            k = int(m[1]) - 1
            if 0 <= k < len(group) and m[2].strip():
                out[group[k]] = m[2].strip()
    return out


def translate_article(art: Article, mode: str, ask) -> None:
    """mode "en": English only; "bilingual": each paragraph, then its English
    as a quote under it."""
    lang = art.candidate.source.language
    blocks = [b for b in re.split(r"\n{2,}", art.clip.body) if b.strip()]
    english = translate_blocks([art.clip.title] + blocks, lang, ask)
    title, english = english[0], english[1:]
    body = []
    def same(a: str, b: str) -> bool:  # names, links: nothing to translate
        return " ".join(a.split()).lower() == " ".join(b.split()).lower()

    for orig, eng in zip(blocks, english):
        if mode == "en":
            body.append(eng or orig)
        else:
            body.append(orig)
            if eng and not same(orig, eng):
                body.append("\n".join("> " + line if line else ">" for line in eng.splitlines()))
    art.clip.body = "\n\n".join(body)
    if title and not same(title, art.clip.title):
        if mode == "en":
            art.clip.title = title
        else:
            art.title_en = title
    art.translated = any(english)


def llm_asker(cfg):
    """ask(prompt) -> text, from the local model in the config (the same
    server that reads handwriting), or None if it isn't running."""
    from . import model_server
    if not model_server.ensure(cfg, report=lambda m: print(f"  {m}")):
        return None
    return cfg.model(timeout=600).complete


# ------------------------------------------------------------------ bundle


def _demote(md: str, levels: int = 1) -> str:
    """Article headings sit under the article's own title (and its part)."""
    out, fence = [], False
    for line in md.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and re.match(r"#{1,5} ", line):
            line = ("#" * levels + line) if line.index(" ") + levels <= 6 else line
        out.append(line)
    return "\n".join(out)


def _byline(art: Article) -> str:
    c, clip_ = art.candidate, art.clip
    authors = [a for a in clip_.authors if a.lower() != c.source.name.lower()]
    when = c.published.strftime("%b %-d") if c.published else (clip_.published or "")
    source = urlparse(clip_.url).netloc.removeprefix("www.") if c.queued else c.source.name
    parts = [source, ", ".join(authors), when, f"{art.minutes} min read"]
    if art.translated:
        parts.append("translated by your local model")
    line = "*" + " · ".join(p for p in parts if p) + "*"
    if c.points:
        line += f" · [{c.points} points, {c.comments} comments on HN]({c.discussion})"
    return line


def split_sittings(articles: list[Article], per: int) -> list[list[Article]]:
    """Articles grouped into sittings of about `per` minutes: never splitting
    an article, keeping the sittings even, and putting a source's articles in
    different sittings where it can. Each sitting keeps the paper's order."""
    # An article of most of a sitting or more is a sitting of its own; the
    # rest are shared out evenly.
    big = [i for i, a in enumerate(articles) if a.minutes >= 0.8 * per]
    rest = [i for i in range(len(articles)) if i not in big]
    left = sum(articles[i].minutes for i in rest)
    # as many sittings as brings each nearest to `per`
    n = min(range(1, len(rest) + 1), key=lambda k: abs(left / k - per)) if rest else 0
    parts: list[list[int]] = [[] for _ in range(n)]
    loads = [0] * n
    for i in sorted(rest, key=lambda k: -articles[k].words):
        src = articles[i].candidate.source.id
        free = [p for p in range(n) if all(articles[k].candidate.source.id != src for k in parts[p])]
        p = min(free or range(n), key=lambda q: loads[q])
        parts[p].append(i)
        loads[p] += articles[i].minutes
    parts = sorted([sorted(p) for p in parts if p] + [[i] for i in big], key=lambda p: p[0])
    return [[articles[k] for k in p] for p in parts]


def _contents_line(i: int, a: Article) -> str:
    c = a.candidate
    where = urlparse(a.clip.url).netloc.removeprefix("www.") if c.queued else c.source.name
    extra = f" · {c.points} points on HN" if c.points else ""
    return f"{i}. [{a.clip.title}](#a{i})  \n   {where} · {a.minutes} min{extra}"


def _article_block(i: int, a: Article, level: int) -> list[str]:
    return [f"{'#' * level} {a.clip.title} {{#a{i}}}", "",
            *([f"*{a.title_en}*", ""] if a.title_en else []),
            _byline(a) + "  ", f"<{a.clip.url}>", "",
            _demote(a.clip.body, level)]


PAGEBREAK = ["", "```{=typst}", "#pagebreak()", "```", ""]


def _where(a: Article) -> str:
    c = a.candidate
    return urlparse(a.clip.url).netloc.removeprefix("www.") if c.queued else c.source.name


def _briefing_item(rank: int, a: Article, link: int | None) -> list[str]:
    """One story in the briefing: headline, summary, who reported it, and a
    link to the article further back (or to the site, without articles)."""
    also = a.candidate.also
    who = _where(a) + (f" · also {', '.join(also[:2])}" + (f" + {len(also) - 2} more" if len(also) > 2 else "")
                       if also else "")
    read = f"[Read →](#a{link})" if link else f"[Read at {_where(a)}](<{a.clip.url}>)"
    return [f"### {rank}. {a.clip.title} {{#s{rank}}}", "", a.summary or "", "",
            f"*{who} · {a.minutes} min* · {read}", ""]


def bundle_markdown(articles: list[Article], *, notice: str = "", sitting: int = 0,
                    briefing: bool = False, articles_too: bool = True) -> str:
    """The paper as Markdown: a contents page, then the articles, each on a
    new page. With `sitting` minutes, articles are grouped into parts read in
    one sitting each: the contents list them by part, each part opens on its
    own heading (in the device's table of contents) and ends saying what's next.

    With `briefing`, a summary of each article (Article.summary) takes the
    contents' place, in the paper's order, each linking to its article; each
    article ends with a link back to its summary. Without `articles_too`,
    the paper is the briefing alone, linking to the sites."""
    total = sum(a.words for a in articles)
    groups = split_sittings(articles, sitting) if sitting and articles_too else [articles]
    rank_of = {id(a): r for r, a in enumerate(articles, 1)}
    if briefing:
        brief_min = max(1, round(sum(len(a.summary.split()) for a in articles) / WPM))
        head = f"*{len(articles)} stories · briefing about {brief_min} min"
        head += f" · articles about {round(total / WPM)} min" if articles_too else ""
    else:
        head = f"*{len(articles)} articles · about {round(total / WPM)} minutes"
    if len(groups) > 1:
        head += f" · {len(groups)} sittings of about {sitting} minutes"
    # The device's table of contents lists parts and articles, not every
    # heading inside the articles.
    deepest = 2 if len(groups) > 1 else 1
    hide = ", ".join(f"heading.where(level: {lvl})" for lvl in range(deepest + 1, 7))
    parts = ["```{=typst}", f"#show selector.or({hide}): set heading(bookmarked: false)", "```",
             "", head + "*"]
    if notice:
        parts += ["", f"*{notice}*"]
    numbered: list[list[tuple[int, Article]]] = []
    n = 0
    for g in groups:
        numbered.append([(n + k + 1, a) for k, a in enumerate(g)])
        n += len(g)
    number_of = {id(a): i for g in numbered for i, a in g}
    minutes = [sum(a.minutes for _, a in g) for g in numbered]
    if briefing:
        parts += ["", "## Briefing", ""]
        for r, a in enumerate(articles, 1):
            parts += _briefing_item(r, a, number_of[id(a)] if articles_too else None)
        if not articles_too:
            return "\n".join(parts)
    else:
        parts += ["", "## Contents", ""]
        for p, g in enumerate(numbered, 1):
            if len(groups) > 1:
                parts += ["", f"**[Part {p} · about {minutes[p - 1]} min](#p{p})**", ""]
            parts += [_contents_line(i, a) for i, a in g]
    for p, g in enumerate(numbered, 1):
        for k, (i, a) in enumerate(g):
            parts += PAGEBREAK
            if len(groups) > 1:
                if k == 0:
                    parts += [f"# Part {p} · about {minutes[p - 1]} min {{#p{p}}}", ""]
                parts += _article_block(i, a, 2)
            else:
                parts += _article_block(i, a, 1)
            if briefing:
                parts += ["", f"[← Back to the briefing](#s{rank_of[id(a)]})"]
        if len(groups) > 1:
            nxt = (f"Next: part {p + 1}, about {minutes[p]} min." if p < len(groups)
                   else "That's the whole paper.")
            parts += ["", "---", "", f"*End of part {p}. {nxt}*"]
    return "\n".join(parts)


def article_pages(pdf: Path, count: int) -> list[tuple[int, int]]:
    """(first, last) page of each article, 0-based, from the contents links
    (named a1, a2, ...; a title over two lines has a link on each)."""
    import pymupdf
    with pymupdf.open(pdf) as doc:
        found: dict[str, int] = {}
        for page in doc:
            for link in page.get_links():
                name = link.get("nameddest") or ""
                if re.fullmatch(r"a\d+", name) and link.get("page", -1) >= 0:
                    found.setdefault(name, link["page"])
            if len(found) >= count:
                break
        last = doc.page_count - 1
    starts = [found.get(f"a{i}") for i in range(1, count + 1)]
    if None in starts:  # links missing: one range for everything
        return [(0, last)] * count
    ends = [s - 1 for s in starts[1:]] + [last]
    return list(zip(starts, ends))


def doc_name(edition: Edition, day: dt.date, settings: Settings | None = None) -> str:
    """The paper's name: the edition's `name`, else [paper] name, with {year},
    {month}, {day}, {date} (2026-12-29), {month_name} and {title} filled in."""
    pattern = edition.name or (settings or Settings()).name
    try:
        name = pattern.format(year=f"{day.year}", month=f"{day.month:02d}", day=f"{day.day:02d}",
                              date=day.isoformat(), month_name=day.strftime("%B"),
                              title=edition.title)
    except (KeyError, IndexError, ValueError) as exc:
        raise ValueError(f"name {pattern!r}: use {{year}}, {{month}}, {{day}}, {{date}}, "
                         f"{{month_name}} or {{title}} ({exc})") from None
    name = re.sub(r'[\\/:*?"<>|]', "-", name).strip()
    if not name:
        raise ValueError(f"name {pattern!r} gives an empty name")
    return name


def save_manifest(name: str, edition: Edition, articles: list[Article], pages, work: Path,
                  doc_id: str = "") -> Path:
    """What pull needs to file highlights under each article: its page range
    and the article as a Markdown note (pictures kept beside it). Kept in
    papers/ID (papers made before ids: papers/NAME)."""
    folder = state_dir() / "papers" / (doc_id or name)
    if folder.exists():
        shutil.rmtree(folder)
    folder.mkdir(parents=True)
    if (work / "attachments").is_dir():
        shutil.copytree(work / "attachments", folder / "attachments")
    items = []
    for a, (first, last) in zip(articles, pages):
        a.clip.tags = list(dict.fromkeys([*a.clip.tags, "daily-paper"]))
        items.append({"title": a.clip.title, "url": a.clip.url, "source": a.candidate.source.name,
                      "first_page": first, "last_page": last,
                      "note": webclip.render(a.clip)})
    data = {"id": doc_id, "name": name, "edition": edition.id, "made": dt.datetime.now().isoformat(),
            "articles": items}
    (folder / "manifest.json").write_text(json.dumps(data, indent=1, ensure_ascii=False))
    _prune_manifests()
    return folder


def _prune_manifests() -> None:
    root = state_dir() / "papers"
    cutoff = time.time() - KEEP_DAYS * 86400
    for d in root.iterdir() if root.is_dir() else []:
        if d.is_dir() and d.stat().st_mtime < cutoff:
            shutil.rmtree(d, ignore_errors=True)


def find_manifest(pdf_subject: str) -> dict | None:
    """The manifest named in a paper's PDF subject: "rmsend-paper:ID", or
    "rmsend-paper:NAME" for papers made before ids."""
    if not pdf_subject.startswith("rmsend-paper:"):
        return None
    folder = state_dir() / "papers" / pdf_subject.split(":", 1)[1]
    try:
        data = json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError):
        return None
    data["folder"] = str(folder)
    return data


def _reading_time(minutes: int) -> str:
    if minutes < 90:
        return f"{minutes} min"
    hours = round(minutes / 30) / 2
    return f"about {hours:g} hours"


def make_cover(edition: Edition, articles: list[Article], day: dt.date, session, work: Path,
               device, report=print) -> Path:
    """The cover page (Typst) in work/cover; see cover.py."""
    from . import cover
    total = sum(a.minutes for a in articles)
    sittings = len(split_sittings(articles, edition.sitting_minutes)) if edition.sitting_minutes else 0
    noun = "stories" if edition.rank == "coverage" else "articles"
    if not edition.articles:
        total = max(1, round(sum(len(a.summary.split()) for a in articles) / WPM))
    right = f"{len(articles)} {noun} · "
    right += f"{sittings} sittings · {_reading_time(total)}" if sittings > 1 else _reading_time(total)
    left = (day.strftime("%B %Y") if edition.schedule.lower().startswith("monthly")
            else day.strftime("%A, %B %-d, %Y"))
    kind = edition.cover
    urls = [a.image_url for a in articles][:12]  # a cover shows nine at most
    pics = cover.fetch_pictures(urls, session, report)
    stories = [cover.Story(a.clip.title, a.candidate.source.name if not a.candidate.queued
                           else urlparse(a.clip.url).netloc.removeprefix("www."), a.minutes)
               for a in articles]
    typ = cover.build(kind, edition.masthead or edition.title,
                      cover.colour_for(edition.id, edition.colour), left, right,
                      stories, pics, work / "cover", device)
    path = work / "cover" / "cover.typ"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(typ)
    report(f"  cover: {kind}, {len(pics)} pictures")
    return path.resolve()


@dataclass
class Made:
    pdf: Path
    articles: list[Article]
    passed: list[Article]       # too long here: saved for a long-read edition
    id: str = ""                # in the PDF's subject ("rmsend-paper:ID") and sent.json
    name: str = ""


def pass_up_to(edition: Edition, cat: Catalog) -> int:
    """The longest article some other long-read edition would take (0: none)."""
    own = set(edition.id.split("+"))
    return max((e.longest for e in cat.editions.values() if e.long_reads and e.id not in own),
               default=0)


def make(edition: Edition, cat: Catalog, cfg, work: Path, *, translate: str | None = None,
         minutes: int | None = None, session=None, now: dt.datetime | None = None,
         summaries: bool | None = None, report=print) -> Made | None:
    """Build one bundle PDF in cfg's output folder; None if nothing to read."""
    from . import devices, ink, render

    now = now or dt.datetime.now(dt.timezone.utc)
    session = session or webclip.new_session()
    work.mkdir(parents=True, exist_ok=True)
    state = load_state()
    if edition.rank == "coverage":
        from . import headlines
        articles = headlines.pick(edition, cat, session, state, now,
                                  lambda c: clip(c, session, work), report)
        passed: list[Article] = []
    else:
        order = candidates(edition, cat, session, state, now, report)
        articles, passed = choose(order, minutes or edition.minutes,
                                  lambda c: clip(c, session, work), report,
                                  longest=edition.longest, shortest=edition.min_minutes,
                                  pass_up_to=pass_up_to(edition, cat))
    if not articles:
        return None
    shrink_images(work / "attachments")

    mode = translate or edition.translate
    notice = ""
    foreign = [a for a in articles if a.candidate.source.language != "en"]
    if mode != "off" and foreign:
        ask = llm_asker(cfg)
        if ask is None:
            notice = (f"Not translated: no local model at {cfg.ocr_url}. Start LM Studio or "
                      "llama-server, or set model_start in the config, to have these articles "
                      "in English.")
            report("! " + notice)
        else:
            for a in foreign:
                report(f"  translating {a.clip.title[:60]}...")
                try:
                    translate_article(a, mode, ask)
                except Exception as exc:  # noqa: BLE001 - a failed translation keeps the original
                    report(f"! not translated ({exc})")

    briefing = wants_summaries(edition, cat.settings, summaries)
    if briefing:
        notice = " ".join(x for x in (notice, add_summaries(articles, cfg, report)) if x)

    day = now.astimezone().date()
    name = doc_name(edition, day, cat.settings)
    title = f"{edition.title} Paper — {day.strftime('%a %b %-d, %Y')}"
    body = bundle_markdown(articles, notice=notice, sitting=edition.sitting_minutes,
                           briefing=briefing, articles_too=edition.articles)
    device = devices.get(cfg.device)
    cover_file = None
    if edition.cover != "off":
        try:
            cover_file = make_cover(edition, articles, day, session, work, device, report)
        except Exception as exc:  # noqa: BLE001 - a paper without a cover beats no paper
            report(f"! no cover ({exc})")
    from .sent import new_id
    doc_id = new_id()
    doc = render.Doc(title=title, body=body, resource_dir=work,
                     subject=f"rmsend-paper:{doc_id}", cover_file=cover_file)
    cfg.output_path.mkdir(parents=True, exist_ok=True)
    out = cfg.output_path / f"{name}.pdf"
    render.to_pdf(doc, out, device=device)
    if cfg.ink != "normal":
        tmp = work / "ink.pdf"
        ink.enhance(out, tmp, cfg.ink)
        shutil.copyfile(tmp, out)
    if edition.articles:  # a briefing alone has no article pages to file highlights under
        save_manifest(name, edition, articles, article_pages(out, len(articles)), work, doc_id)
    return Made(out, articles, passed, doc_id, name)


def add_summaries(articles: list[Article], cfg, report=print) -> str:
    """Article.summary for each, from the local model, or each article's
    opening lines without one. Returns a notice for the paper ("" if none)."""
    from . import headlines
    ask = llm_asker(cfg)
    if ask is None:
        for a in articles:
            a.summary = headlines.lede(a.clip.body)
        notice = (f"Summaries are each article's opening lines: no local model at {cfg.ocr_url} "
                  "was running.")
        report("! " + notice)
        return notice
    failed = 0
    for n, a in enumerate(articles, 1):
        report(f"  summarising {n}/{len(articles)}: {a.clip.title[:50]}")
        try:
            a.summary = headlines.summarise(a, ask)
        except Exception as exc:  # noqa: BLE001 - its opening lines instead
            failed += 1
            report(f"! no summary ({exc})")
            a.summary = headlines.lede(a.clip.body)
    return (f"{failed} summaries are the article's opening lines: the local model failed on them."
            if failed else "")


def mark_sent(articles: list[Article], edition: Edition, passed: list[Article] = ()) -> None:
    """After a paper was sent: remember its links, take its saved and
    passed-on articles off their lists, and keep the ones it passed on."""
    state = load_state()
    today = dt.date.today().isoformat()
    for a in articles:
        for url in (a.candidate.url, a.clip.url, *a.candidate.also_urls):
            state["sent"][norm_url(url)] = today
    done = {norm_url(a.candidate.url) for a in articles}
    state["queue"] = [q for q in state["queue"] if norm_url(q["url"]) not in done]
    waiting = [w for w in state.get("waiting", []) if norm_url(w["url"]) not in done]
    have = {norm_url(w["url"]) for w in waiting}
    for a in passed:
        if norm_url(a.candidate.url) not in have:
            waiting.append({"url": a.candidate.url, "title": a.clip.title,
                            "source": a.candidate.source.name, "words": a.words,
                            "added": today})
    cutoff = (dt.date.today() - dt.timedelta(days=WAIT_DAYS)).isoformat()
    state["waiting"] = [w for w in waiting if w["added"] >= cutoff]
    save_state(state)


def describe(cat: Catalog, out=sys.stdout) -> None:
    for e in sorted(cat.editions.values(), key=lambda e: e.id):
        mark = " (default)" if e.id == cat.settings.default else ""
        when = e.schedule or "on request"
        extra = (["ranked by how many outlets carry each story"] if e.rank == "coverage"
                 else [f"articles up to {e.longest} min"])
        if wants_summaries(e, cat.settings):
            extra.append("briefing up front" if e.articles else "briefing only")
        if e.min_minutes:
            extra.append(f"at least {e.min_minutes} min")
        if e.sitting_minutes:
            extra.append(f"in {e.sitting_minutes}-min sittings")
        if e.long_reads:
            extra.append("takes passed-on long reads")
        if e.translate != "off":
            extra.append(f"translate {e.translate}")
        size = f"top {e.top or 20}" if e.rank == "coverage" else f"{e.minutes} min"
        print(f"{e.id}{mark}: {e.title}, {size}, {when} ({', '.join(extra)})", file=out)
        for sid in e.sources:
            s = cat.sources[sid]
            lang = f" [{s.language}]" if s.language != "en" else ""
            print(f"    {sid:20} {s.name}{lang}", file=out)
    spare = sorted(set(cat.sources) - {s for e in cat.editions.values() for s in e.sources})
    if spare:
        print("other sources: " + ", ".join(spare), file=out)
