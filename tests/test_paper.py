"""rmsend paper, queue and schedule: no network (feeds and pages are faked)."""

import datetime as dt
import json
import plistlib

import pymupdf
import pytest

from rmsend import cli, paper, schedule, webclip

UTC = dt.timezone.utc
NOW = dt.datetime(2026, 12, 26, 8, 0, tzinfo=UTC)


# ------------------------------------------------------------------ catalog


def test_shipped_editions_and_sources():
    cat = paper.load_catalog({})
    assert {"tech", "world", "india", "mexico"} <= set(cat.editions)
    assert cat.settings.default == "tech" and cat.settings.folder == "/Daily"
    assert cat.sources["hackernews"].kind == "hackernews"
    assert cat.sources["la-jornada"].language == "es"
    for e in cat.editions.values():  # every edition's sources exist
        assert e.sources and all(s in cat.sources for s in e.sources)


def test_config_changes_and_adds():
    cat = paper.load_catalog({
        "folder": "/News",
        "editions": {"tech": {"schedule": "daily 06:00"},
                     "mine": {"sources": ["my-blog", "quanta"], "minutes": 10}},
        "sources": {"my-blog": {"name": "Mine", "url": "https://example.com/feed"}}})
    assert cat.settings.folder == "/News"
    tech = cat.editions["tech"]
    assert tech.schedule == "daily 06:00" and "hackernews" in tech.sources  # rest kept
    assert cat.editions["mine"].sources == ["my-blog", "quanta"]


@pytest.mark.parametrize("bad, message", [
    ({"editions": {"tech": {"sourcez": []}}}, "unknown setting"),
    ({"editions": {"x": {"sources": ["nope"]}}}, "unknown source"),
    ({"editions": {"tech": {"schedule": "dialy 6:00"}}}, "unknown day"),
    ({"editions": {"tech": {"translate": "fr"}}}, "translate"),
    ({"sources": {"s": {"name": "no url"}}}, "needs a url"),
])
def test_config_mistakes_are_reported(bad, message):
    with pytest.raises(ValueError, match=message):
        paper.load_catalog(bad)


def test_config_file_with_paper_section(isolated_config):
    from rmsend import config
    isolated_config.write_text(isolated_config.read_text()
                               + '[paper.editions.world]\nschedule = "sat 07:00"\n')
    assert config.load(isolated_config).paper["editions"]["world"]["schedule"] == "sat 07:00"
    isolated_config.write_text(isolated_config.read_text() + '[paper.editions.bad]\nsources = ["x"]\n')
    with pytest.raises(ValueError, match="unknown source"):
        config.load(isolated_config)


def test_combined_editions():
    cat = paper.load_catalog({"editions": {"mexico": {"translate": "en"}}})
    e = paper.combine(cat, ["tech+mexico"])
    assert e.title == "Tech + México" and e.minutes == 75
    assert e.sources[:1] == ["hackernews"] and "la-jornada" in e.sources
    assert e.translate == "en"
    assert paper.combine(cat, []).id == "tech"  # the default
    with pytest.raises(ValueError, match="no edition"):
        paper.combine(cat, ["sports"])


# ----------------------------------------------------------------- schedule


def test_schedule_slots():
    sat = dt.datetime(2026, 12, 26, 9, 0, tzinfo=UTC)  # a Saturday
    assert paper.last_slot("daily 06:00", sat) == sat.replace(hour=6)
    assert paper.last_slot("weekdays 06:00", sat).weekday() == 4  # Friday
    assert paper.next_slot("weekdays 06:00", sat).weekday() == 0  # Monday
    assert paper.next_slot("mon,thu 07:00", sat) == dt.datetime(2026, 12, 28, 7, 0, tzinfo=UTC)
    assert paper.last_slot("sat 09:00", sat) == sat  # exactly now counts


def test_due_rules():
    e = paper.Edition("tech", schedule="daily 06:00")
    morning = dt.datetime(2026, 12, 26, 6, 20, tzinfo=UTC)
    evening = dt.datetime(2026, 12, 26, 19, 0, tzinfo=UTC)
    # never made: only shortly after its time, not when turned on in the evening
    assert paper.is_due(e, {}, morning)
    assert not paper.is_due(e, {}, evening)
    made_today = {"scheduled": {"tech": morning.isoformat()}}
    assert not paper.is_due(e, made_today, evening)
    asleep_for_days = {"scheduled": {"tech": "2026-12-22T06:05:00+00:00"}}
    assert paper.is_due(e, asleep_for_days, evening)  # one bundle on waking
    assert not paper.is_due(paper.Edition("india"), {}, morning)  # no schedule


