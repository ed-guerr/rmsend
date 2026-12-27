"""Top stories by coverage, and short summaries for a briefing.

An edition with rank = "coverage" reads every one of its feeds, groups the
headlines that are about the same story, and ranks the stories by how many
outlets carry them (then by how high they sit in those feeds). Sources with
read = false count towards a story without being fetched: paywalled sites
still say what's big today. Each story's article comes from the first outlet
that can be read.

A briefing puts a short summary of every article up front, each linking to
the article further back. Summaries come from the local model; without one,
each is the article's opening lines.
"""

from __future__ import annotations

import datetime as dt
import re
from dataclasses import dataclass, field

STOP = set("""a an the of to in on for and or but with at by from as is are was were be been
being after over new says say said its it his her their them they this that these those will
would could into amid about against more than up out off not no yes how why what who when where
which while just also has have had can may might one two three first last year years day days
week today live news latest video watch update updates""".split())


def stem(word: str) -> str:
    """Rough and ready, enough to match headlines: kills/killed -> kill,
    Israeli -> israel, Ukrainian/Ukraine -> ukrain, protesters/protest -> protes."""
    w = word.lower().replace("’", "'").removesuffix("'s")
    for suffix in ("ings", "ing", "ied", "ies", "ers", "er", "ed", "es", "s"):
        if w.endswith(suffix) and len(w) - len(suffix) >= 4:
            w = w[: -len(suffix)]
            break
    if len(w) > 5 and w.endswith("i"):          # Israeli, Iraqi, Pakistani
        w = w[:-1]
    if len(w) > 5 and w.endswith("ian"):        # Russian, Ukrainian
        w = w[:-1]
    return w[:6]


def _words(title: str) -> set[str]:
    return {stem(w) for w in re.findall(r"[a-z0-9'’]+", title.lower())
            if w not in STOP and len(w) > 2}


def _capitals(title: str, first: bool = False) -> set[str]:
    toks = re.findall(r"[A-Za-z][\w'’-]+", title)
    return {stem(t) for t in (toks if first else toks[1:])
            if t[0].isupper() and t.lower() not in STOP and len(t) > 2}


def _names(title: str, propers: set[str] | None = None) -> set[str]:
    """People, places, organisations: capitalised words after the first, and
    the first too if it's capitalised mid-headline somewhere (`propers`):
    "Israel kills..." starts with a name, "Stadium crush..." doesn't."""
    names = _capitals(title)
    if propers:
        names |= _capitals(title, first=True) & propers
    return names


def related(aw: set, an: set, bw: set, bn: set) -> bool:
    """About the same story: sharing a name and enough words (2 that are half
    of the shorter headline's, or 3), or 4 words, or 2 names."""
    shared = aw & bw
    if len(shared) >= 4 or len(an & bn) >= 2:
        return True
    if not shared & (an | bn):
        return False                 # only common words ("attack", "kill") in common
    return len(shared) >= 3 or (len(shared) >= 2
                                and len(shared) / max(1, min(len(aw), len(bw))) >= 0.5)


@dataclass
class Story:
    members: list = field(default_factory=list)      # Candidates, best first
    keys: list = field(default_factory=list)         # (words, names) of each member
    best_rank: int = 10**6                           # highest place in any feed (0 = top)

    @property
    def outlets(self) -> list[str]:
        return list(dict.fromkeys(c.source.name for c in self.members))

    @property
    def newest(self) -> float:
        return max((c.published.timestamp() for c in self.members if c.published), default=0)


def group(found: list[tuple[object, int]]) -> list[Story]:
    """(candidate, place in its feed) pairs into stories, most covered first."""
    stories: list[Story] = []
    propers = set().union(*(_capitals(c.title) for c, _ in found)) if found else set()
    for c, place in found:
        w, n = _words(c.title), _names(c.title, propers)
        if not w:
            continue
        # Like any one headline already in the story (not the story's words
        # pooled: a big story would collect common words and swallow others).
        home = next((s for s in stories if any(related(w, n, kw, kn) for kw, kn in s.keys)), None)
        if home is None:
            home = Story()
            stories.append(home)
        home.members.append(c)
        home.keys.append((w, n))
        home.best_rank = min(home.best_rank, place)
    stories.sort(key=lambda s: (-len(s.outlets), s.best_rank, -s.newest))
    return stories


