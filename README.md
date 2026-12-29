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
| read a web article on the Move, without ads or menus | `rmsend <url>` | [Web articles](docs/sending.md#web-articles) |
| read or mark up one of your Markdown/Obsidian notes | `rmsend note.md` | [Markdown notes](docs/sending.md#markdown-notes) |
| read a two-column research paper at a readable size | `rmsend paper.pdf --layout reflow` | [Two-column papers](docs/sending.md#two-column-papers---layout-reflow) |
| read a book or technical PDF at print size | `rmsend book.pdf --layout sideways` | [Books](docs/sending.md#books-and-one-column-pdfs---layout-sideways) |
| make faint text and washed-out colours stand out | automatic (`ink`) | [Text contrast](docs/sending.md#text-contrast---ink) |
| get a morning bundle of tech or world news | `rmsend paper` | [Daily paper](docs/paper.md#daily-paper-rmsend-paper) |
| keep a monthly journal: habits, sleep, expenses, weeks, books | `rmsend journal` | [Journal](docs/journal.md#journal-rmsend-journal) |
| write ideas, decisions or book notes on forms made from your note templates | `rmsend forms` | [Forms](docs/forms.md#forms-rmsend-forms) |
| edit a draft on paper with a red pen, then accept the changes | `rmsend edit draft.md` or `report.docx` | [Red-pen editing](docs/red-pen.md#red-pen-editing-rmsend-edit) |
| get your highlights and handwriting into your notes | `rmsend pull` | [Bringing notes back](docs/pull.md#bringing-notes-back-rmsend-pull) |

## Quick start

```
git clone <this repository> rmsend && cd rmsend
./install.sh          # tools, rmapi, rmsend, pairing with the cloud; asks before the optional steps
rmsend doctor         # checks everything is in place
```

Then:

| Command | What it does | More |
|---|---|---|
| `rmsend URL\|FILE` | send an article, a note or a PDF, sized for your device | [Sending things](docs/sending.md) |
| `rmsend paper` | today's paper of news articles | [Daily paper](docs/paper.md) |
| `rmsend pull` | bring highlights and handwriting back into your notes | [Bringing notes back](docs/pull.md) |
| `rmsend journal` | a month of planner pages | [Journal](docs/journal.md) |
| `rmsend forms` | your note templates as forms to write on | [Forms](docs/forms.md) |
| `rmsend edit FILE` | mark up a draft with a red pen, then accept the changes | [Red-pen editing](docs/red-pen.md) |

Installing by hand, on macOS or Linux: [docs/install.md](docs/install.md).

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

## Documentation

- [Installing](docs/install.md): what's needed and the steps by hand
- [Sending things](docs/sending.md): articles, notes, PDFs, layouts and contrast
- [Daily paper](docs/paper.md): editions, sources, covers, briefings, translation, schedule
- [Journal](docs/journal.md) and [Forms](docs/forms.md)
- [Red-pen editing](docs/red-pen.md): Markdown and Word drafts
- [Bringing notes back](docs/pull.md): highlights, handwriting, the local model
- [Configuration, files and devices](docs/configuration.md)
- [Command reference](docs/reference.md)
- [Troubleshooting and known limits](docs/troubleshooting.md)
- [Development and roadmap](docs/development.md)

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

## License

[MIT](LICENSE). rmsend uses rmapi (AGPL-3.0, built separately and run as its own
program, not bundled) and Python libraries under their own licences, including
PyMuPDF (AGPL-3.0).