# -------------------------------------------------------------------- feeds

RSS = b"""<?xml version="1.0"?><rss><channel>
<item><title>First  story</title><link>https://a.example/1?utm_source=rss</link>
<pubDate>Fri, 25 Dec 2026 10:00:00 +0000</pubDate></item>
<item><title>No link</title></item>
</channel></rss>"""
ATOM = b"""<?xml version="1.0"?><feed xmlns="http://www.w3.org/2005/Atom">
<entry><title>Atom post</title><link rel="alternate" href="https://b.example/post"/>
<published>2026-12-24T09:00:00Z</published></entry></feed>"""


def test_parse_rss_and_atom():
    s = paper.Source("s", "S", url="x")
    rss = paper.parse_feed(s, RSS)
    assert [(c.title, c.url) for c in rss] == [("First story", "https://a.example/1?utm_source=rss")]
    assert rss[0].published == dt.datetime(2026, 12, 25, 10, 0, tzinfo=UTC)
    atom = paper.parse_feed(s, ATOM)
    assert atom[0].url == "https://b.example/post" and atom[0].published.day == 24


def test_norm_url_and_same_story():
    assert paper.norm_url("https://www.A.example/x/?utm_source=a&id=3#top") == \
        paper.norm_url("http://a.example/x?id=3")
    assert paper.same_story("Apple announces new MacBook Pro with faster chips",
                            "New MacBook Pro with faster chips announced by Apple")
    assert not paper.same_story("Apple announces MacBook", "Google releases Gemini model")


def _cat():
    return paper.load_catalog({
        "sources": {"one": {"url": "https://one/feed", "name": "One", "limit": 2},
                    "two": {"url": "https://two/feed", "name": "Two", "skip": ["deal"]}},
        "editions": {"t": {"sources": ["one", "two"], "minutes": 10, "max_minutes": 20}}})


def test_candidates_order_filters_and_queue(monkeypatch):
    cat = _cat()
    feeds = {
        "one": [paper.Candidate(cat.sources["one"], "Rust compiler gets much faster builds today",
                                "https://one/a", NOW),
                paper.Candidate(cat.sources["one"], "Old news", "https://one/old",
                                NOW - dt.timedelta(days=5)),
                paper.Candidate(cat.sources["one"], "Already read", "https://one/sent", NOW)],
        "two": [paper.Candidate(cat.sources["two"], "Big deal on headphones", "https://two/deal", NOW),
                paper.Candidate(cat.sources["two"], "Rust compiler gets much faster builds",
                                "https://two/dupe", NOW),
                paper.Candidate(cat.sources["two"], "Something else entirely", "https://two/b", NOW)]}
    monkeypatch.setattr(paper, "fetch_source", lambda s, session, now: feeds[s.id])
    state = {"sent": {paper.norm_url("https://one/sent"): "2026-12-20"},
             "queue": [{"url": "https://saved/x", "edition": None, "added": "2026-12-25"},
                       {"url": "https://saved/other", "edition": "world", "added": "2026-12-25"}]}
    got = paper.candidates(cat.editions["t"], cat, None, state, NOW, report=lambda m: None)
    assert [c.url for c in got] == ["https://saved/x", "https://one/a", "https://two/b"]
    assert got[0].queued


def _article(c, words):
    clip = webclip.Clip(url=c.url, title=c.title, body=("word " * words).strip())
    return paper.Article(c, clip, words)


def test_choose_fills_the_time():
    cat = _cat()
    one, two = cat.sources["one"], cat.sources["two"]
    sizes = {"q": 2000, "a": 1200, "b": 3000, "c": 100, "d": 600, "e": 500}
    order = [paper.Candidate(one, "q", "q", queued=True)] + \
            [paper.Candidate(one if k in "ad" else two, k, k) for k in "abcde"]
    fetch = lambda c: None if sizes[c.url] < paper.MIN_WORDS else _article(c, sizes[c.url])  # noqa: E731
    got, _ = paper.choose(order, 20, fetch, report=lambda m: None)  # 20 min = 4600 words
    # saved first (not counted in its source's limit); b too long for what's
    # left; c too short; then d and e fit (4300 of 4600 words)
    assert [a.candidate.url for a in got] == ["q", "a", "d", "e"]
    assert sum(a.words for a in got) <= 20 * paper.WPM * 1.15


