# Development and roadmap

[← rmsend](../README.md)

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
