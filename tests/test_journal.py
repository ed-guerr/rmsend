import datetime as dt

import pymupdf
import pytest

from rmsend import cli, config, devices, journal


def test_parse_month():
    today = dt.date(2026, 12, 27)
    assert journal.parse_month("2026-12", today) == (2026, 12)
    assert journal.parse_month("3", today) == (2026, 3)
    assert journal.parse_month("this", today) == (2026, 12)
    assert journal.parse_month(None, today) == (2026, 12)
    assert journal.parse_month("next", today) == (2027, 1)
    for bad in ("2026-13", "december", "26-12"):
        with pytest.raises(ValueError):
            journal.parse_month(bad, today)


def test_settings_defaults_and_checks():
    s = journal.load_settings({"colors": {"month": "#112233"}, "habits": ["Guitar", "Bass"]})
    assert journal.colours_for(s)["month"] == "#112233" and s.habits == ["Guitar", "Bass"]
    assert journal.colours_for(s)["books"] == journal.COLOURS["books"]
    assert s.categories["I"] == "Income" and s.folder == "/Journal"
    for bad in ({"habits": ["x"] * 21}, {"books": -1}, {"expense_pages": "2"},
                {"colours": {"month": "teal"}}, {"colours": {"tabs": "#112233"}},
                {"colours": {"weeks": []}}, {"categories": ["Food"]}, {"shoe_size": 9}):
        with pytest.raises(ValueError):
            journal.load_settings(bad)


def test_category_colours():
    s = journal.load_settings({"categories": {"H": "Housing", "I": "Income", "G": "Groceries"},
                               "colours": {"categories": {"G": "#000000"}}})
    assert journal.category_colours(s) == [journal.CATEGORY_COLOURS[0], journal.INCOME, "#000000"]


def test_weeks_and_pages():
    s = journal.load_settings({})
    assert journal.weeks_in(2026, 12) == 5      # Tue 1st .. Thu 31st
    assert journal.weeks_in(2026, 8) == 6       # Sat 1st .. Mon 31st
    assert journal.weeks_in(2026, 2) == 5       # Sun 1st, 28 days
    assert journal.weeks_in(2027, 2) == 4       # Mon 1st, 28 days
    assert journal.page_count(s, 2027, 1) == 2 + 3 + 3 + 10 + 6   # January: year pages, no review
    assert journal.page_count(s, 2026, 12) == 4 + 3 + 10 + 6
    lean = journal.load_settings({"review": False, "year_pages": False})
    assert journal.page_count(lean, 2027, 1) == 3 + 3 + 10 + 6


def test_coming_month():
    assert journal.coming_month(dt.date(2026, 12, 25)) == (2027, 1)
    assert journal.coming_month(dt.date(2027, 1, 1)) == (2027, 1)
    assert journal.coming_month(dt.date(2027, 3, 14)) == (2027, 3)


def test_schedule_is_checked():
    assert journal.load_settings({"schedule": "monthly 25 08:00"}).schedule
    with pytest.raises(ValueError, match="schedule"):
        journal.load_settings({"schedule": "every so often"})


