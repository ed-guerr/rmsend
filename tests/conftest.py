import os
import subprocess
from pathlib import Path

import pytest


@pytest.fixture(autouse=True)
def isolated_config(tmp_path, monkeypatch):
    """Never read or write the real ~/.config/rmsend or the notes vault."""
    cfg = tmp_path / "config.toml"
    cfg.write_text(
        f'upload = "none"\nmarkdown_dir = "{tmp_path / "notes"}"\noutput_dir = "{tmp_path / "out"}"\n')
    monkeypatch.setenv("RMSEND_CONFIG", str(cfg))
    # State (pull, paper history) and schedule jobs stay in the test's folder
    # too; with RMSEND_SCHEDULE_DIR set, launchctl/systemctl are never called.
    monkeypatch.setenv("RMSEND_STATE", str(tmp_path / "state" / "pull.json"))
    monkeypatch.setenv("RMSEND_SCHEDULE_DIR", str(tmp_path / "jobs"))
    from rmsend import config
    monkeypatch.setattr(config, "CONFIG_PATH", cfg)
    return cfg


TWO_COLUMN_TYP = r"""
#set page(paper: "us-letter", margin: 0.8in)
#set text(size: 10pt)
#set par(justify: true)
#align(center, text(16pt, weight: "bold")[A Test Paper About Columns])
#align(center)[Jane Example #h(2em) John Sample]
#v(1em)
#columns(2, gutter: 0.3in)[
#for i in range(1, 61) [
  Paragraph #i: the quick brown fox jumps over the lazy dog while the
  reflow code keeps every line whole and in reading order. MARK#i.

]
]
"""


@pytest.fixture(scope="session")
def two_column_pdf(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("pdf")
    src = d / "paper.typ"
    src.write_text(TWO_COLUMN_TYP)
    out = d / "paper.pdf"
    subprocess.run(["typst", "compile", str(src), str(out)], check=True)
    return out


ONE_COLUMN_TYP = r"""
#set page(paper: "us-letter", margin: 1.5in)
#for i in range(1, 40) [
  Sentence block #i of a plain single column document that runs the full text width. MARK#i.

]
"""


@pytest.fixture(scope="session")
def one_column_pdf(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("pdf1")
    src = d / "plain.typ"
    src.write_text(ONE_COLUMN_TYP)
    out = d / "plain.pdf"
    subprocess.run(["typst", "compile", str(src), str(out)], check=True)
    return out


BOOK_TYP = r"""
#set page(paper: "a5", margin: (x: 1.6cm, y: 1.8cm), numbering: "1")
#set text(size: 10pt)
#set par(justify: true)
#show figure.where(kind: table): set figure.caption(position: top)
#show figure.where(kind: table): set block(breakable: true)
#let filler(n, tag) = for i in range(1, n + 1) [
  #tag#i: plain body text that runs across the full column so the page has
  ordinary paragraphs between the tricky parts of this test document.

]

= Introduction HEADA
#filler(6, "INTRO")

#figure(rect(width: 70%, height: 4cm, fill: luma(200)),
        caption: [A grey box standing in for a chart. CAPFIG])

#filler(3, "MID")

== Results Section HEADB
#filler(1, "AFTERB")

#figure(
  table(columns: (auto, auto, 1fr), stroke: none, align: left,
    table.hline(), [*Name*], [*Kind*], [*Notes HEADROW*], table.hline(),
    ..for i in range(1, 31) {
      ([ROW#i], [kind #i], if calc.rem(i, 3) == 0 [
        a longer note for row #i that wraps onto a second line in this column
        CELLEND#i] else [short note #i])
    },
    table.hline()),
  caption: [A long table with rules only. CAPTAB])

#filler(2, "POST")

#block(fill: luma(235), stroke: 0.5pt, inset: 8pt, width: 100%)[
  #set text(font: "DejaVu Sans Mono", size: 8pt)
  #for i in range(1, 46) [CODE#i = compute(value, index) \ ]
]

#filler(2, "END")

$ sum_(t=1)^T log pi_theta (x_t | x_(<t)) $

#filler(2, "LAST")
"""


@pytest.fixture(scope="session")
def book_pdf(tmp_path_factory) -> Path:
    d = tmp_path_factory.mktemp("book")
    src = d / "book.typ"
    src.write_text(BOOK_TYP)
    out = d / "book.pdf"
    subprocess.run(["typst", "compile", str(src), str(out)], check=True)
    return out


@pytest.fixture(autouse=True)
def real_state_untouched():
    """No test may write the real state folder (a real rmsend run at the same
    time would trip this too)."""
    real = Path("~/.local/state/rmsend").expanduser()

    def stamps():
        return {p: p.stat().st_mtime for p in real.rglob("*") if p.is_file()} if real.is_dir() else {}
    before = stamps()
    yield
    changed = [str(p) for p, t in stamps().items() if before.get(p) != t]
    assert not changed, f"a test wrote the real state: {changed}"
