"""The handwriting: prompts for the local model, each with the printed words
round it, and reading a piece of handwriting through the pull cache.
"""

from __future__ import annotations

import hashlib

from .marks import Layout, Note

# ---------------------------------------------------------------------- reading

PROMPT_VERSION = "1"


def _context(lay: Layout, toks: list[int], around: int = 8) -> str:
    """The printed words of a passage with a few words either side."""
    if not toks:
        return ""
    lo, hi = max(0, min(toks) - around), min(len(lay.src.tokens), max(toks) + around + 1)
    return " ".join(lay.src.tokens[t].text for t in range(lo, hi))


def _words(lay: Layout, toks: list[int]) -> str:
    return " ".join(lay.src.tokens[t].text for t in sorted(toks))


def prompt_replace(old: str, context: str) -> str:
    return ("This is a handwritten correction an author wrote over their own printed draft. "
            f"It replaces the struck-out words \"{old}\" in: \"{context}\". "
            "Transcribe the handwritten words exactly as written. Output only them. "
            "If nothing is legible, output NONE.")


def prompt_insert(before: str, after: str) -> str:
    return ("This is handwriting an author added to their own printed draft, to insert at a "
            f"caret: \"{before} ‸ {after}\". Transcribe the handwritten words exactly as "
            "written. Output only them. If nothing is legible, output NONE.")


def prompt_note(passage: str) -> str:
    return ("This is a handwritten note in the margin of a draft, beside the passage "
            f"\"{passage}\". It may be a proofreading instruction (for example: rephrase, "
            "tighten, simpler, expand, awk, stet, cut, move after ¶3, example?, tone: formal, "
            "or a new paragraph order such as order 3 1 2) "
            "or a short comment. A single word is most likely one of those instructions. "
            "Transcribe it exactly as written, on one line. Output only the text. If nothing is legible, output NONE.")


def prompt_loose(context: str) -> str:
    return ("This is handwriting between the printed lines of a draft, near the words "
            f"\"{context}\". Transcribe it exactly as written, on one line. Output only the "
            "text. If nothing is legible, output NONE.")


PROMPT_ORDER = ("These are handwritten paragraph numbers giving a new order, such as \"2 1 3\" "
                "or \"11 10 12\"; numbers can have two digits. "
                "Output only the numbers, separated by spaces. If nothing is legible, output NONE.")
PROMPT_PAGE = ("This is handwriting on a blank page an author added to their draft. Transcribe "
               "it exactly as written. Output only the transcription. If nothing is legible, "
               "output NONE.")


def read_note(n: Note, prompt: str, read) -> str | None:
    """The text of some handwriting, via read(img, prompt, key); None if unread."""
    from ..formnotes import ink_image, ink_key

    lines = [s.line for s in n.strokes]
    key = f"redpen:{PROMPT_VERSION}:{hashlib.sha1(prompt.encode()).hexdigest()[:8]}:{ink_key(lines)}"
    text = read(ink_image(lines), prompt, key)
    if text is None:
        return None
    text = " ".join(text.split())
    return "" if text.upper() in ("NONE", "NONE.") else text