@pytest.mark.parametrize("year,month", [(2026, 12), (2026, 8), (2027, 2), (2027, 1)])
def test_build_has_every_page_and_working_links(tmp_path, year, month):
    s = journal.load_settings({"habits": ["Guitar", "Bass", "Phone Use"]})
    out = journal.build(s, year, month, tmp_path)
    doc = pymupdf.open(out)
    assert doc.page_count == journal.page_count(s, year, month)
    w, h = devices.DEVICES["move"].width_mm, devices.DEVICES["move"].height_mm
    assert doc[0].rect.width == pytest.approx(w * 72 / 25.4, abs=0.5)
    assert doc[0].rect.height == pytest.approx(h * 72 / 25.4, abs=0.5)
    weeks = journal.weeks_in(year, month)
    # every page's tabs link inside the document; the calendar links each day
    tabs = 5 + weeks
    cal = 2 if month == 1 else 0           # January starts with the year pages
    review = month != 1                    # ...and has no month review
    habits = cal + 1 + review              # after the calendar and its review
    first_week = habits + 2 + s.expense_pages
    for page in doc:
        targets = [link["page"] for link in page.get_links()]
        assert targets[:tabs] == [cal, habits, habits + 1, habits + 2] + [
            first_week + 2 * i for i in range(weeks)] + [first_week + 2 * weeks]
    # each calendar day goes to its week, then "Month review" to the review
    links = [link["page"] for link in doc[cal].get_links()[tabs:]]
    assert links == [first_week + 2 * (i // 7) for i in range(7 * weeks)] + [cal + 1] * review
    assert ("review" in doc[cal + 1].get_text()) == review
    assert "Days" in doc[habits].get_text() and "Average" in doc[habits + 1].get_text()
    if month == 1:
        assert "goals" in doc[1].get_text() and "December" in doc[0].get_text()
    text = doc[habits].get_text()
    assert "Phone Use" in text and "Habits" in text
    assert doc.metadata["title"] == journal.title_for(s, year, month)


def test_build_for_the_pro(tmp_path):
    s = journal.load_settings({})
    out = journal.build(s, 2026, 12, tmp_path, devices.DEVICES["pro"])
    assert pymupdf.open(out).page_count == journal.page_count(s, 2026, 12)


def test_config_rejects_bad_journal(isolated_config):
    isolated_config.write_text(isolated_config.read_text() + '\n[journal]\nbooks = 99\n')
    with pytest.raises(ValueError, match="books"):
        config.load(isolated_config)


def test_cli_journal_no_upload(isolated_config, tmp_path, capsys):
    isolated_config.write_text(isolated_config.read_text()
                               + '\n[journal]\nname = "Journal {year}-{month}"\n')
    assert cli.main(["journal", "2026-12"]) == 0
    out = capsys.readouterr().out
    assert "Journal 2026-12" in out and "not uploaded" in out
    assert (tmp_path / "out" / "journal" / "Journal 2026-12.pdf").exists()


def test_scheduled_journal_made_once_for_the_coming_month(isolated_config, monkeypatch):
    from rmsend import paper
    isolated_config.write_text(isolated_config.read_text()
                               + '\n[journal]\nschedule = "monthly 25 08:00"\n')
    cfg = config.load(isolated_config)
    cfg.upload = "cloud"
    sent = []
    monkeypatch.setattr(cli, "send", lambda f, how, folder, **kw: sent.append((f.name, folder)) or "ok")
    tz = dt.timezone.utc
    state = paper.load_state()
    assert cli.due_journal(cfg, state, dt.datetime(2026, 12, 24, 9, tzinfo=tz)) is None
    assert cli.due_journal(cfg, state, dt.datetime(2026, 12, 25, 9, tzinfo=tz)) is True
    assert sent == [("January 2027.pdf", "/Journal")]
    assert cli.due_journal(cfg, state, dt.datetime(2026, 12, 25, 10, tzinfo=tz)) is None
    state["scheduled"].clear()   # even if the schedule forgot, the month isn't made twice
    assert cli.due_journal(cfg, state, dt.datetime(2026, 12, 25, 11, tzinfo=tz)) is True
    assert len(sent) == 1 and state["journals"] == ["2027-01"]


def test_holidays():
    s = journal.load_settings({"holidays": "US"})
    names = journal.holiday_names(s, [2027])
    assert names["2027-01-18"] == "MLK Day" and names["2027-11-25"] == "Thanksgiving"
    assert names["2027-07-05"] == "Independence Day (obs.)"
    both = journal.load_settings({"holidays": ["US", "MX"]})
    assert len(journal.holiday_names(both, [2027])) > len(names)      # Mexico's days added
    assert journal.holiday_names(journal.load_settings({}), [2027]) == {}
    with pytest.raises(ValueError, match="holidays"):
        journal.load_settings({"holidays": ["XX"]})


def test_holidays_on_the_pages(tmp_path):
    s = journal.load_settings({"holidays": ["US"]})
    doc = pymupdf.open(journal.build(s, 2026, 11, tmp_path))
    calendar = " ".join(doc[0].get_text().split())   # names may wrap in their square
    assert "Thanksgiving" in calendar and "Veterans Day" in calendar
    week = next(p for p in doc if "THU 26" in p.get_text())
    assert "Thanksgiving" in week.get_text()
    assert doc.page_count == journal.page_count(s, 2026, 11)
