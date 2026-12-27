import datetime as dt

import pymupdf
import pytest

from rmsend import headlines, paper, webclip

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 26, 8, 0, tzinfo=UTC)


def _cat(**edition):
    return paper.load_catalog({
        "sources": {s: {"url": f"https://{s}/feed", "name": s.upper(), **({"read": False} if s == "pay" else {})}
                    for s in ("one", "two", "three", "pay")},
        "editions": {"top": {"sources": ["one", "two", "three", "pay"], "rank": "coverage",
                             "top": 3, "summaries": True, **edition}}})


def _feeds(cat):
    S = cat.sources
    C = lambda s, t, u: paper.Candidate(S[s], t, u, NOW - dt.timedelta(hours=2))  # noqa: E731
    return {
        "one": [C("one", "Stadium crush in Cameroon kills more than 20 before concert", "https://one/crush"),
                C("one", "Local bakery wins a prize for its bread", "https://one/bread"),
                C("one", "Hezbollah commander killed in Israeli strike near Beirut", "https://one/hez")],
        "two": [C("two", "Cameroon stadium crush: at least 20 dead at concert", "https://two/crush"),
                C("two", "Israel kills Hezbollah commander in Beirut strike", "https://two/hez"),
                C("two", "Snowstorm closes roads across the northeast", "https://two/snow")],
        "three": [C("three", "More than 20 killed in Cameroon stadium crush", "https://three/crush")],
        "pay": [C("pay", "Hezbollah military chief killed by Israel in Beirut", "https://pay/hez"),
                C("pay", "Northeast snowstorm closes roads and schools", "https://pay/snow")],
    }


def test_grouping_ranks_by_coverage():
    cat = _cat()
    found = [(c, i) for lst in _feeds(cat).values() for i, c in enumerate(lst)]
    stories = headlines.group(found)
    assert [len(s.outlets) for s in stories[:3]] == [3, 3, 2]
    assert "crush" in stories[0].members[0].url or "hez" in stories[0].members[0].url
    assert {m.url for m in stories[0].members} in ({"https://one/crush", "https://two/crush", "https://three/crush"},
                                                   {"https://one/hez", "https://two/hez", "https://pay/hez"})
    assert len(stories) == 4                       # bread stays on its own


def test_pick_reads_a_readable_outlet_and_skips_sent(monkeypatch):
    cat = _cat()
    feeds = _feeds(cat)
    monkeypatch.setattr(paper, "fetch_source", lambda s, session, now: list(feeds[s.id]))
    fetched = []

    def fetch(c):
        fetched.append(c.source.id)
        return paper.Article(c, webclip.Clip(url=c.url, title=c.title, body="word " * 300), 300)
    state = {"sent": {paper.norm_url("https://two/snow"): "2026-12-25"}}
    picked = headlines.pick(cat.editions["top"], cat, None, state, NOW, fetch, report=lambda m: None)
    urls = [a.candidate.url for a in picked]
    assert len(picked) == 3
    assert "https://pay/hez" not in urls and "pay" not in fetched     # counted, never read
    assert not any("snow" in u for u in urls)                         # sent yesterday
    hez = next(a for a in picked if "hez" in a.candidate.url)
    assert "PAY" in hez.candidate.also and "https://pay/hez" in hez.candidate.also_urls


def test_summaries_setting():
    cat = _cat()
    e, t = cat.editions["top"], paper.load_catalog({}).editions["tech"]
    s = paper.Settings
    assert paper.wants_summaries(e, s()) and not paper.wants_summaries(t, s())
    assert paper.wants_summaries(t, s(summaries="all"))
    assert not paper.wants_summaries(e, s(summaries=False))
    assert paper.wants_summaries(t, s(summaries=False), override=True)
    with pytest.raises(ValueError, match="summaries"):
        paper.load_catalog({"summaries": "some"})
    with pytest.raises(ValueError, match="rank"):
        paper.load_catalog({"editions": {"x": {"sources": ["quanta"], "rank": "popular"}}})
    assert paper.load_catalog({}).editions["headlines"].rank == "coverage"


