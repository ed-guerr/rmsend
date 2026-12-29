"""The draft as words: Markdown (or a Word file's text) parsed into blocks and
words, each word tied to the characters of the file it came from.
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

# ---------------------------------------------------------------------- source


@dataclass
class Token:
    start: int          # characters of the source file
    end: int
    text: str           # as shown on the page
    block: int
    style: str = ""     # "", "b" (bold), "i" (italic), "c" (code)


@dataclass
class Block:
    kind: str           # heading, para, item, quote, code, table, image
    start: int
    end: int
    tokens: list[int] = field(default_factory=list)
    para: int = 0       # ¶ number on the page (0 for headings)
    level: int = 0      # heading level, or list nesting
    marker: str = ""    # list bullet or number as shown
    alt: str = ""       # image description


@dataclass
class Source:
    text: str
    blocks: list[Block]
    tokens: list[Token]
    title: str

    def block_of_para(self, n: int) -> Block | None:
        return next((b for b in self.blocks if b.para == n), None)


FENCE = re.compile(r"^\s*(```|~~~)")
HEADING = re.compile(r"^(#{1,6})\s+")
ITEM = re.compile(r"^(\s*)([-*+]|\d+[.)])\s+(\[[ xX]\]\s+)?")
QUOTE = re.compile(r"^\s*>\s?")
CALLOUT = re.compile(r"\[!\w+\][+-]?\s*")
IMAGE_LINE = re.compile(r"^\s*!\[([^\]]*)\]\([^)]*\)\s*$|^\s*!\[\[([^\]]*)\]\]\s*$")
TABLE = re.compile(r"^\s*\|")
COMMENT = re.compile(r"^\s*<!--.*-->\s*$")


def _display(s: str, offset: int) -> list[tuple[str, int, str]]:
    """The characters of a line of Markdown as shown (markup removed), each
    with its position in the file and its style."""
    out: list[tuple[str, int, str]] = []
    bold = italic = False
    i = 0
    n = len(s)

    def style(code=False):
        return "c" if code else ("b" if bold else ("i" if italic else ""))

    while i < n:
        c = s[i]
        if s.startswith("<!--", i):
            j = s.find("-->", i)
            i = n if j < 0 else j + 3
            continue
        if s.startswith("![", i):
            m = re.match(r"!\[[^\]]*\]\([^)]*\)|!\[\[[^\]]*\]\]", s[i:])
            if m:
                i += m.end()
                continue
        if s.startswith("[[", i):
            j = s.find("]]", i)
            if j > 0:
                inner = s[i + 2:j]
                k = inner.rfind("|")
                base = i + 2 + (k + 1 if k >= 0 else 0)
                for d, ch in enumerate(inner[k + 1:] if k >= 0 else inner):
                    out.append((ch, offset + base + d, style()))
                i = j + 2
                continue
        if c == "[":
            m = re.match(r"\[([^\]]*)\]\([^)]*\)", s[i:])
            if m:
                for d, ch in enumerate(m[1]):
                    out.append((ch, offset + i + 1 + d, style()))
                i += m.end()
                continue
        if c == "`":
            j = s.find("`", i + 1)
            if j > 0:
                for d, ch in enumerate(s[i + 1:j]):
                    out.append((ch, offset + i + 1 + d, "c"))
                i = j + 1
                continue
        if s.startswith(("**", "__"), i):
            bold = not bold
            i += 2
            continue
        if s.startswith(("~~", "=="), i):
            i += 2
            continue
        if c == "*" or (c == "_" and (i == 0 or not s[i - 1].isalnum() or i + 1 >= n
                                      or not s[i + 1].isalnum())):
            italic = not italic
            i += 1
            continue
        if c == "\\" and i + 1 < n:
            out.append((s[i + 1], offset + i + 1, style()))
            i += 2
            continue
        out.append((c, offset + i, style()))
        i += 1
    return out


def _raw(s: str, offset: int) -> list[tuple[str, int, str]]:
    return [(c, offset + i, "c") for i, c in enumerate(s)]


def _tokens(chars: list[tuple[str, int, str]], block: int) -> list[Token]:
    toks: list[Token] = []
    cur: list[tuple[str, int, str]] = []
    for ch in [*chars, (" ", -1, "")]:
        if ch[0].isspace():
            if cur:
                toks.append(Token(cur[0][1], cur[-1][1] + 1, "".join(c for c, _, _ in cur),
                                  block, cur[0][2]))
                cur = []
        else:
            cur.append(ch)
    return toks


def front_matter_end(text: str) -> int:
    m = re.match(r"\A---\s*\n.*?\n---\s*(?:\n|\Z)", text, re.S)
    return m.end() if m else 0


def parse(text: str, name: str = "") -> Source:
    """The blocks and words of a Markdown file, each tied to its characters."""
    body = front_matter_end(text)
    title = ""
    m = re.match(r"\A---\s*\n(.*?)\n---", text, re.S)
    if m:
        t = re.search(r"^title:\s*(.+)$", m[1], re.M)
        title = t[1].strip().strip("\"'") if t else ""
    lines = []
    pos = body
    for raw in text[body:].splitlines(keepends=True):
        lines.append((pos, raw.rstrip("\n").rstrip("\r")))
        pos += len(raw)

    blocks: list[Block] = []
    tokens: list[Token] = []
    para = 0

    def add(kind: str, start: int, end: int, chars, **kw) -> None:
        nonlocal para
        b = Block(kind, start, end, **kw)
        if kind != "heading":
            para += 1
            b.para = para
        idx = len(blocks)
        for t in _tokens(chars, idx):
            b.tokens.append(len(tokens))
            tokens.append(t)
        blocks.append(b)

    i = 0
    while i < len(lines):
        off, line = lines[i]
        if not line.strip() or COMMENT.match(line):
            i += 1
            continue
        if FENCE.match(line):
            fence = FENCE.match(line)[1]
            j = i + 1
            chars = []
            while j < len(lines) and not lines[j][1].strip().startswith(fence):
                chars += _raw(lines[j][1], lines[j][0]) + [("\n", -1, "c")]
                j += 1
            end = lines[min(j, len(lines) - 1)][0] + len(lines[min(j, len(lines) - 1)][1])
            add("code", off, end, chars)
            i = j + 1
            continue
        if h := HEADING.match(line):
            if not title and len(h[1]) == 1 and not blocks:
                title = line[h.end():].strip()
            add("heading", off, off + len(line), _display(line[h.end():], off + h.end()),
                level=len(h[1]))
            i += 1
            continue
        if im := IMAGE_LINE.match(line):
            add("image", off, off + len(line), [], alt=(im[1] or im[2] or "").strip())
            i += 1
            continue
        if TABLE.match(line):
            j, chars = i, []
            while j < len(lines) and TABLE.match(lines[j][1]):
                chars += _raw(lines[j][1], lines[j][0]) + [("\n", -1, "c")]
                j += 1
            add("table", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
            i = j
            continue
        if QUOTE.match(line):
            j, chars = i, []
            while j < len(lines) and QUOTE.match(lines[j][1]):
                o, l = lines[j]
                q = QUOTE.match(l).end()
                rest = l[q:]
                c = CALLOUT.match(rest)
                if c:
                    q += c.end()
                chars += _display(l[q:], o + q) + [(" ", -1, "")]
                j += 1
            add("quote", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
            i = j
            continue
        if it := ITEM.match(line):
            depth = len(it[1].expandtabs(4)) // 2
            marker = it[2] if it[2][0].isdigit() else "•"
            if it[3]:
                marker = "☑" if it[3].strip()[1:2] in "xX" else "☐"
            chars = _display(line[it.end():], off + it.end())
            j = i + 1
            while (j < len(lines) and lines[j][1].strip() and not ITEM.match(lines[j][1])
                   and not HEADING.match(lines[j][1]) and not FENCE.match(lines[j][1])
                   and not QUOTE.match(lines[j][1]) and lines[j][1][:1] in " \t"):
                o, l = lines[j]
                lead = len(l) - len(l.lstrip())
                chars += [(" ", -1, "")] + _display(l[lead:], o + lead)
                j += 1
            add("item", off, lines[j - 1][0] + len(lines[j - 1][1]), chars,
                level=depth, marker=marker)
            i = j
            continue
        j, chars = i, []
        while (j < len(lines) and lines[j][1].strip() and not HEADING.match(lines[j][1])
               and not FENCE.match(lines[j][1]) and not ITEM.match(lines[j][1])
               and not QUOTE.match(lines[j][1]) and not TABLE.match(lines[j][1])
               and not COMMENT.match(lines[j][1])):
            o, l = lines[j]
            lead = len(l) - len(l.lstrip())
            chars += _display(l[lead:], o + lead) + [(" ", -1, "")]
            j += 1
        add("para", off, lines[j - 1][0] + len(lines[j - 1][1]), chars)
        i = j
    return Source(text, blocks, tokens, title or name)
