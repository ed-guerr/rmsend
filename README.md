# rmsend

Send web articles, Markdown notes and PDFs to a reMarkable Paper Pro Move.

## Quick start

On this Mac, steps 1–2 are already done.

1. Install the tools. See [Installing](#installing): pandoc, Typst, Go, rmapi, then rmsend itself.
2. Run `rmsend doctor`. pandoc, typst and rmapi should all say `ok`.
3. Pair with the reMarkable cloud: `rmsend setup` (see [Uploading](#uploading)).
4. Send something: `rmsend https://example.com/some-article`. It appears in
   `/Inbox` on the Move after the next sync.
5. Optional: change the defaults in `~/.config/rmsend/config.toml` (see [Settings](#settings)).

rmsend is installed in editable mode, so changes to the code here take effect
right away, with no reinstall needed.

## Usage

```
rmsend https://example.com/post          # article → Move-sized PDF → cloud /Inbox
rmsend https://example.com/post --epub   # reflowable EPUB instead
rmsend paper.pdf                         # trim white margins, then upload
rmsend paper.pdf --reflow                # two-column paper → one column
rmsend "My note.md"                      # Obsidian/Markdown note → PDF
rmsend URL --usb                         # over the USB cable, no cloud
rmsend URL --no-upload                   # just make the file
rmsend doctor                            # check the setup
```

Several inputs can go in one command. Each clipped article is also saved as
Markdown (with its images) in the notes folder from the config.

## What happens

| Input | Steps |
|---|---|
| URL | fetch → extract the article (`webclip.py`) → save the `.md` note and images → pandoc → Typst → PDF at 91.8 × 163.2 mm (the Move's screen) |
| `.md` | front matter → title block; Obsidian `[[links]]`, `![[embeds]]`, callouts and `%%comments%%` translated → PDF |
| `.pdf` | crop margins (default), or `--reflow` two-column papers into Move-shaped single-column pages. Single-column PDFs given `--reflow` are cropped instead |
| `.epub` | uploaded as is |

Generated files are kept in `~/Documents/rmsend/`. Sending the same thing
again replaces the local copy, and gets a "Title (2)" name on the device
(rmsend never replaces documents on the device).

## Settings

`~/.config/rmsend/config.toml` is written with comments on first run:

```toml
upload = "cloud"          # cloud | usb | none
folder = "/Inbox"         # device folder for cloud uploads
format = "pdf"            # pdf | epub, for articles and notes
notes_margin = false      # wide right margin for handwriting
markdown_dir = "~/Documents/rmsend/articles"
output_dir = "~/Documents/rmsend"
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
uv tool install --editable ~/Developer/rmsend
```

### Installing rmapi

There's no Homebrew formula, so build the pinned release from source:

```
git clone https://github.com/ddvk/rmapi.git ~/Developer/rmsend/vendor/rmapi
cd ~/Developer/rmsend/vendor/rmapi && git checkout v0.0.35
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

`src/rmsend/webclip.py` is a copy of
the author's web-clipping script. This copy also reads
Wikipedia's 2026 math markup (TeX in `data-mw`). The original is unchanged.

Reflow is written here with PyMuPDF instead of k2pdfopt: the k2pdfopt download
sits behind a captcha and has no published checksums, and building on PyMuPDF
keeps the text as real, highlightable text. It detects a centred gutter, keeps
full-width parts (title, abstract, wide figures) in order, and cuts only between
lines.

## Next steps

**Round trip: get annotations back into the vault** (`rmsend pull`)

- **Highlights → article notes.** Download annotated documents with
  rmapi and pull out highlights and margin notes. Append them to the matching
  note in the articles folder (matched by the `source:` URL rmsend
  already writes).
- **Handwritten notebooks → the notebooks folder.** Render pages, turn the
  handwriting into text with Claude's image reading, and file each page using
  the vault templates (templates in your vault).
- **Sketches → Mermaid diagrams** (Mermaid is a text format Obsidian renders as diagrams).
- Main risk to check first: pulling highlights out of the Paper Pro's notebook
  format (`.rm` v6, via `rmscene`/`rmc`). Prove it on one annotated article
  before building the rest.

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
  with the site's error.
- Pages that build content with JavaScript may extract poorly. Try `--full-page`.
