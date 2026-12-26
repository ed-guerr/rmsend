"""Mark reMarkable highlights in a note's own text with <mark class="rmsend">.

The note is usually the Markdown the PDF was made from, so a highlight's
words are in it. Matching ignores everything but letters and digits (case
too), so curly quotes, dashes, words hyphenated at line ends and Markdown
formatting don't get in the way. Each position in that letters-only text
remembers where it came from, so a match maps back to the exact source span.

Markers are only placed in visible prose: never in front matter, the
rmsend:start/end block, code, math, HTML, image syntax or link targets, and
the span is split at Markdown punctuation and line breaks so formatting stays
balanced. Every pull removes the old markers first, so a highlight erased on
the device disappears from the note too, and highlights you add yourself
(==like this==) are never touched.
"""

from __future__ import annotations

import re

OPEN = '<mark class="rmsend">'  # default (yellow) highlight
CLOSE = "</mark>"
OLD_MARK = re.compile(r'<mark class="rmsend"[^>]*>(.*?)</mark>', re.S)
DEFAULT_HEX = "#ffe066"


def open_tag(hex_colour: str | None) -> str:
    """Yellow uses Obsidian's own highlight colour; other colours are set inline."""
    if not hex_colour or hex_colour.lower() == DEFAULT_HEX:
        return OPEN
    return f'<mark class="rmsend" style="background: {hex_colour.lower()}">'

# Whole regions where no marker may go and whose characters don't count as text.
PROTECTED = [
    re.compile(r"\A---\n.*?\n---\n", re.S),                       # front matter
    re.compile(r"<!-- rmsend:start.*?<!-- rmsend:end -->", re.S),  # rmsend's block
    re.compile(r"^(```|~~~).*?^\1[^\n]*$", re.S | re.M),          # fenced code
    re.compile(r"\$\$.*?\$\$", re.S),                              # display math
    re.compile(r"(?<![\\$])\$(?=\S)[^$\n]*?(?<=\S)\$(?!\d)"),     # inline math
    re.compile(r"`[^`\n]+`"),                                      # inline code
    re.compile(r"!\[[^\]\n]*\]\([^)\n]*\)"),                       # images
    re.compile(r"!\[\[[^\]\n]*\]\]"),                              # embeds
    re.compile(r"\]\([^)\n]*\)"),                                  # link targets
    re.compile(r"\[\^[^\]\n]*\]"),                                 # footnote refs
    re.compile(r"<[^>\n]+>"),                                      # HTML tags
    re.compile(r"<!--.*?-->", re.S),                               # comments
    re.compile(r"^[ \t]*(?:[-+*]|\d+[.)])[ \t]+", re.M),            # list markers
]
# Single characters a marked span is split at, so it never crosses formatting.
SPLIT_AT = set("\n[]*_~=\\#>|")


def unmark(text: str) -> str:
    return OLD_MARK.sub(r"\1", text)


def _blocked(text: str) -> list[bool]:
    blocked = [c in SPLIT_AT for c in text]
    for pattern in PROTECTED:
        for m in pattern.finditer(text):
            for i in range(m.start(), m.end()):
                blocked[i] = True
    return blocked


def _index(text: str, blocked: list[bool]) -> tuple[str, list[int]]:
    """Letters and digits of the visible text, lowercased, with source offsets."""
    chars, where = [], []
    for i, c in enumerate(text):
        if not blocked[i] and c.isalnum():
            chars.append(c.lower())
            where.append(i)
    return "".join(chars), where


def _norm(text: str) -> str:
    return "".join(c.lower() for c in text if c.isalnum())


def mark(text: str, passages: list[tuple], *, min_chars: int = 8) -> tuple[str, int]:
    """Wrap each passage's text in <mark class="rmsend">.

    `passages` are (highlighted text, where it sits in the document from 0 to
    1[, colour as #rrggbb]); the position picks between repeated matches. Returns the new text and
    how many passages were marked.
    """
    text = unmark(text)
    blocked = _blocked(text)
    flat, where = _index(text, blocked)
    if not flat:
        return text, 0

    spans: list[tuple[int, int, str | None]] = []
    for passage, position, *colour in passages:
        needle = _norm(passage)
        if len(needle) < min_chars:
            continue  # too short to place reliably
        hits = [m.start() for m in re.finditer(re.escape(needle), flat)]
        if not hits:
            continue
        expected = position * len(flat)
        start = min(hits, key=lambda h: abs(h - expected))
        a, b = where[start], where[start + len(needle) - 1] + 1
        if any(a < y and x < b for x, y, _ in spans):
            continue  # overlaps one already marked
        spans.append((a, b, colour[0] if colour else None))

    # Insert from the end so earlier offsets stay valid.
    out = text
    for a, b, hex_colour in sorted(spans, reverse=True):
        tag = open_tag(hex_colour)
        pieces, i = [], a
        while i < b:
            if blocked[i]:
                i += 1
                continue
            j = i
            while j < b and not blocked[j]:
                j += 1
            piece = out[i:j]
            lead = len(piece) - len(piece.lstrip())
            trail = len(piece) - len(piece.rstrip())
            if any(c.isalnum() for c in piece):
                pieces.append((i + lead, j - trail))
            i = j
        for x, y in reversed(pieces):
            out = f"{out[:x]}{tag}{out[x:y]}{CLOSE}{out[y:]}"
    return out, len(spans)