def test_length_limits_and_passing_on():
    cat = _cat()
    one = cat.sources["one"]
    sizes = {"huge": 14000, "long": 6000, "ok": 1500, "tiny": 300}  # 61, 26, 7, 1 min
    order = [paper.Candidate(one, k, k) for k in sizes]
    one.limit = 10
    fetch = lambda c: _article(c, sizes[c.url])  # noqa: E731
    quiet = lambda m: None  # noqa: E731
    # a 45-minute daily: the first article is no longer let through whatever
    # its length; "long" is over the daily's longest (22) and passed on to a
    # long-read edition taking up to 45; "huge" is too long even for that
    picked, passed = paper.choose(order, 45, fetch, quiet, longest=22, pass_up_to=45)
    assert [a.candidate.url for a in picked] == ["ok", "tiny"]
    assert [a.candidate.url for a in passed] == ["long"]
    # a long-read edition: no short pieces, nothing passed on from itself
    picked, passed = paper.choose(order, 90, fetch, quiet, longest=45, shortest=5)
    assert [a.candidate.url for a in picked] == ["long", "ok"] and passed == []
    # a source's own max_minutes wins over the edition's
    one.max_minutes = 5
    picked, _ = paper.choose(order, 90, fetch, quiet, longest=45)
    assert [a.candidate.url for a in picked] == ["tiny"]
    # saved articles come whatever their length
    saved = [paper.Candidate(one, "huge", "huge", queued=True)]
    picked, _ = paper.choose(saved, 10, fetch, quiet, longest=5)
    assert [a.candidate.url for a in picked] == ["huge"]


def test_edition_longest_defaults_to_half():
    cat = paper.load_catalog({"editions": {"x": {"sources": ["quanta"], "minutes": 90},
                                           "y": {"sources": ["quanta"], "max_minutes": 30}}})
    assert cat.editions["x"].longest == 45 and cat.editions["y"].longest == 30


def test_passed_on_articles_wait_for_a_long_read_edition(monkeypatch):
    cat = paper.load_catalog({
        "sources": {"one": {"url": "https://one/feed", "name": "One"}},
        "editions": {"daily": {"sources": ["one"], "minutes": 20},
                     "longreads": {"sources": ["one"], "minutes": 120, "long_reads": True}}})
    # up to the longest any long-read edition takes: here the shipped monthly's 90
    assert paper.pass_up_to(cat.editions["daily"], cat) == 90
    assert paper.pass_up_to(cat.editions["longreads"], cat) == 90
    src = cat.sources["one"]
    long_one = paper.Candidate(src, "A long read", "https://one/long")
    paper.mark_sent([], cat.editions["daily"], [_article(long_one, 7000)])
    state = paper.load_state()
    assert state["waiting"][0]["url"] == "https://one/long"
    feed = [paper.Candidate(src, "A long read", "https://one/long", NOW),
            paper.Candidate(src, "Fresh news story about something else", "https://one/new", NOW)]
    monkeypatch.setattr(paper, "fetch_source", lambda s, session, now: list(feed))
    daily = paper.candidates(cat.editions["daily"], cat, None, state, NOW, report=lambda m: None)
    assert [c.url for c in daily] == ["https://one/new"]  # not offered again to the daily
    longreads = paper.candidates(cat.editions["longreads"], cat, None, state, NOW,
                                 report=lambda m: None)
    assert longreads[0].url == "https://one/long" and longreads[0].waiting
    paper.mark_sent([_article(longreads[0], 7000)], cat.editions["longreads"])
    assert paper.load_state()["waiting"] == []


def test_sittings_are_even_and_mix_sources():
    a, b, c = (paper.Source(x, x.upper()) for x in "abc")
    sizes = [(a, 30), (a, 25), (b, 20), (b, 15), (c, 40), (c, 10), (a, 20), (b, 20)]  # 180 min
    arts = [_article(paper.Candidate(s, f"t{i}", f"u{i}"), m * paper.WPM)
            for i, (s, m) in enumerate(sizes)]
    parts = paper.split_sittings(arts, 45)
    assert len(parts) == 4
    loads = [sum(x.minutes for x in p) for p in parts]
    assert max(loads) - min(loads) <= 20
    assert sorted(x.candidate.url for p in parts for x in p) == sorted(x.candidate.url for x in arts)
    for p in parts:  # paper order kept within a sitting
        idx = [arts.index(x) for x in p]
        assert idx == sorted(idx)
    assert sum(len({x.candidate.source.id for x in p}) == len(p) for p in parts) >= 3


