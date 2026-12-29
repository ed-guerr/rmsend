# Daily paper: `rmsend paper`

[← rmsend](../README.md)

A bundle of the day's articles from news feeds, as one PDF in `/Daily` on your
device. It opens with a contents page whose entries jump to each article;
each article starts on a new page with its source, author, date, reading time
and link (Hacker News stories also show their points and link to the
discussion).

## Making a paper

```
rmsend paper                      # the default edition (tech)
rmsend paper world                # another edition: tech, world, india, mexico, monthly, headlines, or your own
rmsend paper tech+mexico          # several editions in one bundle
rmsend paper india --minutes 20   # a shorter one
rmsend paper mexico --translate en
rmsend paper --list               # every edition and source
rmsend paper --no-upload          # just make the file (nothing is marked as sent)
```

An **edition** is a named list of sources plus how long the bundle should take
to read, and optionally when it should be made. Six ship with rmsend:

| Edition | Sources | Reading time |
|---|---|---|
| `tech` (default) | Hacker News, The Verge, Ars Technica, Simon Willison, Quanta | 45 min |
| `world` | BBC World, Al Jazeera, DW, NPR World | 30 min |
| `india` | The Hindu, The Indian Express, Scroll, Hindustan Times | 30 min |
| `mexico` | Mexico News Daily, El País México, El Universal, La Jornada (the last three in Spanish) | 30 min |
| `headlines` | the day's top 20 stories, ranked by how many outlets carry them, with a briefing up front: BBC, NPR, CBS, NBC, PBS, ABC, Al Jazeera, DW (and NYT, Washington Post, Sky, Euronews counted, not read) | about 5 min briefing + the articles ([below](#top-stories-and-briefings)) |
| `monthly` | the month's most-voted Hacker News stories, long reads other papers passed on, Quanta, IEEE Spectrum, MIT Technology Review, Rest of World | 4 hours, in 45-minute sittings ([below](#the-monthly-paper-read-in-sittings)) |

More sources ship ready to add to any edition (see `rmsend paper --list`):
Lobsters, The Register, TechCrunch, 404 Media, Rest of World, MIT Technology
Review, IEEE Spectrum, One Useful Thing, Interconnects, Import AI, Benedict
Evans, Platformer, The Pragmatic Engineer, Stratechery and Mint. Every feed was
checked to load and convert cleanly. (The Guardian, France 24, ThePrint,
Proceso and Animal Político refuse automated reading, so they're not
included.)

## How articles are picked

