# rmsend

Send web articles, Markdown notes, PDFs and a daily news paper to a reMarkable
Paper Pro Move (or Paper Pro), sized to fill its screen, and bring your
highlights and handwriting back into an Obsidian vault.

It runs on **macOS and Linux**, and everything runs on your own computer.
rmsend only ever **adds** documents to your device: it never deletes, moves or
overwrites anything there.

rmsend is an independent project, not affiliated with or endorsed by reMarkable AS.

## What it's for

| You want to… | Command | Section |
|---|---|---|
| read a web article on the Move, without ads or menus | `rmsend <url>` | [Web articles](#web-articles) |
| read or mark up one of your Markdown/Obsidian notes | `rmsend note.md` | [Markdown notes](#markdown-notes) |
| read a two-column research paper at a readable size | `rmsend paper.pdf --layout reflow` | [Two-column papers](#two-column-papers---layout-reflow) |
| read a book or technical PDF at print size | `rmsend book.pdf --layout sideways` | [Books](#books-and-one-column-pdfs---layout-sideways) |
| make faint text and washed-out colours stand out | automatic (`ink`) | [Text contrast](#text-contrast---ink) |
| get a morning bundle of tech or world news | `rmsend paper` | [Daily paper](#daily-paper-rmsend-paper) |
| keep a monthly journal: habits, sleep, expenses, weeks, books | `rmsend journal` | [Journal](#journal-rmsend-journal) |
| write ideas, decisions or book notes on forms made from your note templates | `rmsend forms` | [Forms](#forms-rmsend-forms) |
| edit a draft on paper with a red pen, then accept the changes | `rmsend edit draft.md` or `report.docx` | [Red-pen editing](#red-pen-editing-rmsend-edit) |
| get your highlights and handwriting into your notes | `rmsend pull` | [Bringing notes back](#bringing-notes-back-rmsend-pull) |

## Contents

- [Getting started](#getting-started)
- [How rmsend works](#how-rmsend-works)
- [Sending things: `rmsend URL|FILE`](#sending-things-rmsend-urlfile)
- [Daily paper: `rmsend paper`](#daily-paper-rmsend-paper)
- [Journal: `rmsend journal`](#journal-rmsend-journal)
- [Forms: `rmsend forms`](#forms-rmsend-forms)
- [Red-pen editing: `rmsend edit`](#red-pen-editing-rmsend-edit)
- [Bringing notes back: `rmsend pull`](#bringing-notes-back-rmsend-pull)
- [Configuration](#configuration)
- [Command reference](#command-reference)
- [Files and folders](#files-and-folders)
- [Devices](#devices)
- [Safety and privacy](#safety-and-privacy)
- [Troubleshooting](#troubleshooting)
- [Known limits](#known-limits)
- [Development](#development)
- [Roadmap](#roadmap)
- [License](#license)

---

## Getting started

### Quick install: `install.sh`

```
git clone <this repository> rmsend && cd rmsend
./install.sh
```

The script sets everything up on macOS (with [Homebrew](https://brew.sh)) or
Linux, and is safe to run again (after a `git pull`, say):

1. **Tools:** installs uv, pandoc and Typst if they're missing or too old:
   with Homebrew on macOS (without upgrading anything else you have), and on
   Linux into `~/.local/bin` from pinned releases checked against their
   SHA-256, so no `sudo` is needed. Linux needs `curl`, `tar`, `xz` and `git`
   (`sudo apt install curl tar xz-utils git`).
2. **rmapi:** builds the reviewed release, after checking it's the reviewed
   commit (see [Safety and privacy](#safety-and-privacy)). Go comes from
   Homebrew on macOS; on Linux a private copy is used only for this build.
3. **rmsend** itself (`uv tool install --editable .`), and the commented
   default config on first run. **An existing config is never changed**, except
   to add the model settings in step 5 if you ask for them and haven't set any.
4. **Pairing** with the reMarkable cloud, if you aren't paired: it runs
   `rmsend setup`, which asks for a one-time code from
   https://my.remarkable.com/device/browser/connect.
5. **Optional: the local model**, for translation, briefings and handwriting:
   llama.cpp (Homebrew on macOS; on Linux, install it yourself first) and
   Qwen3-VL-8B (about 10 GB, checked after downloading; LM Studio's copy is
   used if you have it), with `model_start = "llama-server"` in the config so
   it's [started when needed](#starting-the-model-automatically).
6. **Optional: the schedule** for papers (`rmsend schedule install`).
7. `rmsend doctor` to finish.

Options: `--dry-run` shows what it would do and changes nothing; `--yes` takes
the defaults without asking (the optional steps stay off); `--model`,
`--schedule` turn those steps on; `--no-pair`; `--rebuild-rmapi`.

The steps below do the same by hand.

### What you need

| | Needed for | macOS | Linux |
|---|---|---|---|
| [uv](https://docs.astral.sh/uv/) | installing rmsend (it also installs Python 3.11+ if missing) | `brew install uv` | `curl -LsSf https://astral.sh/uv/install.sh \| sh` |
| [pandoc](https://pandoc.org) 3.1.2+ | articles and notes → PDF | `brew install pandoc` | the release `.deb` / tarball (see below) |
| [Typst](https://typst.app) | articles and notes → PDF | `brew install typst` | the release tarball (see below) |
| [Go](https://go.dev) 1.23+ | building rmapi, once | `brew install go` | from [go.dev/dl](https://go.dev/dl/) |
| [rmapi](https://github.com/ddvk/rmapi) | cloud uploads and `rmsend pull` | built from source (step 2) | built from source (step 2) |
| a local vision model | handwriting in `pull`, translation in `paper` (optional) | [LM Studio](https://lmstudio.ai), or [llama.cpp](https://github.com/ggml-org/llama.cpp): `brew install llama.cpp` | LM Studio, or llama.cpp's release binaries ([see below](#the-local-vision-model)) |

USB uploads need none of rmapi or Go. Making papers on a schedule uses launchd
on macOS and a systemd user timer on Linux, both already part of the system.

### 1. Install the tools

**macOS** (with [Homebrew](https://brew.sh)):

```
brew install uv pandoc typst go
```

**Linux** (Debian/Ubuntu shown; other distributions alike). Distribution
packages of pandoc are often older than 3.1.2, the first with Typst output,
and their Go is often older than 1.23, so take the releases:

```
curl -LsSf https://astral.sh/uv/install.sh | sh
arch=$(dpkg --print-architecture)              # amd64 or arm64
curl -fLO https://github.com/jgm/pandoc/releases/download/3.15/pandoc-3.15-1-$arch.deb
sudo apt install ./pandoc-3.15-1-$arch.deb
t=$([ "$arch" = arm64 ] && echo aarch64 || echo x86_64)
curl -fL https://github.com/typst/typst/releases/download/v0.15.1/typst-$t-unknown-linux-musl.tar.xz | tar -xJ
mkdir -p ~/.local/bin && mv typst-*/typst ~/.local/bin/
# Go: download from https://go.dev/dl/ and follow its install steps
```

Make sure `~/.local/bin` is on your `PATH` (uv and rmsend install there).

**Then rmsend itself** (both systems):

```
git clone <this repository> rmsend && cd rmsend
uv tool install --editable .
```

`uv tool install --editable .` puts the `rmsend` command on your PATH. Code
changes take effect right away. New dependencies don't: after an update that
adds one, run `uv tool install --editable . --reinstall`.

### 2. Install rmapi (for cloud uploads)

[rmapi](https://github.com/ddvk/rmapi) talks to the reMarkable cloud. Build
the pinned, reviewed release (same on both systems):

```
git clone https://github.com/ddvk/rmapi.git vendor/rmapi   # inside the rmsend clone
cd vendor/rmapi && git checkout v0.0.35
go build -trimpath -ldflags "-s -w" -o ~/.local/bin/rmapi .
```

(See [Safety and privacy](#safety-and-privacy) for what was reviewed.) You can
skip this if you only ever upload over USB.

### 3. Check the setup

```
rmsend doctor
```

pandoc, typst and rmapi should say `ok`. It also reports whether you're paired
with the cloud, whether the device is reachable over USB, and whether a local
vision model is running (only needed by `rmsend pull`).

### 4. Pair with the reMarkable cloud (once)

```
rmsend setup
```

Get a one-time code at https://my.remarkable.com/device/browser/connect,
paste it, then type `exit` at the `[/]>` prompt.

### 5. Send something

```
rmsend https://example.com/some-article
```

It appears in `/Inbox` on the Move after its next sync.

### 6. Optional: change the defaults

The first run writes a commented settings file at
`~/.config/rmsend/config.toml`. See [Configuration](#configuration).

---

## How rmsend works

```
URL / .md / .pdf / .epub ──► a PDF (or EPUB) sized for your device ──► cloud, USB, or just a file
                                    │
                                    └─► articles are also saved as Markdown in your vault

device ──► rmsend pull ──► highlights, margin notes and notebooks in your vault
```

- **Settings come from three places**, in this order: a command-line flag wins
  over the config file, which wins over rmsend's built-in default. For example
  `--ink dark` overrides `ink = "vivid"` in the config for that one send.
- **Every file rmsend makes is kept** in `output_dir` (`~/Documents/rmsend`).
  Sending the same thing again replaces that local copy.
- **On the device nothing is replaced.** If a document with the same name is
  already in the folder, the new one arrives as "Title (2)".
- **Several inputs can go in one command:** `rmsend url1 url2 book.pdf`.

---

## Sending things: `rmsend URL|FILE`

`rmsend` decides what to do from what you give it:

| Input | What happens |
|---|---|
| a web address | the article is extracted, saved as a Markdown note with its images, and turned into a PDF |
| `.md` / `.markdown` | the note is turned into a PDF |
| `.pdf` | margins cropped (default), or `--layout reflow` / `sideways` / `original` |
| `.epub` | uploaded as it is |

### Web articles

```
rmsend https://example.com/post
rmsend https://example.com/post --epub        # reflowable EPUB instead of a PDF
rmsend https://example.com/post -t ai -t read-later   # extra tags on the saved note
```

1. rmsend fetches the page and finds the article in it (menus, ads and
   sidebars are dropped; images, tables, code and maths are kept).
2. It saves the article as a Markdown note in `markdown_dir` (point that at a
   folder in your vault), with its images in `attachments/`. The note's front
   matter records the title, source URL, authors and dates. Sending the same
   URL again updates that note; a different article with the same title gets
   "Title (2).md".
3. It renders a PDF whose page is exactly the size of your device's screen, so
   text appears at its printed size (10 pt on the Move). The bottom 13 mm stay
   empty, because the Move draws "page x of y" there.

Options that only matter for articles:

| Flag | What it does |
|---|---|
| `--epub` / `--pdf` | make an EPUB or a PDF (default: `format` in the config, `pdf`) |
| `-t`, `--tag TAG` | add a tag to the saved note; repeat for more |

Rarer choices are settings in the config: `save_markdown = false` to send
the PDF without saving the note, `notes_margin = true` for a wide right
margin to write in. (`--full-page`, still accepted, converts the whole page
when the article detection misses content.)

### Markdown notes

```
rmsend "My note.md"
```

Front matter becomes a title block (title, authors, source, date). Obsidian
syntax is translated: `[[links]]` become plain text, `![[image.png]]` embeds
become the image (found anywhere in the vault), embedded notes become an
"[embedded: name]" placeholder, callouts become quotes with their label in
bold, and `%%comments%%` are dropped. `--epub` and the `notes_margin` setting
work here too. (Notes you send aren't saved again; they're already yours.)

### PDFs

A letter or A4 page shown whole on the Move shrinks to about 45%, so 11 pt
text looks like 5 pt. rmsend has three ways to deal with that:

| Command | Best for | What happens |
|---|---|---|
| `rmsend file.pdf` | most PDFs | white margins cropped |
| `rmsend paper.pdf --layout reflow` | two-column research papers | rearranged into one screen-shaped column |
| `rmsend book.pdf --layout sideways` | books, reports, one-column technical PDFs | cut into wide strips, read with the device turned sideways |

In every case text stays real text: sharp, searchable and highlightable.
Nothing is re-typeset; each piece is a copy of part of the original page.

#### Two-column papers (`--layout reflow`)

rmsend finds the gap between the columns and stacks the columns into one,
keeping full-width parts (title, abstract, wide figures) in reading order and
cutting only between lines. A PDF that isn't two-column is cropped instead.
Full-width parts are scaled down to the column width (pinch to zoom). On the
11.8" Paper Pro a reflowed column shows text at about twice its printed size,
so plain cropping is often easier there.

#### Books and one-column PDFs (`--layout sideways`)

Held sideways, the Move is 163 mm wide: about the width of a printed text
column. `--layout sideways` cuts each page into strips at the gaps between lines and
stacks them onto wide pages, so text shows at about its printed size. On the
Move the wide pages turn with the device. (The `turned = true` setting stores
them as upright pages turned a quarter, for readers that don't rotate wide
pages.)

Where it cuts:

- only through blank rows of pixels (shaded boxes and a box's side borders are fine);
- code listings and callout boxes between their lines, each piece as wide as
  the box so its border stays whole;
- a table that fits on a screen stays whole; a longer one splits only between
  rows, and its header stays with its first row;
- a caption stays with its figure or table, and a heading with the text after it;
- a figure taller than the screen is shrunk to fit (pinch to zoom).

**Every page is checked** against the original: every word must land in
exactly one strip, and the strips must carry the same amount of ink as the
page (a missing image or clipped drawing shows up here). A page that fails is
sent cropped instead, and rmsend tells you which. `--layout reflow` uses the same
rules and checks. Checking takes about a minute for a 600-page book;
the `check = false` setting skips it.

Options that only matter for PDFs:

| `--layout` | What it does |
|---|---|
| `crop` (default) | margins cropped |
| `reflow` | two-column paper → one column |
| `sideways` | one-column PDF → wide strips |
| `original` | margins kept. Contrast (`ink`) still applies; with `--ink normal` too, the original file is sent untouched |

The `layout` setting changes the default. (`--reflow`, `--sideways` and
`--no-crop` still work as short forms.)

### Text contrast (`--ink`)

The Move's colour screen shows colours pastel and greys pale, so small grey or
coloured text looks washed out and thin fonts look faint. rmsend rewrites
every PDF it sends so the page stands out:

| `ink` | What it does |
|---|---|
| `normal` | leaves colours as they are |
| `dark` | grey and near-black text → black; coloured text darker and more saturated (text only) |
| `bold` | `dark`, plus a hairline outline around each letter in its own colour (2.5% of the font size), which thickens thin fonts |
| `vivid` (default) | `bold`, plus stronger colours in drawn shapes and pictures, and bolder lines and text in diagrams |

What `vivid` adds:

- **Drawn shapes** (title bars, box borders, chart lines): colours more
  saturated; pale backgrounds keep their lightness so text on them stays
  readable; grey lines darker.
- **Pictures:** figures in books are usually pictures, so the text in them is
  pixels the letter outline can't reach. Pictures get stronger colours and a
  little more contrast. In diagrams, charts and screenshots, dark lines and
  letters are also thickened slightly (by at most 0.2 pt, or 20% of the
  picture's own line width, so small screenshot text doesn't clog). Photos
  only get the colour change. A few unusual picture types (spot colour,
  black-and-white fax, masked) are left alone, and light text on a dark bar
  inside a diagram gets slightly thinner.

Set it once in the config (`ink = "bold"`) or per send (`--ink bold`).
Articles and notes use a template whose greys are already dark; `bold` and
`vivid` thicken their letters (and `vivid` their pictures) too.

### Where it goes: cloud, USB or just a file

| Flag | Setting | What happens |
|---|---|---|
| `--cloud` | `upload = "cloud"` (default) | uploaded through the reMarkable cloud into `folder` (default `/Inbox`); appears after the device syncs |
| `--usb` | `upload = "usb"` | sent over the USB cable; no internet involved |
| `--no-upload` | `upload = "none"` | only the file is made, in `output_dir` |
| `-f`, `--folder FOLDER` | `folder = "/Inbox"` | device folder for cloud uploads; created if missing |
| `-d`, `--device move\|pro` | `device = "move"` | which screen to size pages for (see [Devices](#devices)) |

**USB** needs the device plugged in and unlocked, with *Settings → Storage →
USB web interface* turned on. Files land in the folder the web interface last
had open, usually *My files* (`--folder` doesn't apply).

### All options for `rmsend URL|FILE`

| Flag | Applies to | Default (setting) | Meaning |
|---|---|---|---|
| `--pdf`, `--epub` | articles, notes | `pdf` (`format`) | output format |
| `--cloud`, `--usb`, `--no-upload` | everything | `cloud` (`upload`) | where it goes |
| `-f`, `--folder FOLDER` | cloud uploads | `/Inbox` (`folder`) | device folder |
| `-d`, `--device move\|pro` | PDFs made or resized | `move` (`device`) | screen size |
| `--ink normal\|dark\|bold\|vivid` | all PDFs | `vivid` (`ink`) | contrast |
| `--layout crop\|original\|reflow\|sideways` | PDFs | `crop` (`layout`) | how the pages are laid out |
| `-t`, `--tag TAG` | articles | | extra tag on the note; repeatable |

Settings with no option in the help: `notes_margin` (wide right margin on
articles and notes), `turned` (sideways strips as upright pages), `check`
(compare reflowed and sideways pages with the original) and `save_markdown`
(keep the article's note).

---

## Daily paper: `rmsend paper`

A bundle of the day's articles from news feeds, as one PDF in `/Daily` on your
device. It opens with a contents page whose entries jump to each article;
each article starts on a new page with its source, author, date, reading time
and link (Hacker News stories also show their points and link to the
discussion).

### Making a paper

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

### How articles are picked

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

### Covers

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

### Top stories and briefings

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
   (about 60 words, written by your [local model](#the-local-vision-model)),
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

### Long reads passed on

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

### The monthly paper, read in sittings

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

### Saving articles for later: `rmsend queue`

Found something during the day? Save it for the next paper:

```
rmsend queue https://example.com/long-read       # goes into the next paper made
rmsend queue https://example.com/story -e world  # only into the next world paper
rmsend queue --list                               # what's saved
rmsend queue --clear                              # forget everything saved
```

Saved articles always go in, even past the reading time, and leave the queue
once a paper with them has been sent.

### Translation

Spanish (and other non-English) articles stay in their language by default.
To translate, set it on the edition (`translate = "en"`) or for one run
(`--translate en`):

| `translate` | What you get |
|---|---|
| `off` (default) | articles as written |
| `en` | articles in English |
| `bilingual` | each paragraph, with its English under it as a quote; the English title under the original |

Translation uses your **local** model, LM Studio or llama.cpp's llama-server
(the same server as handwriting recognition, `ocr_url`; see
[The local vision model](#the-local-vision-model)), so nothing leaves your
computer. A short article takes about 20 seconds with Gemma 4 12B on
llama-server, and about a minute and a half with a large Qwen model in LM Studio.
If the model isn't running, the articles come untranslated, with a note at the
top saying so.

### Making papers on a schedule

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
- The job doesn't see your shell's environment (`~/.zshrc`, `~/.bashrc`). If your local
  model needs a token (`LM_API_TOKEN`), scheduled translation won't have it:
  translate those editions by hand, or use a model server without a token
  (llama-server needs none).

### Highlights in a paper

`rmsend pull` handles papers article by article: each article you highlighted
or wrote on gets its own note in `markdown_dir` (tagged `daily-paper`, made
from the copy kept when the paper was built, pictures included), with only its
own pages. Articles you didn't mark leave no note. These copies are kept for
90 days.

### Options for `rmsend paper`, `queue` and `schedule`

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

---

## Journal: `rmsend journal`

A month of planner pages to write on with the pen, with the real dates printed:

```
rmsend journal 2027-01      # or: 1 (this year), this (default), next
```

| Pages | What's on them |
|---|---|
| Year (January only) | the year at a glance (twelve small calendars), then the year's goals with a box for each quarter |
| Month | a large calendar (tap a day to go to its week), with public holidays if you set `holidays`, and a small goals / accomplished table |
| Month review (not in January) | for the end of the month: how each goal went (done, part, not), average sleep, best habit, needs work, then wins, lessons and next month's focus |
| Habits | your habits across the top, written sideways, and the days down the side: mark an X; a last row to count the days for each habit |
| Sleep | 8 pm to 10 am across the top: shade the hours you slept; an hours column, and a box for the month's average |
| Expenses | a lined ledger (date, item, category letter, amount) with the category legend |
| Weeks | two pages a week: four to-do checkboxes and lines for what happened, each day; notes |
| Books | one book a page: a box for the cover with five stars under it; title, author, dates and a progress bar beside it; lines for your thoughts |

Every page has tabs along the top (Month, Habits, Sleep, Money, the weeks,
Books) that jump to that page. Each section has its own colour, and so does
each week: its tab, its page titles, and its weekend on the calendar
match. Expense categories are colour-coded too, with income always
green. Change any of them with `colours` (sections `month`, `habits`, `sleep`,
`money`, `books`; a list for `weeks`; `categories` by letter).

The file is a PDF, so it uploads like anything else (to `/Journal` by
default) and you write on it like a notebook. Text and lines are bold, and
the pages go through the same contrast step as everything else (`ink`,
vivid by default; `--ink` to change it for one month). Months are sized for
the Move, or the Paper Pro with `--device pro`.

Set it up under `[journal]`:

```toml
[journal]
folder = "/Journal"
habits = ["Guitar", "Gym", "8k Steps", "Vitamins", "Bed @ 10", "Phone Use"]   # up to 20
categories = { I = "Income", H = "Housing", G = "Groceries", D = "Dining", O = "Other" }
books = 6              # book pages
expense_pages = 3      # ledger pages
colours = { month = "#2f6f73", weeks = ["#d4570f", "#b3202a"], categories = { I = "#1f7a4d" } }
name = "{month_name} {year}"   # the document's name; {month} is 01–12
review = true          # the month review page
year_pages = true      # January: the year at a glance and the year's goals
schedule = "monthly 25 08:00"  # make the coming month on the 25th
holidays = ["US"]      # or ["US-CA"], ["MX"], ["US", "MX"]; [] for none (the default)
```

**Holidays.** With `holidays` set, public holidays are named in red on the
calendar (in their square) and in the day's header on the week pages, and
their dates are red on January's year page. Any country the
[holidays](https://pypi.org/project/holidays/) package knows works, with a
state or province after a dash (`US-CA`, `CA-ON`); days off moved to a
Friday or Monday show as "(obs.)".

**On a schedule.** With `schedule` set, the same job that makes papers
(`rmsend schedule install`) makes the journal: on the 25th it makes next
month's, so it's waiting on the device before the 1st. A schedule in the
first half of a month (`"monthly 1 07:00"`) makes that month instead. Each
month is made once, even if the job runs again; `rmsend schedule status`
shows when the next one is due.

| Option | Effect |
|---|---|
| `MONTH` | `2026-12`, `12` (this year), `this` (default) or `next` |
| `--no-upload` / `--usb` / `-f FOLDER` | only make the file (in `output_dir/journal/`), send over USB, or another folder |
| `-d`, `--device move\|pro` | screen to size the pages for |
| `--ink normal\|dark\|bold\|vivid` | contrast (default: the config's `ink`) |

A month that is already on the device is never replaced: a second upload
arrives as "December 2026 (2)".

---

## Forms: `rmsend forms`

Your note templates (Obsidian templates such as `Idea Template.md`), made into
pages to write on. Each form goes into its own folder on the device:

```
/Forms
├── Ideas/       + New Idea
├── Research/    + New Research
├── Decisions/   + New Decision
├── Books/       + New Book
├── Projects/    + New Project
├── Meetings/    + New Meeting
└── Interviews/  + New Interview
```

To write a note, duplicate "+ New Idea" on the Move, rename the copy (for
example "Idea - Looper pedal") and write on it. The form itself stays blank,
ready for the next one.

```sh
rmsend forms              # make every form and send the ones that changed
rmsend forms idea book    # only these
rmsend forms --list       # what each form holds, page by page
```

How a template becomes a form:

| In the template | On the form |
|---|---|
| `# {{title}}` | a title line on the first page |
| front matter like `author:` | a field on the first page |
| `rating:` | five stars |
| `status: active # Options: active closed` | a box for each option |
| `type`, `tags`, `date`, `created`, values with `{{…}}` | left out: rmsend fills them in |
| a callout before the first section (`>[!summary] One sentence`) | two lines on the first page |
| `## Section` | a page of its own (the first one shares the title page) |
| `- [ ] Task` lines with names | boxes to tick, on the first page |
| an empty `- [ ]` | a page of to-do rows |
| `1.` `2.` `3.` or named items (`- Option A`) | the page split into one part each |
| `- [[ProjectName]]` | a field for the link at the top of the section |

Numbered tabs along the top link the pages. Each form's PDF carries its
template and the position of every section, so any copy can still be read
section by section after the template changes.

```toml
[forms]
templates = "~/Notes/Templates"     # your templates folder ("" = rmsend's own)
folder = "/Forms"

[forms.types]                       # name = template file, device folder, colour
Idea = { template = "Idea Template", folder = "Ideas" }
Decision = { template = "Decision Template", folder = "Decisions", colour = "#b3202a" }
```

Without `[forms]`, rmsend uses its own Idea, Research, Decision, Book,
Project, Meeting and Interview (job interviews you go to) templates. A form is sent again only when its template (or the device
or `ink`) changes; `--again` sends it anyway. A new version arrives next to the
old one ("+ New Idea (2)"), so delete the old one yourself. rmsend never
changes or deletes anything on the device.

### Forms back as notes

`rmsend pull` turns every filled-in copy into a note made from the form's
template, in `notebooks_dir` (or the form's `notes` folder):

- each part of the page is read on its own by the local model, so what you
  wrote under "Why" lands under `## Why`;
- ticked boxes come through: options set the field (`status: "closed"`), stars
  set `rating: 4`, ticked items and to-dos become `- [x]`;
- empty `- ` lines become one bullet per paragraph, `> [!quote]` gets your
  quote, numbered items and named parts (`- Option B: …`) get theirs;
- `{{title}}`, `{{date:…}}` and `{{time:…}}` are filled in (the date is when
  you duplicated the form), and `remarkable_id` is added to the front matter;
- a blank page you add after a form's page is more of that page's last section;
- pictures of the pages are at the end, folded away, to check the reading.

The note is named after the copy, without a leading "Idea - ". A copy left as
"+ New Idea" is named after the title you wrote. Pulling again updates the note
until you change it in the vault (ticking `processed`, say): from then on it is
yours and rmsend leaves it alone, wherever you move it.

```toml
[forms.types]
Book = { template = "Book Template", folder = "Books", notes = "Sources" }
```

`notes` is a folder in your vault (relative to the vault, or a full path).

---

## Red-pen editing: `rmsend edit`

Mark up a draft on paper with ordinary proofreading marks, then bring the
marks back as changes you accept or skip, one by one. Nothing changes in your
file until you accept it.

```sh
rmsend edit "Why I write on paper.md"            # send it to /Edits
rmsend edit --apply "Why I write on paper.md"    # bring the marks back and review them
```

The draft arrives as wide pages, to read with the device turned sideways:
numbered lines with room between them to write, a ¶ number on every
paragraph, a margin column on the right for notes, and a **New ¶ order** box
at the top of the first page. The last page is a **key**: every mark drawn
with what it does, and the margin words. Tap **How to mark → key** at the top
of page 1 to jump to it, and **← back to the start** to return; marks made on
the key are never read. Every word on the page is tied to the
characters of your file it came from (the PDF carries the text and where each
word is), so a stroke through a word becomes an edit to exactly that word.
`--apply` fetches only that one document.

| You draw | It becomes |
|---|---|
| a line through words | delete them |
| a line through words, new words above (or in the margin, level with them) | replace them |
| a caret ‸ between words, words above | insert them |
| a circle round words, an underline, `[square brackets]`, or a line down the side of paragraphs, plus a margin note | a note on that passage (see below) |
| a wavy line under words | rephrase them |
| `order 3 1 2` in any margin, on any page (or the numbers in the New ¶ order box on page 1) | those paragraphs in that order, in their own places |
| a note in the margin beside a line | a comment on that line |

Margin notes that are instructions:

| Note | What happens |
|---|---|
| `rephrase`, `tighten`, `simpler`, `expand`, `awk`, `example?`, `tone: formal` | the local model offers up to three wordings; you pick one, edit it, keep your original or keep the note as a comment |
| `cut` | delete the passage (a whole paragraph for a line down the side) |
| `→ after ¶3`, `→ before ¶2`, `move to start`, `→ end` | move the passage there |
| `stet` | undo the strike-through it's next to |
| `order 3 1 2`, `¶ 3 1 2` or just `3 1 2` | put those paragraphs in that order |
| anything else | a comment; in the review you can also ask the model to rewrite the passage following it |

Only the handwritten words go to the local model (the replacement, the
insertion, the note), each with the printed words round it, so it knows that
"central" is replacing "very important" in "…paper is a ___ part of…". Lines
through, carets, circles and the rest are worked out from where the strokes
sit, with no model. The model's wordings never add facts that aren't in your
note, and they're labelled as its suggestions.

Ways to review:

```sh
rmsend edit --apply draft.md            # step through in the terminal: accept, skip, edit
rmsend edit --apply --critic draft.md   # write every change into the file as CriticMarkup
rmsend edit --apply --patch draft.md    # print the changes as a diff, change nothing
rmsend edit --apply --list draft.md     # only list what was found
```

`--critic` writes suggestions such as `{~~very important~>central~~}`,
`{--think that--}`, `{++very++}` and `{==notifications==}{>>red pen: which
ones?<<}`, which Obsidian's CriticMarkup plugins show and let you accept or
reject in place. In the terminal, accepted comments become
`<!-- red pen: … -->` after their paragraph, hidden in Obsidian's reading view.

The file is backed up before it's written (in
`~/.local/state/rmsend/redpen-backup/`). If you changed the file after sending
it, each change still applies as long as the lines it's on are unchanged; the
others are listed and left out. Send it again for a second round; words
changed in the last round show a small ◆.

**Calibrate first.** `rmsend edit --calibrate` sends a practice page that says
which mark to make where. Mark it up, then `rmsend edit --apply --calibrate`
scores how well each mark and word was read, from the strokes and the model's
readings, so the thresholds can be tuned to your handwriting without anyone
looking at the page.

### Word files

A Word file works the same way, and its marks come back the way Word
reviewers already know: as tracked changes and comments.

```sh
rmsend edit report.docx             # send it to /Edits
rmsend edit --apply report.docx     # writes "report (red pen).docx" beside it
```

Open `report (red pen).docx` in Word and use **Review → Accept / Reject**.
`report.docx` itself is never changed, and a second `--apply` writes
`report (red pen 2).docx` rather than over the first copy.

| Your mark | In Word |
|---|---|
| delete, replace, insert | tracked deletions and insertions, by "Red pen" |
| a note, an unreadable mark | a comment on the passage |
| `rephrase`, `tighten` and the rest | the model's first wording as a tracked change, and a comment with the other options |
| `cut` beside a paragraph, a move, a new ¶ order | whole paragraphs deleted and put in again where they go, with their formatting |

Changes are made run by run, so headings, styles, bold and italic, links and
images stay as they were. Only the body's paragraphs are shown on the device:
tables, text boxes, headers, footers and footnotes aren't, and stay as they
are. A document that already has tracked changes is refused: accept or reject
them first. `--list` works as for Markdown; `--critic` and `--patch` are for
Markdown only.

`rmsend pull` leaves red-pen documents alone.

---

## Bringing notes back: `rmsend pull`

```
rmsend pull                  # everything that changed since the last pull
rmsend pull "Things we"      # only documents whose path on the device contains this
rmsend pull --dry-run        # list what would be pulled, change nothing
rmsend pull --all            # pull everything again, changed or not
rmsend pull --no-ocr         # skip handwriting recognition
```

| Flag | Meaning |
|---|---|
| `NAME ...` | only documents whose path contains one of these (pulled again even if unchanged) |
| `--all` | pull every document, not only changed ones |
| `--no-ocr` | don't read handwriting (pages are still saved as pictures) |
| `--dry-run` | list what would be pulled |

### What you get

- **Annotated articles, PDFs and EPUBs** update their note: the note rmsend
  saved when you sent the article (found by its source URL), or a new note in
  `markdown_dir`. Each page you marked gets:
  - its highlights as quotes (freehand highlighter strokes are matched to the
    words under them);
  - your margin notes, transcribed by your local model;
  - a picture of the page with your ink on it, in `attachments/`.
- **Highlights are marked in the note's own text** as
  `<mark class="rmsend">…</mark>`, which Obsidian shows as a highlight, in the
  same colour you used on the device (yellow, green, pink, blue, orange,
  gray). Erase a highlight on the device and the next pull unmarks it. Your
  own `==highlights==` are never touched.
- **Handwritten notebooks** become one note each in `notebooks_dir`, page by
  page: the transcription, the page's tags as `#tags`, and a picture.
- **Daily papers** go article by article (see [Highlights in a paper](#highlights-in-a-paper)).
- **Filled-in forms** become notes made from their template, each section in
  its place (see [Forms back as notes](#forms-back-as-notes)).

rmsend writes only between `<!-- rmsend:start -->` and `<!-- rmsend:end -->`
in a note (plus the highlight marks), and replaces that block on each pull.
Anything you write outside it is kept. Transcriptions are cached per page, so
unchanged pages aren't read again; if the model is offline, the note says
*(handwriting not transcribed)* and the document is tried again next time.
`pull` only reads from the device (rmapi `find`, `ls` and `get`).

### The local vision model

Handwriting is read, and papers translated, by an OpenAI-compatible model server
on your computer; nothing is sent anywhere else. Set `ocr_url` (and optionally `ocr_model`) in the config.

- **LM Studio** (default, `http://127.0.0.1:1234/v1`): load a vision model such
  as Qwen3-VL-8B or Gemma 4 12B. If the server requires an API token, put it
  in the environment variable named by `ocr_api_key_env` (default
  `LM_API_TOKEN`), for example in `~/.zshrc`.
- **llama.cpp** (`llama-server`, no token needed). Install it with
  `brew install llama.cpp` on macOS; on Linux, download a release from
  [github.com/ggml-org/llama.cpp/releases](https://github.com/ggml-org/llama.cpp/releases)
  (or build it). It needs a GGUF model and, to read handwriting, the model's
  `mmproj` file. If LM Studio has already downloaded one, use its files:
  ```
  M=~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF
  llama-server -m $M/Qwen3VL-8B-Instruct-Q8_0.gguf --mmproj $M/mmproj-Qwen3VL-8B-Instruct-F16.gguf \
    --host 127.0.0.1 --port 8080 -c 8192 -ngl 99
  ```
  or let llama-server download a model from Hugging Face with `-hf`
  (`llama-server -hf Qwen/Qwen3-VL-8B-Instruct-GGUF:Q8_0 --port 8080 -c 8192`),
  which fetches the matching `mmproj` too. Then set
  `ocr_url = "http://127.0.0.1:8080/v1"`. Translation alone works without
  `--mmproj`. Homebrew llama.cpp 1.1.0 can't load Qwen4 models yet ("unknown
  pre-tokenizer"); use Gemma there, or LM Studio for Qwen4.

The same server translates papers (`translate = "en"` or `"bilingual"`).
Models that "think" before answering (Gemma 4, Qwen) are asked not to, since
their thinking would use up the answer; with Gemma 4 12B on llama-server a
short article translates in about 20 seconds.

**Which model.** Qwen3-VL-8B (Qwen's own GGUF, `Q8_0` with the `F16` mmproj,
about 10 GB) is the suggested reader: on a cursive test page it read words
Gemma 4 12B got wrong ("OS", not "of"), and a two-page form takes about 13
seconds on an M1 Max. Gemma 4 12B (about 7 GB) also works and is a little
faster. Handwriting differs, so try models on your own with
[`python -m rmsend.ocrcompare`](#which-model-reads-your-writing-best).

#### Starting the model automatically

A scheduled paper at 06:30 needs the model running. Rather than keeping a
server up all day, rmsend can start one when a command needs it (translation,
briefing summaries, handwriting in `pull`) and stop it when the command ends:

```toml
ocr_url = "http://127.0.0.1:8080/v1"
model_start = "llama-server"
llama_model = "~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF/Qwen3VL-8B-Instruct-Q8_0.gguf"
llama_mmproj = "~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF/mmproj-Qwen3VL-8B-Instruct-F16.gguf"
llama_args = ["-c", "8192", "-ngl", "99"]   # the default
```

- llama-server is found on your PATH or in Homebrew's folders (or set
  `llama_server` to its path); it listens on `ocr_url`'s port, which must be
  on this computer. A model loads in a few seconds.
- A server already answering at `ocr_url` is used and left running: rmsend
  only stops what it started itself.
- If the model doesn't load (a wrong path, not enough memory), the paper is
  made anyway, untranslated or with opening-line summaries, and the reason is
  printed. The server's output goes to `~/.local/state/rmsend/model-server.log`.
- `model_start = "lmstudio"` does the same with LM Studio's `lms` command
  (`lms server start`, then `lms load` of `ocr_model`, which must be set).
- `rmsend doctor` shows whether the model is answering and how it would be
  started.

#### Which model reads your writing best

Handwriting differs a lot from person to person, so test models on your own.
Write a paragraph or two on a form copy or a notebook page, type the same
text into a file, and compare:

```sh
python -m rmsend.ocrcompare "OCR test" --truth wrote.txt \
  --model gemma-4-12b=~/models/gemma-4-12B-it-QAT-Q4_0.gguf,~/models/mmproj-gemma-4-12B-it-QAT-BF16.gguf
```

Your configured `llama_model` is always included (`--no-current` leaves it
out). Each model gets its own llama-server on a spare port, started and stopped
by rmsend, and reads everything afresh. You get a table like this (made-up numbers):

```
model                 errors (CER)  words found    time
qwen3-vl-8b                  2.1%        97.0%     14s
gemma-4-12B-it-QAT-Q4_0      5.8%        91.5%     31s
```

The error rate counts characters to change (spacing and list marks aside),
so type the text in reading order: the title, then each section from the top.
"Words found" ignores order. Each model's text is saved in
`output_dir/ocr-compare/`; without `--truth` the texts are printed to compare
by eye. `DOCUMENT` is part of a document's path on the device, or an `.rmdoc`
file.

---

## Configuration

### How settings work

- The file is **`~/.config/rmsend/config.toml`** ([TOML](https://toml.io)
  format). The first run writes it with every setting commented.
- **Every setting is optional.** Leave one out and the built-in default applies.
- **Flags win:** a command-line flag overrides the config for that run.
- **Mistakes are caught:** an unknown setting, a typo in a value, an edition
  naming a source that doesn't exist or a schedule rmsend can't read stops
  rmsend with a message saying which line.
- To use a different file, set `RMSEND_CONFIG=/path/to/config.toml`.

### General settings

| Setting | Default | Meaning | Flag |
|---|---|---|---|
| `upload` | `"cloud"` | `cloud`, `usb` or `none` | `--cloud` `--usb` `--no-upload` |
| `folder` | `"/Inbox"` | device folder for cloud uploads (not papers) | `-f` |
| `device` | `"move"` | `move` (Paper Pro Move) or `pro` (Paper Pro) | `-d` |
| `format` | `"pdf"` | `pdf` or `epub`, for articles and notes | `--pdf` `--epub` |
| `ink` | `"vivid"` | `normal`, `dark`, `bold` or `vivid` | `--ink` |
| `notes_margin` | `false` | wide right margin on articles and notes | |
| `layout` | `"crop"` | PDFs: `crop`, `original`, `reflow` or `sideways` | `--layout` |
| `turned` | `false` | sideways strips stored as upright pages turned a quarter | |
| `check` | `true` | compare reflowed and sideways pages with the original | |
| `save_markdown` | `true` | keep each article's Markdown note in `markdown_dir` | |
| `markdown_dir` | `"~/Documents/rmsend/articles"` | where article notes are saved and pulled highlights go; point it at a vault folder. `""` turns saving off | |
| `output_dir` | `"~/Documents/rmsend"` | where made PDFs and EPUBs are kept | |
| `notebooks_dir` | `"~/Documents/rmsend/notebooks"` | where `pull` puts handwritten notebooks | |
| `ocr_url` | `"http://127.0.0.1:1234/v1"` | local model server (handwriting, translation) | |
| `ocr_model` | `""` | model name; `""` uses whatever the server has loaded | |
| `ocr_api_key_env` | `"LM_API_TOKEN"` | name of the environment variable holding the server's token, if it needs one | |
| `model_start` | `"off"` | start the model server when needed and stop it after: `off`, `llama-server` or `lmstudio` ([details](#starting-the-model-automatically)) | |
| `llama_model` | `""` | the `.gguf` model llama-server loads | |
| `llama_mmproj` | `""` | the model's `mmproj` file (needed to read handwriting) | |
| `llama_args` | `["-c", "8192", "-ngl", "99"]` | extra llama-server options | |
| `llama_server` | `""` | path to llama-server (`""`: on PATH or Homebrew's) | |

### Paper settings: `[paper]`

Editions and sources ship in `src/rmsend/sources/*.toml`. The config's
`[paper]` section changes them or adds your own. **For an edition or source
that already exists, only the settings you write change**; everything else
keeps its shipped value.

`[paper]`:

| Setting | Default | Meaning |
|---|---|---|
| `folder` | `"/Daily"` | device folder for papers (an edition's own `folder` wins; `-f` wins over both) |
| `name` | `"{year}-{month}-{day}-{title} Paper"` | each paper's name, date first so papers sort by day ("2026-12-27-Tech Paper"); can use `{year}`, `{month}`, `{day}`, `{date}` (2026-12-27), `{month_name}` and `{title}` |
| `default` | `"tech"` | the edition plain `rmsend paper` makes |
| `summaries` | `true` | which papers get a [briefing](#top-stories-and-briefings): `false` (none), `true` (editions that ask), `"all"` (every paper) |

`[paper.editions.NAME]`:

| Setting | Default | Meaning |
|---|---|---|
| `title` | the name, capitalised | shown on the paper and in its file name ("2026-12-27-Tech Paper") |
| `name` | `[paper] name` | this edition's own naming pattern, e.g. `"{year}-{month} {title}"` for a monthly |
| `sources` | | source names, in the order they take turns |
| `minutes` | `45` | reading time to fill |
| `schedule` | none (only on request) | when to make it: `daily 06:00`, `weekdays 06:30`, `weekends 08:00`, `mon,thu 07:00`, `monthly 1 08:00` |
| `skip` | `[]` | title patterns to leave out, for every source of this edition |
| `skip_topics` | `[]` | feed categories to leave out, for every source of this edition (see the source setting) |
| `keep_topics` | `[]` | categories that keep an article a `skip_topics` match would leave out |
| `translate` | `"off"` | `off`, `en` or `bilingual` for non-English sources |
| `max_minutes` | half of `minutes` | longest article to take; longer ones are passed on to a long-read edition, or skipped |
| `min_minutes` | `0` | shortest article to take (for long-read editions) |
| `sitting_minutes` | `0` (one part) | split the paper into parts of about this many minutes |
| `long_reads` | `false` | take the articles other editions passed on as too long |
| `max_age_days` | each source's own | look back this far in every source (the monthly uses 31) |
| `cover` | `"mosaic"` | the [cover](#covers): `mosaic`, `collage` or `off` |
| `masthead` | the title | the name on the cover, e.g. `"Daily Tech"` |
| `folder` | `[paper] folder` | device folder for this edition, e.g. `"/Monthly"`; can include the date: `"/Daily/{year}-{month}"` (also `{month_name}`) |
| `summaries` | `false` | a [briefing](#top-stories-and-briefings) up front (when `[paper] summaries = true`) |
| `articles` | `true` | `false`: the briefing alone, without the articles |
| `rank` | `"turns"` | `turns` (sources take turns filling the time) or `coverage` (top stories by how many outlets carry them) |
| `top` | `20` | with `rank = "coverage"`: how many stories |
| `colour` (or `color`) | by edition | the masthead's colour, e.g. `"#1d5fd1"` (tech blue, world green, india saffron, mexico red, monthly orange, weekend purple) |

`[paper.sources.NAME]`:

| Setting | Default | Meaning |
|---|---|---|
| `name` | the key | shown in the paper |
| `url` | | the RSS or Atom feed's address (required for `rss`) |
| `kind` | `"rss"` | `rss` (any RSS/Atom feed) or `hackernews` |
| `language` | `"en"` | e.g. `"es"`; non-English sources are translated when the edition asks |
| `max_age_days` | `2` | ignore articles older than this |
| `limit` | `3` | most articles from this source in one paper |
| `skip` | `[]` | title patterns to leave out (regular expressions, any case) |
| `skip_topics` | `[]` | the feed's own categories to leave out: each pattern must match a whole category name, any case (`["(.+ )?reviews", "deals"]`) |
| `keep_topics` | `[]` | ...unless the article also has one of these (`["policy", "law"]`) |
| `max_minutes` | the edition's | longest article to take from this source |
| `read` | `true` | `false`: counts towards top stories, never fetched (sites that refuse automated reading) |
| `min_points` | `250` | `hackernews` only: minimum points |
| `days` | `1.5` | `hackernews` only: stories from this many days back (`hackernews-month` uses 31) |

`skip` patterns are regular expressions matched anywhere in the title,
ignoring case: `"deal"`, `"% off"`, `"best .* to buy"`.

### A full example

```toml
upload = "cloud"
device = "move"
ink = "vivid"
markdown_dir = "~/Obsidian/Vault/Articles"
notebooks_dir = "~/Obsidian/Vault/Notebooks"

[paper]
folder = "/Daily"
default = "tech"

# Change a shipped edition: add a schedule and pick its sources.
[paper.editions.tech]
schedule = "weekdays 06:00"
sources = ["hackernews", "simon-willison", "ars-technica", "quanta", "interconnects"]

# Keep Spanish, with the English under each paragraph, twice a week.
[paper.editions.mexico]
translate = "bilingual"
schedule = "mon,thu 07:00"
skip = ["fútbol", "horóscopo"]

# An edition of your own.
[paper.editions.weekend]
title = "Weekend"
sources = ["benedict-evans", "platformer", "one-useful-thing", "my-blog"]
minutes = 60
schedule = "sat 08:00"
long_reads = true            # also takes long reads the dailies passed on

# The shipped monthly, on the 1st, with some of your own sources.
[paper.editions.monthly]
schedule = "monthly 1 08:00"
sources = ["hackernews-month", "quanta", "my-blog", "ieee-spectrum"]

# A source of your own: any RSS or Atom feed.
[paper.sources.my-blog]
name = "A blog I like"
url = "https://example.com/feed.xml"
max_age_days = 7
limit = 2

# Change a shipped source.
[paper.sources.hackernews]
min_points = 400
```

### Environment variables

| Variable | Meaning |
|---|---|
| `RMSEND_CONFIG` | use this config file instead of `~/.config/rmsend/config.toml` |
| `RMSEND_STATE` | where `pull` keeps its state file; the paper's state goes next to it |
| `LM_API_TOKEN` | the local model's token, if it needs one (the name is set by `ocr_api_key_env`) |
| `RMAPI_CONFIG` | where rmapi keeps its login token |
| `XDG_CONFIG_HOME` | Linux: where rmapi's token and the systemd units go (default `~/.config`) |
| `RMSEND_SCHEDULE_DIR` | for tests: write the schedule's job files here and never call `launchctl` or `systemctl` |

---

## Command reference

| Command | What it does |
|---|---|
| `rmsend URL\|FILE ...` | send articles, notes, PDFs or EPUBs ([options](#all-options-for-rmsend-urlfile)) |
| `rmsend paper [EDITION ...]` | make and send a daily paper ([options](#options-for-rmsend-paper-queue-and-schedule)) |
| `rmsend journal [MONTH]` | make and send a month of journal pages ([settings](#journal-rmsend-journal)) |
| `rmsend forms [FORM ...]` | make your note templates into forms and send them ([settings](#forms-rmsend-forms)) |
| `rmsend edit FILE.md\|FILE.docx`, `--apply` | send a draft to mark up; bring the marks back as changes to review, or as tracked changes in a copy of a Word file ([how](#red-pen-editing-rmsend-edit)) |
| `rmsend queue URL ...` | save articles for the next paper |
| `rmsend schedule install\|status\|remove` | make papers on a schedule |
| `rmsend pull [NAME ...]` | bring highlights, margin notes and notebooks into the vault ([options](#bringing-notes-back-rmsend-pull)) |
| `rmsend setup` | pair with the reMarkable cloud (once) |
| `rmsend doctor` | check tools, pairing, USB and the local model |

Every command takes `-h` for its help.

---

## Files and folders

| Path | What's there |
|---|---|
| `~/.config/rmsend/config.toml` | your settings |
| `~/Documents/rmsend/` (`output_dir`) | every PDF and EPUB rmsend made, papers included; journals in `journal/`, forms in `forms/`, red-pen drafts in `edits/` |
| `markdown_dir` and its `attachments/` | saved articles and their images; pulled highlights |
| `notebooks_dir` | pulled handwritten notebooks and filled-in forms |
| `~/.local/state/rmsend/pull.json` | what `pull` has seen, and cached transcriptions |
| `~/.local/state/rmsend/paper.json` | links already sent, your queue, schedule results |
| `~/.local/state/rmsend/forms.json` | which version of each form was sent |
| `~/.local/state/rmsend/edits.json`, `redpen-backup/` | drafts sent for red-pen editing; backups made before changes were written |
| `~/.local/state/rmsend/papers/` | each paper's article copies, for `pull` (kept 90 days) |
| `~/.local/state/rmsend/paper.log` | the schedule's output |
| `~/Library/LaunchAgents/com.rmsend.paper.plist` (macOS) | the schedule's job (after `rmsend schedule install`) |
| `~/.config/systemd/user/rmsend-paper.timer` and `.service` (Linux) | the schedule's job |
| `~/Library/Application Support/rmapi/rmapi.conf` (macOS), `~/.config/rmapi/rmapi.conf` (Linux) | rmapi's cloud login token (or `~/.rmapi` if that exists, or `$RMAPI_CONFIG`) |

---

## Devices

| `device` | Screen | Page size | Text |
|---|---|---|---|
| `move` (default) | Paper Pro Move, 7.3", 1696 × 954 at 264 ppi | 91.8 × 163.2 mm | 10 pt |
| `pro` | Paper Pro, 11.8", 2160 × 1620 at 229 ppi | 179.7 × 239.6 mm | 11 pt |

One page fills the screen, so text shows at its printed size. `--layout reflow`
and `sideways` also use the device's shape.

---

## Safety and privacy

- **Add-only.** rmsend runs only `rmapi mkdir` and `rmapi put`, and never
  `rm`, `mv`, `put --force` or `put --content-only` (a test checks this).
  `pull` only reads (`find`, `ls`, `get`). A bug can't delete or overwrite
  anything on your device.
- **Your login token** (`~/Library/Application Support/rmapi/rmapi.conf` on
  macOS, `~/.config/rmapi/rmapi.conf` on Linux) is kept readable only by you (mode 600). **Anyone with that file can read and
  delete everything in your reMarkable cloud.** Never copy it into a repo. If
  it leaks, remove the device at my.remarkable.com and the token stops working.
- **Local only.** Handwriting recognition and translation use a model on your
  computer. The schedule runs on your computer, not in the cloud.
- **rmapi v0.0.35 was reviewed** (2026-12-25): its hard-coded hosts are all
  reMarkable's (`internal.cloud.remarkable.com`,
  `webapp-prod.cloud.remarkable.engineering`,
  `document-storage-production-dot-remarkable-production.appspot.com`, see
  `config/url.go`), and file contents go to signed upload links that
  reMarkable's server hands out. The `RMAPI_HOST` / `RMAPI_AUTH` / `RMAPI_DOC`
  environment variables redirect it (meant for self-hosted servers), so leave
  them unset. Review again before moving to a newer version.
- **USB uploads** go straight to the device at `10.11.99.1`; nothing touches
  the internet.

---

## Troubleshooting

| Problem | What to do |
|---|---|
| Not sure what's set up | `rmsend doctor` |
| `ModuleNotFoundError` after an update | `uv tool install --editable . --reinstall` in the clone |
| "not paired with the reMarkable cloud" | `rmsend setup` |
| Uploaded, but not on the device | wake the device and let it sync; check the folder (`/Inbox`, or `/Daily` for papers) and its sort order |
| An article fails with a site error (403, 530…) | the site blocks automated reading or needs a login; nothing to fix on your side |
| An article comes out empty or partial | the page builds its content with JavaScript: try `--full-page` |
| A sideways page "sent cropped" | a check failed for that page, so it was sent whole instead of cut wrong |
| Handwriting "not transcribed" | start LM Studio or llama-server (`rmsend doctor` shows whether it's reachable), then `rmsend pull` again |
| A paper says "Not translated" | the local model (LM Studio or llama-server) wasn't running when it was made |
| "ran out of room before answering" | the model's answer was cut off; with a thinking model, a server that ignores the request not to think. Load a non-thinking model, or turn thinking off in the server's settings |
| A scheduled paper didn't come | `rmsend schedule status` (was the computer on? see the log). Linux: were you logged in? (`loginctl enable-linger $USER`) |
| Linux: `pandoc` fails on Typst output | your pandoc is older than 3.1.2; install the release `.deb` / tarball |
| "unknown setting" or "unknown source" | a typo in the config; the message names it |

---

## Known limits

- Linux support is tested in Docker (Ubuntu 24.04 on arm64: the test suite,
  sending, papers, and the schedule under real systemd), not yet on a Linux
  desktop with a device attached.
- Reflowed pages drop the PDF's links. Cropped pages keep web links.
- Full-width parts of a two-column paper (title block, wide figures) are scaled
  down to the column width. Pinch to zoom.
- Some sites block automated fetching or need a login; paid newsletters give
  only their free posts.
- Pages that build their content with JavaScript may extract poorly.
- The Move stores highlight colours only as numbers. rmsend's table
  (`HIGHLIGHT_HEX` in `rmdoc.py`) maps them, calibrated on a Move: 3 yellow,
  4 green, 5 pink, 14 blue, 15 orange, 16 gray. Unknown codes show as yellow.
- Red-pen editing works out marks from stroke shapes. It has been checked on
  one Move practice page (10/10); a different hand may need
  `rmsend edit --calibrate` to show what it misreads. Arrows, swapping words, case marks and
  new-paragraph marks aren't read yet: write the change in the margin instead.

---

## Development

```
uv run pytest
```

- Tests never touch your config, vault, state or scheduler: `tests/conftest.py`
  points `RMSEND_CONFIG`, `RMSEND_STATE` and `RMSEND_SCHEDULE_DIR` at a
  temporary folder. Feeds and web pages are faked, so tests need no network.
  The device fixtures are real Move files with the handwriting replaced by
  synthetic strokes.
- **On Linux**, with Docker, following the Linux install steps above:
  ```
  docker build -f tests/linux/Dockerfile -t rmsend-linux .
  docker run --rm rmsend-linux                 # the test suite
  docker run --rm -it rmsend-linux bash        # try commands by hand
  ```
  `tests/linux/Dockerfile.systemd` adds a running systemd, to try
  `rmsend schedule` for real (its header has the commands).
- Layout of the code (`src/rmsend/`): `cli.py` (commands), `webclip.py`
  (article extraction; started as a copy of the author's web-clipping script
  from another project), `render.py` + `templates/page.typ` (pandoc → Typst
  PDFs), `pdftools.py` (crop, reflow, sideways and their checks), `ink.py` +
  `figures.py` (contrast), `paper.py` + `sources/` (daily paper),
  `schedule.py` (launchd / systemd), `system.py` (install hints per system), `pull.py` + `rmdoc.py` + `marks.py` + `ocr.py`
  (pulling notes back), `upload.py` (cloud and USB), `config.py`, `devices.py`.
- Reflow and sideways are written with PyMuPDF rather than k2pdfopt: the
  k2pdfopt download sits behind a captcha with no published checksums, and
  PyMuPDF keeps text as real, highlightable text.
- Commits follow [Conventional Commits](https://www.conventionalcommits.org)
  (`feat(paper): …`, `fix(pull): …`, `docs(readme): …`).

---

## Roadmap

Next:

- **Route notebook pages by tag:** a page tagged `idea`, `decision` or
  `research` becomes its own note, built from a template in your vault.
- **Sketches → Mermaid diagrams.**
- **Highlight colours with meaning** (e.g. blue = definition, pink = disagree),
  tagging the quotes by colour.

Ideas to explore later:

- **Margin questions, answered:** write "?" in a margin or circle a term; on the
  next pull a local model adds an answers page.
- **Hand-drawn symbols as commands:** ☐ → to-do, ★ → vault note, → → calendar
  event, read during `pull`.
- **Answers in ink:** a device app sends the page to the Mac's local model and
  draws the reply back in ink (needs developer mode).

---

## License

[MIT](LICENSE). rmsend uses rmapi (AGPL-3.0, built separately and run as its own
program, not bundled) and Python libraries under their own licences, including
PyMuPDF (AGPL-3.0).
