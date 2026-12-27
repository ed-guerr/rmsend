"""rmsend paper: a daily bundle of articles from news feeds, as one PDF.

An *edition* (tech, world, india, mexico, or your own) names its sources, how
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
    max_age_days: float = 2
    limit: int = 3             # most articles from this source in one bundle
    skip: list[str] = field(default_factory=list)   # title patterns (regex, any case)


@dataclass
class Edition:
    id: str
    title: str = ""
    sources: list[str] = field(default_factory=list)
    minutes: int = 45
    schedule: str = ""         # e.g. "daily 06:00", "weekdays 06:30", "sat 08:00"
    skip: list[str] = field(default_factory=list)
    translate: str = "off"     # off | en | bilingual (non-English sources)


@dataclass
class Settings:
    folder: str = "/Daily"
    default: str = "tech"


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
        editions[eid] = {**editions.get(eid, {}), **e}
    unknown = set(user) - {f.name for f in fields(Settings)}
    if unknown:
        raise ValueError(f"[paper]: unknown setting(s): {', '.join(sorted(unknown))}")
    settings = Settings(**user)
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
        translate=next((e.translate for e in eds if e.translate != "off"), "off"))


# ----------------------------------------------------------------- schedule

DAYS = ["mon", "tue", "wed", "thu", "fri", "sat", "sun"]
DAY_SETS = {"daily": set(range(7)), "weekdays": set(range(5)), "weekends": {5, 6}}


def parse_schedule(text: str) -> tuple[set[int], dt.time]:
    """'daily 06:00', 'weekdays 06:30', 'weekends 08:00', 'mon,thu 07:00'."""
    m = re.fullmatch(r"\s*([a-z,]+)\s+(\d{1,2}):(\d{2})\s*", text.lower())
    if not m:
        raise ValueError(f"schedule {text!r}: write it like 'daily 06:00' or 'mon,thu 07:00'")
    days: set[int] = set()
    for word in m[1].split(","):
        if word in DAY_SETS:
            days |= DAY_SETS[word]
        elif word[:3] in DAYS:
            days.add(DAYS.index(word[:3]))
        else:
            raise ValueError(f"schedule {text!r}: unknown day {word!r}")
    hour, minute = int(m[2]), int(m[3])
    if hour > 23 or minute > 59:
        raise ValueError(f"schedule {text!r}: no such time")
    return days, dt.time(hour, minute)


def last_slot(schedule: str, now: dt.datetime) -> dt.datetime:
    """The most recent scheduled time at or before now."""
    days, at = parse_schedule(schedule)
    for back in range(8):
        day = (now - dt.timedelta(days=back)).date()
        slot = dt.datetime.combine(day, at, tzinfo=now.tzinfo)
        if day.weekday() in days and slot <= now:
            return slot
    raise ValueError(f"schedule {schedule!r} never comes")


def next_slot(schedule: str, now: dt.datetime) -> dt.datetime:
    days, at = parse_schedule(schedule)
    for ahead in range(8):
        day = (now + dt.timedelta(days=ahead)).date()
        slot = dt.datetime.combine(day, at, tzinfo=now.tzinfo)
        if day.weekday() in days and slot > now:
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


def load_state() -> dict:
    try:
        state = json.loads((state_dir() / "paper.json").read_text())
    except (OSError, ValueError):
        state = {}
    for key, empty in (("sent", {}), ("queue", []), ("scheduled", {}), ("results", {})):
        state.setdefault(key, empty)
    return state


def save_state(state: dict) -> None:
    cutoff = (dt.date.today() - dt.timedelta(days=KEEP_DAYS)).isoformat()
    state["sent"] = {u: d for u, d in state["sent"].items() if d >= cutoff}
    path = state_dir() / "paper.json"
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(json.dumps(state, indent=1))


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
    queued: bool = False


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
        out.append(Candidate(source, " ".join(title.text.split()), href, date))
    return out


def fetch_source(source: Source, session: requests.Session, now: dt.datetime) -> list[Candidate]:
    if source.kind == "hackernews":
        since = int(now.timestamp() - 36 * 3600)
        r = session.get("https://hn.algolia.com/api/v1/search", timeout=20, params={
            "tags": "story", "hitsPerPage": 60,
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
    """In the order they should be tried: your queue, then the sources in
    turn (each one's best first)."""
    sent = state["sent"]
    queued = [Candidate(Source("queue", "Saved for later", max_age_days=1e9), q["url"],
                        q["url"], queued=True)
              for q in state["queue"] if q.get("edition") in (None, *edition.id.split("+"))]
    lists = []
    for sid in edition.sources:
        source = cat.sources[sid]
        try:
            found = fetch_source(source, session, now)
        except (requests.RequestException, ValueError) as exc:
            report(f"! {source.name}: {exc}")
            continue
        skip = [re.compile(p, re.I) for p in source.skip + edition.skip]
        fresh = [c for c in found
                 if norm_url(c.url) not in sent
                 and not any(p.search(c.title) for p in skip)
                 and (c.published is None
                      or now - c.published <= dt.timedelta(days=source.max_age_days))]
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

    @property
    def minutes(self) -> int:
        return max(1, round(self.words / WPM))


def tidy_body(body: str, title: str) -> str:
    """Drop a repeated title or standfirst: sites often put the summary in the
    page twice."""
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


def clip(c: Candidate, session: requests.Session, work: Path) -> Article | None:
    html, final = webclip.fetch(c.url, session, 30)
    page = webclip.parse_page(html, final, keep_data_images=True)
    webclip.download_images(page.article, final, work / "attachments", work, session, 30,
                            page.svgs)
    result = page.finish()
    if c.queued:
        c.title = result.title or c.title
    result.body = tidy_body(result.body, result.title)
    words = len(re.findall(r"\w+", result.body))
    if words < MIN_WORDS:
        return None
    return Article(c, result, words)


def choose(order: list[Candidate], minutes: int, fetch, report=print) -> list[Article]:
    """Fill the reading time in order. Saved articles always come; a source's
    articles stop at its limit; an article that would run well over the time
    left is passed over for a shorter one further down."""
    budget = minutes * WPM
    picked: list[Article] = []
    used = 0
    per_source: dict[str, int] = {}
    tries = 0
    for c in order:
        if not c.queued and (budget - used < 150 or tries >= MAX_TRIES):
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
        if not c.queued and picked and used + art.words > budget * 1.15:
            continue
        picked.append(art)
        used += art.words
        if not c.queued:
            per_source[c.source.id] = per_source.get(c.source.id, 0) + 1
        report(f"+ {c.source.name}: {art.clip.title[:70]} ({art.minutes} min)")
    return picked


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
    from .ocr import Ocr
    model = Ocr(cfg.ocr_url, cfg.ocr_model, cfg.ocr_api_key_env, timeout=600)
    if not model.available():
        return None
    return model.complete


# ------------------------------------------------------------------ bundle


def _demote(md: str) -> str:
    """Article headings sit under the article's own title."""
    out, fence = [], False
    for line in md.splitlines():
        if line.lstrip().startswith(("```", "~~~")):
            fence = not fence
        if not fence and re.match(r"#{1,5} ", line):
            line = "#" + line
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


def bundle_markdown(articles: list[Article], *, notice: str = "") -> str:
    total = sum(a.words for a in articles)
    parts = [f"*{len(articles)} articles · about {round(total / WPM)} minutes*"]
    if notice:
        parts += ["", f"*{notice}*"]
    parts += ["", "## Contents", ""]
    for i, a in enumerate(articles, 1):
        c = a.candidate
        where = urlparse(a.clip.url).netloc.removeprefix("www.") if c.queued else c.source.name
        extra = f" · {c.points} points on HN" if c.points else ""
        parts.append(f"{i}. [{a.clip.title}](#a{i})  \n   {where} · {a.minutes} min{extra}")
    for i, a in enumerate(articles, 1):
        parts += ["", "```{=typst}", "#pagebreak()", "```", "",
                  f"# {a.clip.title} {{#a{i}}}", "",
                  *([f"*{a.title_en}*", ""] if a.title_en else []),
                  _byline(a) + "  ", f"<{a.clip.url}>", "",
                  _demote(a.clip.body)]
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


def doc_name(edition: Edition, day: dt.date) -> str:
    return f"{edition.title} Paper - {day.isoformat()}"


def save_manifest(name: str, edition: Edition, articles: list[Article], pages, work: Path) -> Path:
    """What pull needs to file highlights under each article: its page range
    and the article as a Markdown note (pictures kept beside it)."""
    folder = state_dir() / "papers" / name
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
    data = {"name": name, "edition": edition.id, "made": dt.datetime.now().isoformat(),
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
    """The manifest named in a bundle's PDF subject ("rmsend-paper:NAME")."""
    if not pdf_subject.startswith("rmsend-paper:"):
        return None
    folder = state_dir() / "papers" / pdf_subject.split(":", 1)[1]
    try:
        data = json.loads((folder / "manifest.json").read_text())
    except (OSError, ValueError):
        return None
    data["folder"] = str(folder)
    return data


def make(edition: Edition, cat: Catalog, cfg, work: Path, *, translate: str | None = None,
         minutes: int | None = None, session=None, now: dt.datetime | None = None,
         report=print) -> tuple[Path, list[Article]] | None:
    """Build one bundle PDF in cfg's output folder; None if nothing to read."""
    from . import devices, ink, render

    now = now or dt.datetime.now(dt.timezone.utc)
    session = session or webclip.new_session()
    work.mkdir(parents=True, exist_ok=True)
    state = load_state()
    order = candidates(edition, cat, session, state, now, report)
    articles = choose(order, minutes or edition.minutes, lambda c: clip(c, session, work), report)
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
                      "llama-server to have these articles in English.")
            report("! " + notice)
        else:
            for a in foreign:
                report(f"  translating {a.clip.title[:60]}...")
                try:
                    translate_article(a, mode, ask)
                except Exception as exc:  # noqa: BLE001 - a failed translation keeps the original
                    report(f"! not translated ({exc})")

    day = now.astimezone().date()
    name = doc_name(edition, day)
    title = f"{edition.title} Paper — {day.strftime('%a %b %-d, %Y')}"
    doc = render.Doc(title=title, body=bundle_markdown(articles, notice=notice),
                     resource_dir=work, subject=f"rmsend-paper:{name}")
    cfg.output_path.mkdir(parents=True, exist_ok=True)
    out = cfg.output_path / f"{name}.pdf"
    render.to_pdf(doc, out, device=devices.get(cfg.device))
    if cfg.ink != "normal":
        tmp = work / "ink.pdf"
        ink.enhance(out, tmp, cfg.ink)
        shutil.copyfile(tmp, out)
    save_manifest(name, edition, articles, article_pages(out, len(articles)), work)
    return out, articles


def mark_sent(articles: list[Article], edition: Edition) -> None:
    state = load_state()
    today = dt.date.today().isoformat()
    for a in articles:
        for url in (a.candidate.url, a.clip.url):
            state["sent"][norm_url(url)] = today
    done = {norm_url(a.candidate.url) for a in articles if a.candidate.queued}
    state["queue"] = [q for q in state["queue"] if norm_url(q["url"]) not in done]
    save_state(state)


def describe(cat: Catalog, out=sys.stdout) -> None:
    for e in sorted(cat.editions.values(), key=lambda e: e.id):
        mark = " (default)" if e.id == cat.settings.default else ""
        when = e.schedule or "on request"
        print(f"{e.id}{mark}: {e.title}, {e.minutes} min, {when}"
              + (f", translate {e.translate}" if e.translate != "off" else ""), file=out)
        for sid in e.sources:
            s = cat.sources[sid]
            lang = f" [{s.language}]" if s.language != "en" else ""
            print(f"    {sid:20} {s.name}{lang}", file=out)
    spare = sorted(set(cat.sources) - {s for e in cat.editions.values() for s in e.sources})
    if spare:
        print("other sources: " + ", ".join(spare), file=out)
