"""What differs between macOS and Linux: how to install the tools rmsend runs."""

from __future__ import annotations

import sys

IS_MAC = sys.platform == "darwin"

_MAC = {
    "pandoc": "brew install pandoc",
    "typst": "brew install typst",
}
_LINUX = {
    # Distribution packages of pandoc are often older than 3.1.2, the first
    # with Typst output; the release .deb or tarball always works.
    "pandoc": "install pandoc 3.1.2 or newer: https://github.com/jgm/pandoc/releases",
    "typst": "install typst: https://github.com/typst/typst/releases",
}


def install_hint(tool: str) -> str:
    if tool == "rmapi":
        return "see docs/install.md (Install rmapi)"
    return (_MAC if IS_MAC else _LINUX).get(tool, f"install {tool}")