def test_bundle_in_parts():
    src = paper.Source("s", "S")
    arts = [_article(paper.Candidate(src, f"Story {i}", f"u{i}"), 40 * paper.WPM) for i in range(3)]
    md = paper.bundle_markdown(arts, sitting=45)
    assert "3 sittings of about 45 minutes" in md
    assert "**[Part 1 · about 40 min](#p1)**" in md
    assert "# Part 2 · about 40 min {#p2}" in md and "## Story 1 {#a2}" in md
    assert "*End of part 1. Next: part 2, about 40 min.*" in md
    assert md.rstrip().endswith("*End of part 3. That's the whole paper.*")
    assert "# Part" not in paper.bundle_markdown(arts)  # no sittings: as before


def test_monthly_schedule():
    jan2 = dt.datetime(2027, 1, 2, 9, 0, tzinfo=UTC)
    assert paper.last_slot("monthly 1 08:00", jan2) == dt.datetime(2027, 1, 1, 8, 0, tzinfo=UTC)
    assert paper.next_slot("monthly 1 08:00", jan2) == dt.datetime(2027, 2, 1, 8, 0, tzinfo=UTC)
    assert paper.next_slot("monthly 31 08:00", jan2.replace(month=2)).day == 28  # short month
    e = paper.Edition("monthly", schedule="monthly 1 08:00")
    made_dec = {"scheduled": {"monthly": "2026-12-01T08:10:00+00:00"}}
    assert paper.is_due(e, made_dec, jan2)
    assert not paper.is_due(e, {"scheduled": {"monthly": "2027-01-01T08:05:00+00:00"}}, jan2)
    with pytest.raises(ValueError, match="no day"):
        paper.parse_schedule("monthly 32 08:00")


def test_long_articles_are_sittings_of_their_own():
    a, b = paper.Source("a", "A"), paper.Source("b", "B")
    sizes = [(a, 61), (b, 33), (a, 9), (b, 21), (a, 15), (b, 12), (a, 13), (b, 9), (a, 76)]
    arts = [_article(paper.Candidate(s, f"t{i}", f"u{i}"), m * paper.WPM)
            for i, (s, m) in enumerate(sizes)]
    loads = [sum(x.minutes for x in p) for p in paper.split_sittings(arts, 45)]
    assert 61 in loads and 76 in loads                   # each its own sitting
    rest = sorted(loads)[:-2]
    assert len(rest) == 3 and max(rest) - min(rest) <= 15  # the rest about even


def test_tidy_body_cuts_newsletter_furniture():
    body = ("Free text here.\n\n#### This post is for paid subscribers\n\nSubscribe\n\n"
            "### Discussion about this post\n\nComments")
    out = paper.tidy_body(body, "T")
    assert out.startswith("Free text here.") and "Comments" not in out and "Subscribe" not in out
    assert out.endswith("the free part ends here.*")
    assert paper.tidy_body("Text.\n\n### Discussion about this video\n\nx", "T") == "Text."


def test_clean_title_drops_site_names():
    ct = paper.clean_title
    assert ct("To flourish, you need the right theory of risk | Aeon Essays", "Aeon",
              "https://aeon.co/essays/x") == "To flourish, you need the right theory of risk"
    assert ct("What does it take to see the world? | Psyche Ideas", "Psyche",
              "https://psyche.co/ideas/x") == "What does it take to see the world?"
    assert ct("Love (Stanford Encyclopedia of Philosophy)", "Stanford Encyclopedia of Philosophy",
              "https://plato.stanford.edu/entries/love/") == "Love"
    assert ct("Markets slide as rates rise - BBC News", "BBC Business",
              "https://www.bbc.com/news/x") == "Markets slide as rates rise"
    # left alone: a dash that is part of the headline, brackets that aren't the site
    assert ct("Sergey Levine – Will we unlock robotics in 2027?", "Dwarkesh",
              "https://www.dwarkesh.com/p/x") == "Sergey Levine – Will we unlock robotics in 2027?"
    assert ct("Claude 5.6 Sonnet (and Opus) arrive", "Simon Willison",
              "https://simonwillison.net/x") == "Claude 5.6 Sonnet (and Opus) arrive"


