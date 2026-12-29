# Configuration, files and devices

[← rmsend](../README.md)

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
| `model_start` | `"off"` | start llama-server when needed and stop it after: `off` or `llama-server` ([details](pull.md#starting-the-model-automatically)) | |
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
| `summaries` | `true` | which papers get a [briefing](paper.md#top-stories-and-briefings): `false` (none), `true` (editions that ask), `"all"` (every paper) |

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
| `cover` | `"mosaic"` | the [cover](paper.md#covers): `mosaic`, `collage` or `off` |
| `masthead` | the title | the name on the cover, e.g. `"Daily Tech"` |
| `folder` | `[paper] folder` | device folder for this edition, e.g. `"/Monthly"`; can include the date: `"/Daily/{year}-{month}"` (also `{month_name}`) |
| `summaries` | `false` | a [briefing](paper.md#top-stories-and-briefings) up front (when `[paper] summaries = true`) |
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
| `RMAPI_CONFIG` | where rmapi keeps its login token |
| `XDG_CONFIG_HOME` | Linux: where rmapi's token and the systemd units go (default `~/.config`) |
| `RMSEND_SCHEDULE_DIR` | for tests: write the schedule's job files here and never call `launchctl` or `systemctl` |

## Files and folders

| Path | What's there |
|---|---|
| `~/.config/rmsend/config.toml` | your settings |
| `~/Documents/rmsend/` (`output_dir`) | every PDF and EPUB rmsend made, papers included; journals in `journal/`, forms in `forms/`, red-pen drafts in `edits/` |
| `markdown_dir` and its `attachments/` | saved articles and their images; pulled highlights |
| `notebooks_dir` | pulled handwritten notebooks and filled-in forms |
| `~/.local/state/rmsend/sent.json` | every document rmsend expects back (red-pen edits, forms, papers), by the id each one carries: what it was made from, its name and folder on the device |
| `~/.local/state/rmsend/history.json` | for papers: links already sent, your queue, long reads waiting, schedule results |
| `~/.local/state/rmsend/pull.json` | which device documents `pull` has seen |
| `~/.local/state/rmsend/cache/handwriting.json` | handwriting already read (safe to delete: it's read again) |
| `~/.local/state/rmsend/papers/` | each paper's article copies, for `pull` (kept 90 days) |
| `~/.local/state/rmsend/redpen-backup/` | your files as they were before red-pen changes were written |

(`edits.json`, `forms.json` and `paper.json` are from before `sent.json` and
`history.json`: they were read into those once and are no longer used.)
| `~/.local/state/rmsend/paper.log` | the schedule's output |
| `~/Library/LaunchAgents/com.rmsend.paper.plist` (macOS) | the schedule's job (after `rmsend schedule install`) |
| `~/.config/systemd/user/rmsend-paper.timer` and `.service` (Linux) | the schedule's job |
| `~/Library/Application Support/rmapi/rmapi.conf` (macOS), `~/.config/rmapi/rmapi.conf` (Linux) | rmapi's cloud login token (or `~/.rmapi` if that exists, or `$RMAPI_CONFIG`) |

## Devices

| `device` | Screen | Page size | Text |
|---|---|---|---|
| `move` (default) | Paper Pro Move, 7.3", 1696 × 954 at 264 ppi | 91.8 × 163.2 mm | 10 pt |
| `pro` | Paper Pro, 11.8", 2160 × 1620 at 229 ppi | 179.7 × 239.6 mm | 11 pt |

One page fills the screen, so text shows at its printed size. `--layout reflow`
and `sideways` also use the device's shape.
