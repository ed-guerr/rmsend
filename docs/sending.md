# Sending things: `rmsend URL|FILE`

[← rmsend](../README.md)

`rmsend` decides what to do from what you give it:

| Input | What happens |
|---|---|
| a web address | the article is extracted, saved as a Markdown note with its images, and turned into a PDF |
| `.md` / `.markdown` | the note is turned into a PDF |
| `.pdf` | margins cropped (default), or `--layout reflow` / `sideways` / `original` |
| `.epub` | uploaded as it is |

## Web articles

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

## Markdown notes

```
rmsend "My note.md"
```

Front matter becomes a title block (title, authors, source, date). Obsidian
syntax is translated: `[[links]]` become plain text, `![[image.png]]` embeds
become the image (found anywhere in the vault), embedded notes become an
"[embedded: name]" placeholder, callouts become quotes with their label in
bold, and `%%comments%%` are dropped. `--epub` and the `notes_margin` setting
work here too. (Notes you send aren't saved again; they're already yours.)

## PDFs

A letter or A4 page shown whole on the Move shrinks to about 45%, so 11 pt
text looks like 5 pt. rmsend has three ways to deal with that:

| Command | Best for | What happens |
|---|---|---|
| `rmsend file.pdf` | most PDFs | white margins cropped |
| `rmsend paper.pdf --layout reflow` | two-column research papers | rearranged into one screen-shaped column |
| `rmsend book.pdf --layout sideways` | books, reports, one-column technical PDFs | cut into wide strips, read with the device turned sideways |

In every case text stays real text: sharp, searchable and highlightable.
Nothing is re-typeset; each piece is a copy of part of the original page.

### Two-column papers (`--layout reflow`)

rmsend finds the gap between the columns and stacks the columns into one,
keeping full-width parts (title, abstract, wide figures) in reading order and
cutting only between lines. A PDF that isn't two-column is cropped instead.
Full-width parts are scaled down to the column width (pinch to zoom). On the
11.8" Paper Pro a reflowed column shows text at about twice its printed size,
so plain cropping is often easier there.

### Books and one-column PDFs (`--layout sideways`)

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

## Text contrast (`--ink`)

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

## Where it goes: cloud, USB or just a file

| Flag | Setting | What happens |
|---|---|---|
| `--cloud` | `upload = "cloud"` (default) | uploaded through the reMarkable cloud into `folder` (default `/Inbox`); appears after the device syncs |
| `--usb` | `upload = "usb"` | sent over the USB cable; no internet involved |
| `--no-upload` | `upload = "none"` | only the file is made, in `output_dir` |
| `-f`, `--folder FOLDER` | `folder = "/Inbox"` | device folder for cloud uploads; created if missing |
| `-d`, `--device move\|pro` | `device = "move"` | which screen to size pages for (see [Devices](configuration.md#devices)) |

**USB** needs the device plugged in and unlocked, with *Settings → Storage →
USB web interface* turned on. Files land in the folder the web interface last
had open, usually *My files* (`--folder` doesn't apply).

## All options for `rmsend URL|FILE`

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
