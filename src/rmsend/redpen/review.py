"""Rewording with the local model, the practice page and its score, the review
in the terminal, and what was sent (edits.json, backups).
"""

from __future__ import annotations

import datetime as dt
import difflib
import json
import re
from pathlib import Path

from .changes import Change, _short, apply, overlaps, primitives
from .source import parse

# ---------------------------------------------------------------------- rewording

ASKS = {
    "rephrase": "Rephrase it: the same meaning in different words.",
    "tighten": "Tighten it: say the same thing in fewer words.",
    "simpler": "Make it simpler: plainer words and shorter sentences.",
    "expand": "Expand it by a sentence or two, using only ideas already in the note.",
    "awk": "It reads awkwardly: make it read smoothly, keeping the meaning.",
    "example": ("It needs an example. Rewrite it with a placeholder like [example: what kind "
                "of example would help] where the example should go. Never invent the "
                "example yourself."),
}


def rewrite_prompt(doc: str, passage: str, ask: str, n: int = 3) -> str:
    if ask.startswith("tone:"):
        task = f"Rewrite it in a {ask[5:]} tone, keeping the meaning."
    else:
        task = ASKS.get(ask, f"The author's instruction: {ask}")
    count = 1 if ask == "example" else n
    return ("You are helping an author revise their own writing. The whole note, for "
            f"context:\n<<<\n{doc.strip()}\n>>>\n\nThe author marked this passage:\n"
            f"\"{passage}\"\n\n{task}\n\nKeep the author's voice and the Markdown formatting. "
            "Don't add facts that aren't in the note. Write only the new text for the passage, "
            f"not the rest of the note. Give {count} option{'s' if count > 1 else ''}, each on "
            "one line starting with its number (1., 2., 3.).")


def parse_options(reply: str) -> list[str]:
    opts = [m[1].strip().strip('"') for m in re.finditer(r"^\s*\d[.)]\s*(.+)$", reply, re.M)]
    return [o for o in opts if o] or ([reply.strip()] if reply.strip() else [])


# ---------------------------------------------------------------------- practice


def practice() -> tuple[str, list[dict]]:
    """A page to calibrate on: each paragraph says which mark to make, so the
    right answer is known and rmsend can score itself without anyone looking
    at the page."""
    items = [
        ("Strike out the word quickly.", "The fox ran home quickly.",
         {"kind": "delete", "target": "quickly."}),
        ("Strike out cat and write dog above it.", "The cat sat on the mat.",
         {"kind": "replace", "target": "cat", "text": "dog"}),
        ("Strike out big and write large in the margin, level with it.", "We saw a big house.",
         {"kind": "replace", "target": "big", "text": "large"}),
        ("Draw a caret before cold and write very above it.", "It was a cold day.",
         {"kind": "insert", "target": "a ‸ cold", "text": "very"}),
        ("Circle the words sentence is clumsy and write rephrase in the margin.",
         "This sentence is clumsy and long.",
         {"kind": "rewrite", "target": "sentence is clumsy", "text": "rephrase"}),
        ("Draw a wavy line under results were good.", "The results were good overall.",
         {"kind": "rewrite", "target": "results were good", "text": "rephrase"}),
        ("Draw a line down the left of the paragraph below and write example? in the margin.",
         "Paper helps me think. It slows me down.",
         {"kind": "rewrite", "target": "Paper helps me think. It slows me down.", "text": "example"}),
        ("Put square brackets round It is quiet. and write cut in the margin.",
         "Paper is calm. It is quiet. That is good.",
         {"kind": "delete", "target": "It is quiet."}),
        ("Underline the word lovely and write too much? in the margin.", "A lovely, lovely day.",
         {"kind": "comment", "target": "lovely,", "text": "too much?"}),
    ]
    lines = ["# Red pen practice", ""]
    expected = []
    para = 0
    for how, text, want in items:
        lines += [f"### {how}", "", text, ""]
        para += 1
        expected.append({**want, "para": para})
    lines += ["### Write the numbers of the two paragraphs below in the New ¶ order box on "
              "page 1, the other way round.", ""]
    a, b = para + 1, para + 2
    lines += [f"First of the pair (¶{a}).", "", f"Second of the pair (¶{b}).", ""]
    expected.append({"kind": "order", "target": f"¶ {b} {a}", "text": f"{b} {a}"})
    return "\n".join(lines), expected


