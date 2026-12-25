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
