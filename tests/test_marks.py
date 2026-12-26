from rmsend import marks

O, C = marks.OPEN, marks.CLOSE

NOTE = """---
title: "T"
source: "https://x.org"
---
This remains astonishing to me. I thought a model with the capabilities and output quality of GPT-4 needed a datacenter class server with one or more $40,000+ GPUs.

Some *emphasised words* and a [link to the docs](https://example.com/docs) here.

- first item about cats
- second item about dogs

The model is good. Later on, the model is better.

```python
the model is not marked in code
```

<!-- rmsend:start (written by rmsend pull; changes inside are replaced) -->
> I thought a model with the capabilities and output quality of GPT-4
<!-- rmsend:end -->
"""


def test_marks_real_highlight_once_outside_rmsend_block():
    hl = ("I thought a model with the capabilities and output quality of GPT-4 "
          "needed a datacenter class server with one or more $40,000+ GPUs")
    out, n = marks.mark(NOTE, [(hl, 0.0)])
    assert n == 1
    assert f"me. {O}I thought a model" in out and f"$40,000+ GPUs{C}." in out
    assert out.count(O) == 1  # not inside the rmsend block's quote


def test_curly_quotes_hyphenation_and_formatting_are_ignored():
    out, n = marks.mark(NOTE, [("Some emphasised words and a link to the docs here", 0.2)])
    assert n == 1
    # Split around the formatting so it stays valid Markdown.
    assert f"{O}Some{C} *{O}emphasised words{C}* {O}and a{C} [{O}link to the docs{C}](https://example.com/docs) {O}here{C}" in out
    out, n = marks.mark(NOTE, [("ca- pabilities and output", 0.0)])  # line-end hyphen
    assert n == 1


def test_spans_list_items_separately():
    out, n = marks.mark(NOTE, [("first item about cats second item about dogs", 0.4)])
    assert n == 1
    assert f"- {O}first item about cats{C}\n- {O}second item about dogs{C}" in out


def test_position_picks_between_repeats_and_code_is_never_marked():
    early, _ = marks.mark(NOTE, [("the model is", 0.0)])
    late, _ = marks.mark(NOTE, [("the model is", 1.0)])
    assert f"The model is good. Later on, {O}the model is{C}" in late
    assert f"{O}The model is{C} good" in early
    assert "the model is not marked in code" in late  # code block untouched


def test_repull_replaces_marks_and_keeps_own_highlights():
    text = NOTE.replace("Some *emphasised", "==my own== Some *emphasised")
    once, _ = marks.mark(text, [("first item about cats", 0.5)])
    again, _ = marks.mark(once, [("second item about dogs", 0.5)])  # first erased on device
    assert f"{O}first item" not in again and f"{O}second item about dogs{C}" in again
    assert "==my own==" in again
    assert marks.unmark(again) == text


def test_short_or_missing_highlights_are_skipped():
    out, n = marks.mark(NOTE, [("cats", 0.5), ("words that are not in the note at all", 0.5)])
    assert n == 0 and out == NOTE


def test_colours_follow_the_device_and_unmark_cleanly():
    out, n = marks.mark(NOTE, [("first item about cats", 0.5, "#a8e6a1"),
                               ("second item about dogs", 0.5, "#ffe066")])
    assert n == 2
    assert '<mark class="rmsend" style="background: #a8e6a1">first item about cats</mark>' in out
    assert f"{O}second item about dogs{C}" in out  # yellow: Obsidian's own highlight
    assert marks.unmark(out) == NOTE
    again, _ = marks.mark(out, [])  # all erased on the device
    assert again == NOTE
