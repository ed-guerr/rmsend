# rmsend

Send web articles, Markdown notes, PDFs and a daily paper of news to a
reMarkable Paper Pro Move (or Paper Pro), and bring highlights and handwriting
back into an Obsidian vault.

## Quick start

1. Install the tools. See [Installing](#installing): pandoc, Typst, Go, rmapi, then rmsend itself.
2. Run `rmsend doctor`. pandoc, typst and rmapi should all say `ok`.
3. Pair with the reMarkable cloud: `rmsend setup` (see [Uploading](#uploading)).
4. Send something: `rmsend https://example.com/some-article`. It appears in
   `/Inbox` on the Move after the next sync.
5. Optional: change the defaults in `~/.config/rmsend/config.toml` (see [Settings](#settings)).

Installed in editable mode (as below), code changes take effect right away.
New dependencies don't: if `rmsend` fails with `ModuleNotFoundError` after an
update, run `uv tool install --editable . --reinstall` in the clone.

## Usage

```
rmsend https://example.com/post          # article → Move-sized PDF → cloud /Inbox
rmsend https://example.com/post --epub   # reflowable EPUB instead
rmsend paper.pdf                         # trim white margins, then upload
rmsend paper.pdf --reflow                # two-column paper → one column
rmsend book.pdf --sideways               # one-column PDF → wide strips, read sideways
rmsend book.pdf --ink vivid              # bold text + stronger colours, bolder figures
rmsend "My note.md"                      # Obsidian/Markdown note → PDF
rmsend URL --usb                         # over the USB cable, no cloud
rmsend URL --device pro                  # size for the 11.8" Paper Pro instead
rmsend URL --no-upload                   # just make the file
rmsend doctor                            # check the setup
rmsend pull                              # highlights + handwriting → vault
rmsend paper                             # today's tech news as one PDF → /Daily
rmsend paper world                       # another edition (tech, world, india, mexico)
rmsend queue URL                         # save an article for the next paper
rmsend schedule install                  # make papers on time (macOS)
```

Several inputs can go in one command. Each clipped article is also saved as
Markdown (with its images) in the notes folder from the config.

## What happens

| Input | Steps |
|---|---|
| URL | fetch → extract the article (`webclip.py`) → save the `.md` note and images → pandoc → Typst → PDF at 91.8 × 163.2 mm (the Move's screen) |
| `.md` | front matter → title block; Obsidian `[[links]]`, `![[embeds]]`, callouts and `%%comments%%` translated → PDF |
| `.pdf` | crop margins (default); `--reflow` two-column papers into screen-shaped single-column pages (single-column PDFs given `--reflow` are cropped instead); or `--sideways` for wide strips (see below) |
| `.epub` | uploaded as is |

Generated files are kept in `~/Documents/rmsend/`. Sending the same thing
again replaces the local copy, and gets a "Title (2)" name on the device
(rmsend never replaces documents on the device).

## Books and other one-column PDFs (`--sideways`)

A letter or A4 page shown whole on the Move shrinks to about 45%, so 11 pt text
looks like 5 pt. Held sideways, the Move is 163 mm wide, about the width of a
printed text column. `--sideways` cuts each page into strips at the gaps between
lines and stacks them onto wide pages, so text shows at about its printed size.
On the Move, the wide pages turn with the device (tested). `--turned` stores
the strips as upright pages turned a quarter instead, for readers that don't.

Nothing is re-typeset: each strip is a copy of part of the original page, with
sharp, highlightable text. What matters is where it cuts:

- only through blank pixel rows (shaded boxes and a box's side borders are fine);
- code listings and callout boxes are cut between their lines, each piece as
  wide as the box so its border stays whole;
- a table that fits on a screen stays whole; a longer one splits only between
  rows (found from wider row gaps, or from where the first column starts a new
  cell), and its header stays with its first row;
- a caption stays with its figure or table, and a heading with the text after it;
- a figure taller than the screen is shrunk to fit (pinch to zoom).

Then the output is checked against the original, page by page: every word must
land in exactly one strip, and the strips must carry the same ink as the page
(a missing image or clipped drawing shows up here). A page that fails goes out
cropped instead, with a note. `--reflow` uses the same rules and checks;
`--no-check` skips the checks. Checking takes about a minute for a 600-page book.

## Text contrast (`--ink`)

The Move's colour screen shows colours pastel and greys pale, so small grey or
coloured text looks washed out, and thin fonts (LaTeX's Latin Modern) look
faint. PDFs are rewritten so text stands out, and stays real text (sharp,
searchable, highlightable):

| `ink` | What it does |
|---|---|
| `normal` | leaves the PDF's colours as they are |
| `dark` | grey and near-black text → black; coloured text darker and more saturated. Only text: photos, shading, title bars and light text on dark bars are left alone |
| `bold` | `dark`, plus a hairline outline around each letter in its own colour (2.5% of the font size), which thickens thin fonts |
| `vivid` (default) | `bold`, plus stronger colours and bolder figures (below) |

`vivid` also changes what's drawn and pictured:

- **Drawn shapes** (title bars, box borders, chart lines): colours more
  saturated; pale tints keep their lightness, so text on them stays readable;
  grey lines darker; grey and white fills left alone.
- **Pictures**: in books, figures are usually pictures, so the text and lines
  in them are pixels the letter outline can't reach. Each picture gets more
  saturated colours and a little more contrast. In diagrams, charts and
  screenshots (mostly flat areas, mostly white or few colours) dark lines and
  letters are thickened too: each pixel takes the darkest colour near it,
  within 0.2 pt on the page or 20% of the picture's typical stroke width,
  whichever is less, so small screenshot text doesn't clog. Photos only get
  the colour change. CMYK pictures are decoded through MuPDF's colour
  management (as the page is drawn) and come back as RGB. Spot-colour,
  black-and-white (fax), masked, colour-keyed, 16-bit, JPEG 2000 and CMYK JPEG
  pictures are left alone. Light text on dark bars inside a diagram gets a
  little thinner.

Set it in the config (`ink = "vivid"`) or per send (`--ink vivid`). Darkening,
colours and pictures happen before the layout, so the checks compare against
the changed page; the letter outline is added to the finished file. Web
articles use a template whose greys are already dark; `bold` and `vivid`
thicken their letters (and `vivid` their pictures) too. This uses
[pikepdf](https://pikepdf.readthedocs.io) to read and rewrite page drawing
instructions and pictures safely.

## Daily paper (`rmsend paper`)

A bundle of the day's articles from news feeds, as one PDF in `/Daily`: a
contents page whose entries jump to each article, then the articles, each on
a new page with its source, author, date, reading time and link (and, for
Hacker News, the points and a link to the discussion).

```
rmsend paper                    # the default edition (tech)
rmsend paper world              # another edition
rmsend paper tech+mexico        # two editions in one bundle
rmsend paper india --minutes 20 # a shorter one
rmsend paper mexico --translate en   # Spanish articles in English (local model)
rmsend paper --list             # editions and sources
rmsend queue URL [URL...]       # save articles for the next paper (--list, --clear)
```

How articles are picked:

- Your saved articles (`rmsend queue`) come first.
- Then each source in turn, best first: newest for news sites, most points for
  Hacker News (stories with at least `min_points` in the last day and a half;
  text-only posts such as Ask HN are left out).
- Articles fill the edition's reading time (at 230 words a minute). One that
  would run well over the time left is passed over for a shorter one; each
  source gives at most `limit` articles (3).
- Articles already sent never come again, the same story from two sources comes
  once, and titles matching a `skip` pattern (deals, gift guides...) are left
  out. Pages that convert to under 200 words (teasers, paywalls) are skipped.
- Photos are shrunk to the screen's width, and the bundle gets the `ink` of
  the config like any PDF.

**Editions and sources.** Four editions ship in `src/rmsend/sources/`:
`tech` (the default), `world`, `india` and `mexico`, each with a pack of
sources whose feeds were checked to load and convert cleanly (`rmsend paper
--list` shows the spare ones too, such as Lobsters, Stratechery or Import AI).
Change or add to them in the config:

```toml
[paper]
folder = "/Daily"            # device folder for bundles
default = "tech"             # what plain `rmsend paper` makes

[paper.editions.tech]        # change a shipped edition: only what you set changes
schedule = "daily 06:00"
sources = ["hackernews", "simon-willison", "quanta", "interconnects"]

[paper.editions.weekend]     # an edition of your own
title = "Weekend"
sources = ["benedict-evans", "platformer", "one-useful-thing"]
minutes = 60
schedule = "sat 08:00"

[paper.editions.mexico]
translate = "bilingual"      # off (default) | en | bilingual
skip = ["fútbol"]

[paper.sources.my-blog]      # a source of your own (any RSS or Atom feed)
name = "A blog I like"
url = "https://example.com/feed.xml"
max_age_days = 7             # default 2
limit = 2                    # most articles per bundle (default 3)
# language = "es"            # translated when the edition asks
```

Source settings: `name`, `url`, `kind` (`rss`, or `hackernews` with
`min_points`), `language`, `max_age_days`, `limit`, `skip` (title patterns).
Edition settings: `title`, `sources`, `minutes`, `schedule`, `skip`,
`translate`.

**Translation.** `translate = "en"` (or `--translate en`) turns non-English
articles into English with the local model from the config (`ocr_url`, the
one that reads handwriting); `"bilingual"` keeps each paragraph and puts its
English under it as a quote, and the English title under the original. It runs
on your Mac, about a minute per article. If the model isn't running, the
articles come in their own language with a note saying so. The default is
`off`: articles stay in their language.

**Schedule.** Set when each edition comes in the config (`schedule =
"daily 06:00"`, `"weekdays 06:30"`, `"weekends 08:00"`, `"mon,thu 07:00"`),
then:

```
rmsend schedule install   # a launchd job (~/Library/LaunchAgents/com.rmsend.paper.plist)
rmsend schedule status    # next times, last results, the end of the log
rmsend schedule remove
```

The job runs `rmsend paper --due` every half hour, at login and after the Mac
wakes, and makes only the editions whose time has passed since they were last
made. Changing a time needs no reinstall. A Mac asleep at 6:00 makes the paper
when it wakes; several missed days make one paper, not several; a failed run
(offline, say) is tried again at the next check. A Mac that is shut down makes
nothing: nothing runs in the cloud, which keeps your reMarkable login on your
Mac. The job doesn't see your shell's environment (`~/.zshrc`), so if the local
model needs `LM_API_TOKEN`, scheduled translation won't have it; run those
editions by hand, or use a server without a token. Output goes to
`~/.local/state/rmsend/paper.log`.

**Highlights.** `rmsend pull` files a paper's highlights under each article:
an article you marked gets its own note in `markdown_dir` (tagged
`daily-paper`, made from the copy kept when the paper was built, pictures
included), with only its pages. Articles you didn't mark leave no note. Copies
are kept for 90 days, in `~/.local/state/rmsend/papers/`, with the list of
links already sent.

## Pulling annotations back (`rmsend pull`)

```
rmsend pull                  # everything that changed since the last pull
rmsend pull "Things we"      # only documents whose path contains this
rmsend pull --dry-run        # list what would be pulled
rmsend pull --all            # re-pull everything
rmsend pull --no-ocr         # skip handwriting recognition
```

- **Annotated articles, PDFs and EPUBs** update their note. That's the note
  rmsend saved when the article was sent (matched by the source URL stored in
  the PDF, or by `remarkable_id` after the first pull). Documents with no note
  get a new one in `markdown_dir`. Each annotated page gets:
  - its highlights as quotes (exact text, joined across lines; freehand
    highlighter strokes are matched to the words under them);
  - margin notes, read by your local vision model;
  - a picture of the page with your ink on it, saved in `attachments/`.
- **Highlights are also marked in the note's own text** with
  `<mark class="rmsend">…</mark>`, which Obsidian shows as a highlight. This
  works for notes rmsend saved when sending, since they're the PDF's source.
  Matching ignores quotes, dashes, line-end hyphens and Markdown formatting;
  repeated phrases are placed by page position; highlights shorter than 8
  letters or that can't be found are left as quotes only. Marks never go in
  code, math, links' addresses, front matter or rmsend's section, and each pull
  redraws them, so erasing a highlight on the Move unmarks it. Your own
  `==highlights==` are never touched.
- **Colours match the device.** Yellow highlights use Obsidian's own highlight
  colour; other colours become `<mark class="rmsend" style="background: …">`.
  The page images use the same colours. The Move stores highlight colours only
  as a number, so the table in `rmdoc.py` (`HIGHLIGHT_HEX`) maps each code to a
  colour: 3 yellow, 4 green, 5 pink, 14 blue, 15 orange, 16 gray (calibrated
  on a Move). Unknown codes show as yellow until they're added.
- **Handwritten notebooks** become one note each in `notebooks_dir`,
  page by page: the transcription, page tags as
  `#tags`, and a picture of each page.
- Apart from those `<mark class="rmsend">` tags, rmsend writes only between
  `<!-- rmsend:start -->` and `<!-- rmsend:end -->`, and replaces that block on
  each pull. Anything you add outside it is kept.
- Read-only on the device: `pull` only uses rmapi's `find`, `ls` and `get`.
- Handwriting results are cached by page, so unchanged pages aren't re-read.
  If the vision model is offline, notes say *(handwriting not transcribed)*
  and the document is retried on the next pull.
- State lives in `~/.local/state/rmsend/pull.json`.

### The local vision model

Handwriting is read by any OpenAI-compatible server on this Mac. Nothing is
sent anywhere else. Set `ocr_url` / `ocr_model` in the config.

- **LM Studio** (default, `http://127.0.0.1:1234/v1`): load a vision model
  (Qwen4-35B-A3B or Gemma 4 12B). If the server requires an API token, put it
  in the environment variable named by `ocr_api_key_env` (default
  `LM_API_TOKEN`), e.g. in `~/.zshrc`.
- **llama-server**, with no token needed:
  ```
  M=~/.lmstudio/models/lmstudio-community/gemma-4-12B-it-QAT-GGUF
  llama-server -m $M/gemma-4-12B-it-QAT-Q4_0.gguf --mmproj $M/mmproj-gemma-4-12B-it-QAT-BF16.gguf \
    --host 127.0.0.1 --port 8080 -c 8192 -ngl 99
  ```
  then set `ocr_url = "http://127.0.0.1:8080/v1"`. Homebrew llama.cpp 1.1.0 can't
  load Qwen4 models yet ("unknown pre-tokenizer"). Use Gemma there, or LM Studio for Qwen4.

Tested 2026-12-25 with Gemma 4 12B: "Hello / good morning" in 8 s, a margin
"Crazy!" in 6 s, both correct.

## Devices

| `device` | Screen | Page | Text |
|---|---|---|---|
| `move` (default) | Paper Pro Move, 7.3", 1696 × 954 at 264 ppi | 91.8 × 163.2 mm | 10 pt |
| `pro` | Paper Pro, 11.8", 2160 × 1620 at 229 ppi | 179.7 × 239.6 mm | 11 pt |

One page fills the screen, so text shows at its printed size. `--reflow` also
uses the device's shape. On the Paper Pro a reflowed column shows text about
twice its printed size, so plain cropping is often easier to read there.

## Settings

`~/.config/rmsend/config.toml` is written with comments on first run:

```toml
upload = "cloud"          # cloud | usb | none
device = "move"           # move (Paper Pro Move, 7.3") | pro (Paper Pro, 11.8")
folder = "/Inbox"         # device folder for cloud uploads
format = "pdf"            # pdf | epub, for articles and notes
notes_margin = false      # wide right margin for handwriting
markdown_dir = "~/Documents/rmsend/articles"   # e.g. a folder in your vault
output_dir = "~/Documents/rmsend"
notebooks_dir = "~/Documents/rmsend/notebooks"  # pull: notebooks
ocr_url = "http://127.0.0.1:1234/v1"   # pull: local vision model
ocr_model = ""                          # "" = whatever the server has loaded
ocr_api_key_env = "LM_API_TOKEN"        # env var holding the server's token
```

## Uploading

**Cloud (default)** uses [rmapi](https://github.com/ddvk/rmapi) (the
maintained ddvk fork), which talks only to reMarkable's own servers. Pair once:

```
rmsend setup
```

Get the one-time code from https://my.remarkable.com/device/browser/connect,
paste it, then type `exit` at the `[/]>` prompt. The login token is saved at
`~/Library/Application Support/rmapi/rmapi.conf`. rmsend keeps that file
readable only by you (mode 600). **Anyone with that file can read and delete
everything in your reMarkable cloud.** Never copy it into a repo. If it leaks,
remove the device at my.remarkable.com and the token stops working.

rmsend only ever adds documents: it runs `rmapi mkdir` and `rmapi put`, and
never `rm`, `mv`, `put --force` or `put --content-only`
(`tests/test_cli_upload.py` checks this).

**USB** needs the Move plugged in and unlocked, with *Settings → Storage → USB
web interface* turned on. Files go to `http://10.11.99.1/upload` and land in the
folder the web interface last had open, usually *My files*. Nothing touches
the internet.

## Installing

```
brew install pandoc typst go
git clone <this repository> rmsend && cd rmsend
uv tool install --editable .
```

### Installing rmapi

There's no Homebrew formula, so build the pinned release from source:

```
git clone https://github.com/ddvk/rmapi.git vendor/rmapi   # in the rmsend clone
cd vendor/rmapi && git checkout v0.0.35
go build -trimpath -ldflags "-s -w" -o ~/.local/bin/rmapi .
```

v0.0.35 was reviewed on 2026-12-25. Its hard-coded hosts are all reMarkable's
(`internal.cloud.remarkable.com`, `webapp-prod.cloud.remarkable.engineering`,
`document-storage-production-dot-remarkable-production.appspot.com`, see
`config/url.go`). File contents go to signed upload links that reMarkable's
server hands out, which point at reMarkable's cloud storage provider. The
`RMAPI_HOST` / `RMAPI_AUTH` / `RMAPI_DOC` environment variables redirect it
(meant for self-hosted servers), so leave them unset. Review again before moving
to a newer tag.

## Development

```
uv run pytest
```

`src/rmsend/webclip.py` started as a copy of the author's web-clipping script
from another project; this copy also reads Wikipedia's 2026 math markup (TeX
in `data-mw`).

Tests never touch your config, vault, state or launchd: `tests/conftest.py`
points `RMSEND_CONFIG`, `RMSEND_STATE` and `RMSEND_LAUNCH_AGENTS` at a
temporary folder, and with `RMSEND_LAUNCH_AGENTS` set rmsend never calls
`launchctl`. Feeds and pages are faked, so the tests need no network.

Reflow is written here with PyMuPDF instead of k2pdfopt: the k2pdfopt download
sits behind a captcha and has no published checksums, and building on PyMuPDF
keeps the text as real, highlightable text. It detects a centred gutter, keeps
full-width parts (title, abstract, wide figures) in order, and cuts only between
lines.

## Next steps

`rmsend pull` (round trip v1) is done: highlights, margin notes and notebooks.
Still to do:

- **Route notebook pages by tag into vault templates.** A page tagged `idea`,
  `decision` or `research` becomes its own note, built from a template in
  your vault. (Page tags didn't come
  through in the first test sync; confirm where the Move stores them.)
- **Sketches → Mermaid diagrams.**
- Let highlight colours carry meaning (e.g. blue = definition, pink = disagree)
  by routing or tagging the quotes by colour.

### Ideas to explore later

- **Margin questions, answered.** Write "?" in a margin or circle a term. On
  the next sync, a local model answers and adds an answers page to the end of
  the document. No developer mode needed.
- **Hand-drawn symbols as commands.** ☐ → to-do item, ★ → vault note,
  → → calendar event. The vision model reads the symbols during `pull`. No
  developer mode needed.
- **Answers in ink.** An AppLoad app on the device sends the page to the Mac's
  local model (llama-server) and draws the reply back in ink, like
  riddle and ghostwriter. Needs developer mode.

## Known limits

- Reflowed pages drop the PDF's links. Cropped pages keep web links.
- Full-width parts of a two-column paper (title block, wide figures) are scaled
  down to the column width. Pinch-zoom on the device for detail.
- Some sites block automated fetching, or need a login. Those articles fail
  with the site's error. For the daily paper, sources that did (The Guardian,
  France 24, Proceso, Animal Político) are left out of the packs; paid
  newsletters give only their free posts.
- Pages that build content with JavaScript may extract poorly. Try `--full-page`.