def test_lede_and_summary_cleanup():
    body = ("![photo](a.jpg)\n\nShort caption.\n\n"
            "The first sentence of the story is here, with enough words to count as a real paragraph. "
            "A second sentence follows it and says more about what happened. A third one too.")
    out = headlines.lede(body, words=25)
    assert out.startswith("The first sentence") and "photo" not in out and "caption" not in out
    art = paper.Article(paper.Candidate(paper.Source("s", "S"), "T", "u"),
                        webclip.Clip(url="u", title="T", body=body), 40)
    assert headlines.summarise(art, lambda p: "Summary:  A thing   happened.") == "A thing happened."
    assert headlines.summarise(art, lambda p: "").startswith("The first sentence")


def test_briefing_markdown():
    src = paper.Source("s", "BBC News")
    arts = []
    for i in range(3):
        c = paper.Candidate(src, f"Story {i}", f"https://s/{i}", also=["CBS", "NBC", "PBS"] if i == 0 else [])
        a = paper.Article(c, webclip.Clip(url=c.url, title=c.title, body="word " * 460), 460)
        a.summary = f"Summary of story {i}."
        arts.append(a)
    md = paper.bundle_markdown(arts, briefing=True)
    assert "## Briefing" in md and "## Contents" not in md
    assert "### 1. Story 0 {#s1}" in md and "Summary of story 0." in md
    assert "*BBC News · also CBS, NBC + 1 more · 2 min* · [Read →](#a1)" in md
    assert "[← Back to the briefing](#s3)" in md
    only = paper.bundle_markdown(arts, briefing=True, articles_too=False)
    assert "[Read at BBC News](<https://s/2>)" in only and "{#a1}" not in only


def test_make_with_briefing_links_both_ways(monkeypatch, tmp_path):
    from rmsend import config
    cat = _cat()
    feeds = _feeds(cat)
    monkeypatch.setattr(paper, "fetch_source", lambda s, session, now: list(feeds[s.id]))

    def fake_clip(c, session, work):
        paras = "\n\n".join(f"{c.title} paragraph {i} " + "text " * 40 for i in range(12))
        return paper.Article(c, webclip.Clip(url=c.url, title=c.title, body=paras), len(paras.split()))
    monkeypatch.setattr(paper, "clip", fake_clip)
    monkeypatch.setattr(paper, "llm_asker", lambda cfg: (lambda p: "A short summary of the story."))
    made = paper.make(cat.editions["top"], cat, config.load(), tmp_path / "w", now=NOW,
                      report=lambda m: None)
    doc = pymupdf.open(made.pdf)
    text = "".join(p.get_text() for p in doc[:3])
    assert "Briefing" in text and "A short summary of the story." in text and "Read →" in text
    names = {l.get("nameddest") for p in doc for l in p.get_links()}
    assert {"a1", "a2", "a3", "s1", "s2", "s3"} <= names
    first = paper.find_manifest(doc.metadata["subject"])["articles"][0]
    assert first["first_page"] > 1                  # articles come after cover and briefing


def test_without_a_model_summaries_are_opening_lines(monkeypatch, tmp_path):
    from rmsend import config
    monkeypatch.setattr(paper, "llm_asker", lambda cfg: None)
    src = paper.Source("s", "S")
    body = "The opening sentence of this article has quite a few words in it, enough to count. More."
    arts = [paper.Article(paper.Candidate(src, "T", "u"), webclip.Clip(url="u", title="T", body=body), 20)]
    notice = paper.add_summaries(arts, config.load(), report=lambda m: None)
    assert arts[0].summary.startswith("The opening sentence") and "opening lines" in notice


def test_stems_match_word_forms():
    assert {headlines.stem(w) for w in ("kills", "killed")} == {"kill"}
    assert headlines.stem("Israeli") == headlines.stem("Israel")
    assert headlines.stem("Ukrainian")[:6] == headlines.stem("Ukraine")[:6]
    a = "Israel kills Hezbollah military chief in major attack in Lebanon"
    b = "Funeral held for Hezbollah commander killed in Israeli strike"
    assert headlines.related(headlines._words(a), headlines._names(a),
                             headlines._words(b), headlines._names(b))
    c = "Ukraine strikes Russia with domestic ballistic missiles for first time"
    d = "Russian attacks kill 10 in Ukraine amid drone incursions"
    assert not headlines.related(headlines._words(c), headlines._names(c),
                                 headlines._words(d), headlines._names(d))