def _plain(s: str) -> str:
    return " ".join(re.sub(r"[^\w‸ ]", " ", s.lower()).split())


def score(expected: list[dict], changes: list[Change]) -> list[tuple[dict, Change | None, str]]:
    """Each expected mark with the change found for it and a verdict."""
    out = []
    left = list(changes)
    for want in expected:
        match = next((c for c in left if _plain(c.target) == _plain(want["target"])), None)
        if match is None:
            match = next((c for c in left if (_plain(want["target"]) in _plain(c.target)
                          or (_plain(c.target) and _plain(c.target) in _plain(want["target"])))
                          and difflib.SequenceMatcher(None, _plain(c.target),
                                                      _plain(want["target"])).ratio() >= 0.75), None)
        if match is None:
            out.append((want, None, "not found"))
            continue
        left.remove(match)
        got = match.instruction if match.kind == "rewrite" else (
            " ".join(map(str, match.order)) if match.kind == "order" else match.text)
        if match.kind != want["kind"]:
            verdict = f"found, but read as {match.kind}"
        elif want.get("text") and _plain(got) != _plain(want["text"]):
            verdict = f"found, text read as \"{got}\""
        else:
            verdict = "ok"
        out.append((want, match, verdict))
    return out


# ---------------------------------------------------------------------- review


def preview(text: str, edits: list[tuple[int, int, str]], width: int = 50) -> tuple[str, str]:
    """The text round a change, before and after."""
    s = min(e[0] for e in edits)
    e = max(e[1] for e in edits)
    lo = text.rfind("\n", 0, max(0, s - width))
    lo = max(lo + 1, s - width)
    hi = text.find("\n", e + width)
    hi = min(hi if hi >= 0 else len(text), e + width)
    before = text[lo:hi]
    shifted = [(a - lo, b - lo, n) for a, b, n in edits if lo <= a and b <= hi]
    after = apply(before, shifted) if len(shifted) == len(edits) else "(change spans too far to show)"
    pre = "…" if lo > 0 else ""
    post = "…" if hi < len(text) else ""
    return (pre + " ".join(before.split()) + post, pre + " ".join(after.split()) + post)