1. **Your saved articles come first** (see [Saving articles for later](#saving-articles-for-later-rmsend-queue)).
2. **Then the edition's sources take turns**, each offering its best article
   first: the newest for news sites, the most points for Hacker News.
3. **Articles fill the reading time**, at 230 words a minute. An article that
   would run well over the time left is passed over for a shorter one, and
   each source gives at most 3 articles (its `limit`).
4. **No article longer than half the paper** (the edition's `max_minutes`): a
   45-minute daily takes articles up to 22 minutes, so one long interview can
   never become the whole paper. Too-long articles aren't lost: they're
   [passed on](#long-reads-passed-on) to a long-read paper.
5. **Left out:**
   - articles you've already been sent (remembered for 90 days);
   - the same story from a second source;
   - titles matching a `skip` pattern, and articles the feed files under a
     `skip_topics` category (The Verge and Ars Technica leave out product
     reviews, deals and gift guides). To leave out product news altogether:

     ```toml
     [paper.editions.tech]
     skip_topics = ["gadgets", "(.+ )?reviews", "hands-on", "deals", "keyboards",
                    "laptops", "(smart)?phones", "wearables?", "tvs", "smart home"]
     keep_topics = ["policy", "law", "security"]   # "Meta ordered to stop selling…" stays
     ```

   - articles older than the source's `max_age_days` (2 days; 7 for blogs that post weekly);
   - pages that convert to under 200 words (teasers, paywalls, video pages);
   - Hacker News text-only posts (Ask HN, Tell HN), and stories under 250 points;
   - in editions with `min_minutes`, articles shorter than that.

Newsletter clutter is cut (a Substack post's comments heading and what follows),
and a post that stops at a paywall says so: *"The rest of this post is for paid
subscribers; the free part ends here."*

Photos are shrunk to the screen's width, which keeps a paper to a few MB, and
the paper gets the same `ink` treatment as any PDF.

## Covers

Each paper opens with a cover, which is also its thumbnail in My files: a
masthead in the edition's colour (the edition's name, the date, how many
articles and how long), and the articles' own preview pictures (the ones
sites show when a link is shared).

- **Mosaic** (the default): every picture edge to edge, with the masthead as
  a band across them. A daily puts the lead story's picture alone on top, then
  pairs; the monthly lays all its pictures out in rows and says how many
  sittings.
- **Collage** (`cover = "collage"`): the lead story's picture and headline,
  then rows of two pictures with their headlines; stories without a picture
  are listed below as far as there's room.

Pictures keep close to their own shape: each row is as tall as its pictures
need to fill the width side by side. Where a picture must still be cut, the
part kept is the busiest (edges, colour, faces), favouring the top; diagrams,
logos and title cards are shown whole on their own background colour instead
of being cut. With no pictures at all, the cover lists the headlines.

The cover is uploaded as the document's thumbnail whatever the device's cover
setting (rmapi's `--coverpage`). Each edition can set:

```toml
[paper.editions.tech]
masthead = "Daily Tech"   # the name on the cover (default: the edition's title)
colour = "#0b6e4f"        # the band's colour (or color); default by edition
cover = "mosaic"          # mosaic (default), collage, or off
```

The masthead name is set as large as fits the band, so longer names get smaller.

## Top stories and briefings

The `headlines` edition is the day's news at a glance:

1. **Top stories by coverage** (`rank = "coverage"`, `top = 20`): every feed
   is read, headlines about the same story are grouped (by shared names and
   words, so "Israel kills Hezbollah chief" and "Funeral held for Hezbollah
   commander killed in Israeli strike" are one story), and stories are ranked
   by how many outlets carry them, then by how high they sit in the feeds.
   When fewer than 20 stories are carried by several outlets, the list fills
   up with the feeds' top stories. Stories sent in an earlier paper are left out.
2. **Counted, not read:** sources with `read = false` (NYT, Washington Post,
   Sky, Euronews: they refuse automated reading) count towards a story's rank
   but are never fetched. Each story's article comes from the first outlet in
   the edition's `sources` that can be read.
3. **A briefing up front:** each story's headline, a 2–3 sentence summary
   (about 60 words, written by your [local model](pull.md#the-local-vision-model)),
   who reported it ("BBC News · also NPR, PBS NewsHour + 4 more"), and
   **Read →**, which jumps to the article further back. Each article ends with
   **← Back to the briefing**.

Without a local model running, each summary is the article's opening lines
and the briefing says so. Summaries take about 8 seconds each with Qwen in LM
Studio, so a 20-story paper takes 2–3 minutes to make.

**Briefings on other papers.** Any paper can have one. `[paper] summaries`
decides which do:

| `summaries` | Which papers get a briefing |
|---|---|
| `false` | none |
| `true` (default) | editions with `summaries = true` (the shipped `headlines`) |
| `"all"` | every paper |

and `--summaries` / `--no-summaries` decides for one run. An edition with
`articles = false` is the briefing alone, each summary linking to the site
(a few pages instead of a hundred or more).

## Long reads passed on

An edition with `long_reads = true` (the shipped `monthly`, or your own
weekend edition) takes the articles other papers found too long:

- When a daily meets an article longer than its limit, the article is put on a
  waiting list if some long-read edition would take it (it fits that edition's
  `max_minutes`); otherwise it's skipped. The daily says which:
  `> Dwarkesh: … (61 min) saved for a long-read paper`.
- The next long-read paper puts waiting articles first, after your saved ones,
  if they fit its own limits. A weekend edition taking up to 45 minutes gets
  the medium ones; the monthly (up to 90) gets the rest.
- Waiting articles aren't offered to the dailies again, and wait 45 days at most.
  Only papers that were actually sent add to the list (not `--no-upload`).

## The monthly paper, read in sittings

A long paper read over several sittings. Give the shipped `monthly` edition a
schedule (`schedule = "monthly 1 08:00"` for the 1st of each month) or make it
by hand with `rmsend paper monthly`.

- **About 4 hours in parts of about 45 minutes** (`minutes = 240`,
  `sitting_minutes = 45`). An article never spans two sittings; one of most of a
  sitting or longer is a sitting of its own, and the rest are shared out
  evenly, with a source's articles in different sittings where possible.
- The contents page lists the articles by part, with each part's reading time.
  Each part opens on its own heading, and the device's table of contents
  (from the toolbar) lists the parts and their articles, so you can jump to
  the next part. Each part ends with *"End of part 2. Next: part 3, about 40
  min."* The device reopens where you stopped.
- What goes in: long reads passed on by other papers, the month's Hacker News
  stories with 700+ points, and every source looking back the whole month
  (`max_age_days = 31`); articles from 8 to 90 minutes (`min_minutes`,
  `max_minutes`). Nothing already sent in another paper comes again.
- Any edition can be split into sittings: set `sitting_minutes` on it.

## Saving articles for later: `rmsend queue`

Found something during the day? Save it for the next paper:

```
rmsend queue https://example.com/long-read       # goes into the next paper made
rmsend queue https://example.com/story -e world  # only into the next world paper
rmsend queue --list                               # what's saved
rmsend queue --clear                              # forget everything saved
```

Saved articles always go in, even past the reading time, and leave the queue
once a paper with them has been sent.

## Translation

Spanish (and other non-English) articles stay in their language by default.
To translate, set it on the edition (`translate = "en"`) or for one run
(`--translate en`):

| `translate` | What you get |
|---|---|
| `off` (default) | articles as written |
| `en` | articles in English |
| `bilingual` | each paragraph, with its English under it as a quote; the English title under the original |

Translation uses your **local** model, llama.cpp's llama-server
(the same server as handwriting recognition, `ocr_url`; see
[The local vision model](pull.md#the-local-vision-model)), so nothing leaves your
computer. A short article takes about 20 seconds with Gemma 4 12B on
llama-server, and about a minute and a half with a large Qwen model in LM Studio.
If the model isn't running, the articles come untranslated, with a note at the
top saying so.

## Making papers on a schedule

Tell each edition when to come, in the config:

```toml
[paper.editions.tech]
schedule = "daily 06:00"

[paper.editions.world]
schedule = "sat 07:00"
```

Then turn the schedule on once:

```
rmsend schedule install   # set up the background job
rmsend schedule status    # what's scheduled, next times, last results, recent log
rmsend schedule remove    # turn it off
```

Schedule formats: `daily 06:00`, `weekdays 06:30`, `weekends 08:00`, days
separated by commas (`mon,thu 07:00`), or a day of the month (`monthly 1 08:00`;
a day past a month's end means its last day, so `monthly 31` is always the
last day). Times are your computer's local time, 24-hour.

How it behaves:

- `install` sets up a job with the system's own scheduler that runs
  `rmsend paper --due` every half hour, and at login, after waking or after
  booting. `--due` makes only the editions whose time has passed since they
  were last made.
  - **macOS:** a launchd job, `~/Library/LaunchAgents/com.rmsend.paper.plist`.
  - **Linux:** a systemd user timer and service,
    `~/.config/systemd/user/rmsend-paper.timer` and `.service` (see them with
    `systemctl --user list-timers`). systemd runs user timers only while you're
    logged in; on a server or a machine you don't stay logged in to, run
    `loginctl enable-linger $USER` once so it runs anyway.
- **Changing a time** is just editing the config; no reinstall needed.
- **Computer asleep at 6:00?** The paper is made when it wakes. Several
  missed days make one paper, not several.
- **Offline?** A failed run is tried again at the next check.
- **Just turned it on in the evening?** An edition that has never been made
  waits for its next time instead of arriving at once.
- **Computer off?** Nothing is made. Nothing runs in the cloud, which keeps
  your reMarkable login on your computer. The device doesn't need to be awake:
  the paper waits in the cloud until it syncs.
- Output goes to `~/.local/state/rmsend/paper.log` (`rmsend schedule status`
  shows the end of it).
- The job doesn't see your shell's environment (`~/.zshrc`, `~/.bashrc`);
  llama-server needs none of it.

## Highlights in a paper

`rmsend pull` handles papers article by article: each article you highlighted
or wrote on gets its own note in `markdown_dir` (tagged `daily-paper`, made
from the copy kept when the paper was built, pictures included), with only its
own pages. Articles you didn't mark leave no note. These copies are kept for
90 days.

## Options for `rmsend paper`, `queue` and `schedule`

| Command and flag | Meaning |
|---|---|
| `rmsend paper [EDITION ...]` | make a paper; join editions with `+` (default: `[paper] default`, `tech`) |
| `--minutes N` | reading time to fill (default: the edition's `minutes`) |
| `--summaries` / `--no-summaries` | a briefing up front, or not, for this run (default: [`summaries`](#top-stories-and-briefings)) |
| `--translate off\|en\|bilingual` | translate non-English articles for this run (default: the edition's `translate`) |
| `--list` | show every edition and source |
| `--due` | make the scheduled editions that are due (what the schedule runs) |
| `--cloud`, `--usb`, `--no-upload` | where it goes (default: `upload`); with `--no-upload` nothing is marked as sent |
| `-f`, `--folder FOLDER` | device folder (default: `[paper] folder`, `/Daily`) |
| `rmsend queue URL ...` | save articles for the next paper |
| `-e`, `--edition NAME` | only for that edition's next paper |
| `--list` / `--clear` | show / forget what's saved |
| `rmsend schedule install\|status\|remove` | turn the schedule on, check it, turn it off |