def test_tidy_body_drops_repeats():
    body = "My Title\n\nThe summary.\n\nThe summary.\n\nReal text."
    assert paper.tidy_body(body, "My Title") == "The summary.\n\nReal text."


# ------------------------------------------------------------- translation


def test_translate_blocks_and_bilingual():
    prompts = []

    def ask(prompt):
        prompts.append(prompt)
        return ("<think>hmm</think>[[1]] The title\n\n[[2]] Hello, **world**.\n\n[[3]] Bye."
                "\n\n[[4]] [Nayarit](https://x)")
    art = _article(paper.Candidate(paper.Source("s", "S", language="es"), "El título", "u"), 300)
    art.clip.title = "El título"
    art.clip.body = "Hola, **mundo**.\n\n![foto](a.jpg)\n\nAdiós.\n\n[Nayarit](https://x)"
    paper.translate_article(art, "bilingual", ask)
    assert "Spanish" in prompts[0] and "a.jpg" not in prompts[0]  # pictures not sent
    assert art.clip.body == ("Hola, **mundo**.\n\n> Hello, **world**.\n\n![foto](a.jpg)"
                             "\n\nAdiós.\n\n> Bye.\n\n[Nayarit](https://x)")  # no repeat
    assert art.clip.title == "El título" and art.title_en == "The title" and art.translated


def test_translate_keeps_original_where_model_skips():
    out = paper.translate_blocks(["Uno dos tres.", "Cuatro cinco."], "es",
                                 lambda p: "[[2]] Four five.")
    assert out == [None, "Four five."]


# ------------------------------------------------------------------ bundles


@pytest.fixture
def fake_feed(monkeypatch):
    """Two articles, no network."""
    cat = _cat()
    cands = [paper.Candidate(cat.sources["one"], "Alpha story", "https://one/alpha", NOW,
                             points=300, comments=12, discussion="https://news/1"),
             paper.Candidate(cat.sources["two"], "Beta story", "https://two/beta", NOW)]
    monkeypatch.setattr(paper, "candidates", lambda *a, **k: list(cands))

    def fake_clip(c, session, work):
        paras = "\n\n".join(f"{c.title} paragraph {i} " + "text " * 40 for i in range(40))
        clip = webclip.Clip(url=c.url, title=c.title, body=f"## Part one\n\n{paras}",
                            authors=["Jo Writer"])
        return paper.Article(c, clip, len(paras.split()))
    monkeypatch.setattr(paper, "clip", fake_clip)
    return cat


def test_make_builds_bundle_and_manifest(fake_feed, tmp_path):
    from rmsend import config
    cfg = config.load()
    made = paper.make(fake_feed.editions["t"], fake_feed, cfg, tmp_path / "w",
                      minutes=60, now=NOW, report=lambda m: None)
    out, arts = made.pdf, made.articles
    assert out.name == "2026-12-26-T Paper.pdf" and len(arts) == 2
    doc = pymupdf.open(out)
    assert doc.metadata["subject"] == f"rmsend-paper:{made.id}" and made.name == "2026-12-26-T Paper"
    cover = doc[0].get_text()  # no pictures in the fake feed: a cover of headlines
    assert "Saturday, December 26, 2026" in cover and "2 articles" in cover
    assert "Alpha story" in cover
    contents = doc[1].get_text()
    assert "Contents" in contents and "Alpha story" in contents and "300 points on HN" in contents
    manifest = paper.find_manifest(doc.metadata["subject"])
    a, b = manifest["articles"]
    assert a["first_page"] == 2 and b["first_page"] == a["last_page"] + 1
    assert b["last_page"] == doc.page_count - 1
    assert "Beta story" in doc[b["first_page"]].get_text()
    assert "daily-paper" in a["note"] and "source: \"https://one/alpha\"" in a["note"]


def test_sent_articles_and_queue_are_remembered():
    paper.queue_add(["saved.example/x", "https://saved.example/x"], None)
    state = paper.load_state()
    assert len(state["queue"]) == 1
    src = paper.Source("s", "S")
    queued = paper.Candidate(src, "x", "https://saved.example/x", queued=True)
    other = paper.Candidate(src, "y", "https://y.example/1?utm_source=feed")
    paper.mark_sent([_article(queued, 300), _article(other, 300)], paper.Edition("t"))
    state = paper.load_state()
    assert state["queue"] == []
    assert paper.norm_url("https://y.example/1") in state["sent"]