def review(changes: list[Change], text: str, *, ask=input, say=print, rewrite=None,
           show=None) -> list[list[tuple[int, int, str]]]:
    """Step through the changes; returns the accepted ones as replacements.
    rewrite(change) gives model options for a passage; show(change) opens the
    handwriting for the writer to look at."""
    accepted: list[list[tuple[int, int, str]]] = []
    done: list[tuple[int, int, str]] = []

    def take(edits) -> None:
        if overlaps(done, edits):
            say("  ! overlaps a change already accepted: skipped")
            return
        accepted.append(edits)
        done.extend(edits)
        say("  ✓")

    total = len(changes)
    for i, c in enumerate(changes, 1):
        where = f"line {c.line}" if c.line else (c.target or "")
        say(f"\n[{i}/{total}] {where}  {c.describe()}")
        if c.kind in ("delete", "replace", "insert", "move", "order"):
            edits = primitives(c, text)
            old, new = preview(text, edits)
            say(f"    {old}\n  → {new}")
            choice = _ask(ask, "(a)ccept (s)kip (e)dit (q)uit > ", "asedq")
            if choice == "q":
                break
            if choice == "a":
                take(edits)
            elif choice == "e" and c.kind != "order":
                new_text = ask("  new text: ")
                if c.kind == "insert":
                    edits = [(c.start, c.start, (" " + new_text) if c.text.startswith(" ")
                              else new_text + " ")]
                elif c.kind == "move":
                    edits = primitives(c, text)
                else:
                    old = text[c.start:c.end]
                    lead = old[: len(old) - len(old.lstrip())]
                    trail = old[len(old.rstrip()):]
                    edits = [(c.start, c.end, lead + new_text + trail)]
                take(edits)
            continue
        if c.kind == "rewrite":
            say(f"    \"{_short(c.target, 70)}\"")
            options = c.options or (rewrite(c) if rewrite else [])
            c.options = options
            for k, o in enumerate(options, 1):
                say(f"  {k}  {o}")
            if not options:
                say("  (no model to suggest wordings: keep it as a comment or write your own)")
            keys = "".join(str(k) for k in range(1, len(options) + 1)) + "ekcsq"
            choice = _ask(ask, f"  {'(1-' + str(len(options)) + ') pick ' if options else ''}"
                          "(e)dit (k)eep original (c)omment (s)kip (q)uit > ", keys)
            if choice == "q":
                break
            if choice.isdigit():
                take(primitives(c, text, options[int(choice) - 1]))
            elif choice == "e":
                take(primitives(c, text, ask("  new text: ")))
            elif choice == "c":
                take(primitives(Change("comment", c.start, c.end, f"{c.instruction}",
                                       block_end=c.block_end), text))
            continue
        # comment / unclear
        note = c.text or ("(handwriting not read)" if c.unread else "(nothing legible)")
        say(f"    \"{_short(c.target, 70)}\"\n    note: {note}")
        keys = "ktsq" + ("r" if rewrite and c.kind == "comment" else "") + ("v" if show and c.note else "")
        prompt = "  (k)eep as comment (t)urn into an edit"
        if "r" in keys:
            prompt += " (r)ewrite with this instruction"
        if "v" in keys:
            prompt += " (v)iew the handwriting"
        prompt += " (s)kip (q)uit > "
        while True:
            choice = _ask(ask, prompt, keys)
            if choice == "v":
                show(c)
                continue
            break
        if choice == "q":
            break
        if choice == "k" and c.text:
            take(primitives(Change("comment", c.start, c.end, c.text, block_end=c.block_end), text))
        elif choice == "k":
            say("  nothing to keep")
        elif choice == "t":
            new_text = ask("  replace the passage with: ")
            take([(c.start, c.end, new_text)])
        elif choice == "r":
            r = Change("rewrite", c.start, c.end, instruction=c.text, line=c.line, target=c.target,
                       block_end=c.block_end)
            options = rewrite(r)
            for k, o in enumerate(options, 1):
                say(f"  {k}  {o}")
            keys = "".join(str(k) for k in range(1, len(options) + 1)) + "es"
            pick = _ask(ask, "  pick a number, (e)dit or (s)kip > ", keys)
            if pick.isdigit():
                take(primitives(r, text, options[int(pick) - 1]))
            elif pick == "e":
                take(primitives(r, text, ask("  new text: ")))
    return accepted


def _ask(ask, prompt: str, keys: str) -> str:
    while True:
        answer = (ask(prompt) or "").strip().lower()[:1]
        if answer and answer in keys:
            return answer


# ---------------------------------------------------------------------- state


def state_path() -> Path:
    from ..paper import state_dir
    return state_dir() / "edits.json"


def load_state() -> dict:
    try:
        return json.loads(state_path().read_text())
    except (OSError, ValueError):
        return {"files": {}}


def save_state(state: dict) -> None:
    p = state_path()
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(state, indent=1))


def backup(path: Path, text: str) -> Path:
    from ..paper import state_dir
    stamp = dt.datetime.now().strftime("%Y%m%d-%H%M%S")
    out = state_dir() / "redpen-backup" / f"{path.stem}-{stamp}{path.suffix}"
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(text, encoding="utf-8")
    return out


def changed_tokens(text: str, ranges: list[list[int]]) -> set[int]:
    """Words of the text inside ranges changed last round (shown with a ◆)."""
    src = parse(text)
    return {i for i, t in enumerate(src.tokens) if any(t.start < b and a < t.end for a, b in ranges)}


def changed_ranges(old: str, new: str) -> list[list[int]]:
    out = []
    for tag, i1, i2, j1, j2 in difflib.SequenceMatcher(None, old, new, autojunk=False).get_opcodes():
        if tag != "equal":
            out.append([j1, max(j2, j1 + 1)])
    return out