def pick(edition, cat, session, state: dict, now: dt.datetime, fetch, report=print) -> list:
    """The edition's top stories, each as an Article from a readable outlet."""
    from . import paper

    sent = state["sent"]
    found: list[tuple[object, int]] = []
    order = {sid: i for i, sid in enumerate(edition.sources)}
    for sid in edition.sources:
        source = cat.sources[sid]
        try:
            items = paper.fetch_source(source, session, now)
        except Exception as exc:  # noqa: BLE001 - one feed down doesn't stop the paper
            report(f"! {source.name}: {exc}")
            continue
        skip = [re.compile(p, re.I) for p in source.skip + edition.skip]
        age = dt.timedelta(days=edition.max_age_days or source.max_age_days)
        for place, c in enumerate(items):
            if c.published and now - c.published > age:
                continue
            if any(p.search(c.title) for p in skip):
                continue
            found.append((c, place))
    stories = group(found)
    picked = []
    for story in stories:
        if len(picked) >= (edition.top or 20):
            break
        if any(paper.norm_url(c.url) in sent for c in story.members):
            continue                                  # sent in an earlier paper
        readable = sorted((c for c in story.members if c.source.read),
                          key=lambda c: order.get(c.source.id, 99))
        for c in readable[:3]:
            try:
                art = fetch(c)
            except Exception as exc:  # noqa: BLE001 - try the next outlet
                report(f"! {c.source.name}: {c.title[:50]} ({type(exc).__name__})")
                continue
            if art is None:
                continue
            c.also = [o for o in story.outlets if o != c.source.name]
            c.also_urls = [m.url for m in story.members if m is not c]
            picked.append(art)
            more = f" (reported by {len(story.outlets)})" if len(story.outlets) > 1 else ""
            report(f"+ {c.source.name}: {art.clip.title[:66]}{more}")
            break
    return picked


# ------------------------------------------------------------------ summaries

SUMMARY_PROMPT = (
    "Summarise this news article for a morning briefing, in English, in 2-3 plain sentences "
    "and at most 60 words: what happened, where, and why it matters. Answer with the summary "
    "only: no preamble, no headline.\n\nHeadline: {title}\n\n{body}")


def _plain(md: str) -> str:
    md = re.sub(r"!\[[^\]]*\]\([^)]*\)", "", md)               # pictures
    md = re.sub(r"\[([^\]]*)\]\([^)]*\)", r"\1", md)            # links: their text
    md = re.sub(r"(?m)^#+\s*", "", md)
    md = re.sub(r"[*_`]{1,3}", "", md)
    return md


def lede(body: str, words: int = 60) -> str:
    """The article's opening sentences, about `words` long."""
    out: list[str] = []
    n = 0
    for block in re.split(r"\n{2,}", body):
        b = block.strip()
        if not b or b[0] in "#!>|-*" or len(b.split()) < 12:
            continue
        for sentence in re.split(r"(?<=[.!?])\s+|(?<=[.!?][\"”’)])\s+", _plain(b)):
            sentence = " ".join(sentence.split())
            if not sentence:
                continue
            out.append(sentence)
            n += len(sentence.split())
            if n >= words:
                return " ".join(out)
        if n >= words * 0.6:
            break
    return " ".join(out)


def summarise(article, ask) -> str:
    body = _plain(article.clip.body)[:6000]
    text = ask(SUMMARY_PROMPT.format(title=article.clip.title, body=body))
    text = re.sub(r"<think>.*?</think>", "", text, flags=re.S)
    text = re.sub(r"^(summary|here is[^:]*):\s*", "", text.strip(), flags=re.I)
    text = " ".join(text.split())
    return text or lede(article.clip.body)