def test_cli_paper_no_upload_does_not_mark_sent(fake_feed, monkeypatch, capsys):
    monkeypatch.setattr(paper, "load_catalog", lambda user=None: fake_feed)
    assert cli.main(["paper", "t", "--no-upload"]) == 0
    assert "not uploaded" in capsys.readouterr().out
    assert paper.load_state()["sent"] == {}


def test_cli_due_makes_scheduled_editions_once(fake_feed, monkeypatch):
    fake_feed.editions["t"].schedule = "daily 00:00"
    monkeypatch.setattr(paper, "load_catalog", lambda user=None: fake_feed)
    sent = []
    monkeypatch.setattr(cli, "send", lambda f, how, folder, **kw: sent.append((f.name, folder)) or "ok")
    monkeypatch.setattr(paper, "is_due", lambda e, s, now: e.id == "t" and "t" not in s["scheduled"])
    assert cli.main(["paper", "--due", "--cloud"]) == 0
    assert cli.main(["paper", "--due", "--cloud"]) == 0  # already made
    assert len(sent) == 1 and sent[0][1] == "/Daily"
    state = paper.load_state()
    assert state["results"]["t"]["ok"] and "t" in state["scheduled"]
    assert len(state["sent"]) == 1  # 10 minutes: room for one of the two


# ------------------------------------------------------------------ launchd


@pytest.fixture(params=["launchd", "systemd"])
def scheduler(request, monkeypatch):
    """Run a test once as macOS (launchd) and once as Linux (systemd)."""
    monkeypatch.setattr(schedule, "system", lambda: request.param)
    return request.param


def test_schedule_install_and_remove(scheduler, tmp_path, capsys):
    assert cli.main(["schedule", "install"]) == 0  # into the test's jobs folder
    jobs = tmp_path / "jobs"
    out = capsys.readouterr().out
    assert "no edition has a schedule yet" in out and f"job ({scheduler}): installed" in out
    if scheduler == "launchd":
        job = plistlib.loads((jobs / "com.rmsend.paper.plist").read_bytes())
        assert job["Label"] == "com.rmsend.paper" and job["StartInterval"] == 1800
        assert job["ProgramArguments"][-2:] == ["paper", "--due"] and job["RunAtLoad"]
        assert "/usr/bin" in job["EnvironmentVariables"]["PATH"]
    else:
        service = (jobs / "rmsend-paper.service").read_text()
        timer = (jobs / "rmsend-paper.timer").read_text()
        assert "paper --due" in service and "Type=oneshot" in service
        assert "StandardOutput=append:" in service and "Environment=" in service
        assert "OnCalendar=*:0/30" in timer and "Persistent=true" in timer
        assert "WantedBy=timers.target" in timer
        assert "enable-linger" in out  # the logged-in-only caveat is shown
    assert cli.main(["schedule", "remove"]) == 0
    assert not any(jobs.iterdir())


def test_systemd_quotes_paths_with_spaces(monkeypatch):
    monkeypatch.setattr(schedule, "_program", lambda: ["/home/me/My Tools/rmsend"])
    monkeypatch.setenv("RMSEND_CONFIG", "/home/me/my config.toml")
    service = schedule.systemd_units()["rmsend-paper.service"]
    assert 'ExecStart="/home/me/My Tools/rmsend" paper --due' in service
    assert 'Environment="RMSEND_CONFIG=/home/me/my config.toml"' in service


def test_schedule_elsewhere_says_what_to_do(monkeypatch, capsys):
    monkeypatch.setattr(schedule, "system", lambda: "")
    assert cli.main(["schedule", "install"]) == 1
    assert "rmsend paper --due" in capsys.readouterr().err


def test_queue_command(capsys):
    assert cli.main(["queue", "https://example.com/a", "-e", "tech"]) == 0
    assert cli.main(["queue", "--list"]) == 0
    assert "[tech] https://example.com/a" in capsys.readouterr().out
    assert json.loads((paper.state_dir() / "history.json").read_text())["queue"]


VERGE_LIKE = b"""<?xml version="1.0"?>
<feed xmlns="http://www.w3.org/2005/Atom">
 <entry><title>The Aeon Pro is an elite controller for the gamer who has everything</title>
  <link rel="alternate" href="https://v/review"/><category term="Accessory Reviews"/><category term="Gaming"/></entry>
 <entry><title>Headphones are back to their best price</title>
  <link rel="alternate" href="https://v/deal"/><category term="Deals"/></entry>
 <entry><title>We made some big predictions for 2026. How did we do?</title>
  <link rel="alternate" href="https://v/year"/><category term="Year in review"/></entry>
 <entry><title>Court will review the merger</title>
  <link rel="alternate" href="https://v/court"/><category term="Policy"/></entry>
</feed>"""


def test_skip_topics_leave_out_reviews_by_the_feeds_own_categories():
    cat = paper.load_catalog({
        "sources": {"v": {"url": "https://v/feed", "skip": ["\\breview(:|$)"],
                          "skip_topics": ["(.+ )?reviews", "review", "deals"]}},
        "editions": {"t": {"sources": ["v"]}}})
    src = cat.sources["v"]
    items = paper.parse_feed(src, VERGE_LIKE)
    assert items[0].topics == ["Accessory Reviews", "Gaming"]
    skipped = paper.skipper(src, cat.editions["t"])
    assert [bool(skipped(c)) for c in items] == [True, True, False, False]
    assert skipped(items[0]) == "topic: Accessory Reviews"


def test_shipped_verge_and_ars_leave_out_reviews_and_deals():
    cat = paper.load_catalog(None)
    verge = paper.skipper(cat.sources["the-verge"], cat.editions["tech"])
    ars = paper.skipper(cat.sources["ars-technica"], cat.editions["tech"])
    c = lambda title, topics=(): paper.Candidate(cat.sources["the-verge"], title, "https://x", NOW,  # noqa: E731
                                                 topics=list(topics))
    assert verge(c("The Beats Powerbeats Pro 2 are $80 off, marking a new low price"))
    assert verge(c("The Apple Watch Series 12 is back to its best price"))
    assert verge(c("The Aeon Pro is an elite controller", ["Accessory Reviews", "Tech"]))
    assert ars(c("Pixel 11 review: a better camera"))
    assert not ars(c("We made some big predictions for 2026", ["Year in review"]))
    assert not verge(c("Anthropic removes Claude feature", ["AI", "News", "Tech"]))


def test_keep_topics_save_policy_news_from_a_product_filter():
    cat = paper.load_catalog({
        "sources": {"v": {"url": "https://v/feed"}},
        "editions": {"t": {"sources": ["v"], "skip_topics": ["gadgets", "keyboards"],
                           "keep_topics": ["policy", "law"]}}})
    skipped = paper.skipper(cat.sources["v"], cat.editions["t"])
    c = lambda *topics: paper.Candidate(cat.sources["v"], "A title", "https://x", NOW,  # noqa: E731
                                        topics=list(topics))
    assert skipped(c("Gaming", "Keyboards", "News")) == "topic: Keyboards"
    assert skipped(c("Gadgets", "Law", "Meta", "News")) == ""     # Meta ordered to stop selling...
    assert skipped(c("AI", "Tech")) == ""
    joined = paper.combine(cat, ["t"])
    assert joined.keep_topics == ["policy", "law"]


def test_paper_names_start_with_the_date_so_they_sort():
    cat = paper.load_catalog({"editions": {"t": {"sources": ["hackernews"], "title": "Tech"},
                                           "w": {"sources": ["hackernews"], "title": "Weekend",
                                                 "name": "{title} {date}"}}})
    day = dt.date(2026, 3, 7)
    assert paper.doc_name(cat.editions["t"], day, cat.settings) == "2026-03-07-Tech Paper"
    assert paper.doc_name(cat.editions["w"], day, cat.settings) == "Weekend 2026-03-07"
    names = [paper.doc_name(cat.editions["t"], dt.date(2026, m, d), cat.settings)
             for m, d in ((12, 1), (2, 28), (11, 30))]
    assert sorted(names) == ["2026-02-28-Tech Paper", "2026-11-30-Tech Paper", "2026-12-01-Tech Paper"]
    cat = paper.load_catalog({"name": "{year}/{month} {title}", "editions": {}})
    assert paper.doc_name(cat.editions["tech"], day, cat.settings) == "2026-03 Tech"   # no slashes
    with pytest.raises(ValueError, match=r"\[paper\]: name"):
        paper.load_catalog({"name": "{when} {title}"})
