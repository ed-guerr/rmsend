# Red-pen editing: `rmsend edit`

[← rmsend](../README.md)

Mark up a draft on paper with ordinary proofreading marks, then bring the
marks back as changes you accept or skip, one by one. Nothing changes in your
file until you accept it.

```sh
rmsend edit "Why I write on paper.md"            # send it to /Edits
rmsend edit --apply "Why I write on paper.md"    # bring the marks back and review them
```

The draft arrives as wide pages, to read with the device turned sideways:
numbered lines with room between them to write, a ¶ number on every
paragraph, a margin column on the right for notes, and a **New ¶ order** box
at the top of the first page. The last page is a **key**: every mark drawn
with what it does, and the margin words. Tap **How to mark → key** at the top
of page 1 to jump to it, and **← back to the start** to return; marks made on
the key are never read. Every word on the page is tied to the
characters of your file it came from (the PDF carries the text and where each
word is), so a stroke through a word becomes an edit to exactly that word.
`--apply` fetches only that one document.

| You draw | It becomes |
|---|---|
| a line through words | delete them |
| a line through words, new words above (or in the margin, level with them) | replace them |
| a caret ‸ between words, words above | insert them |
| a circle round words, an underline, `[square brackets]`, or a line down the side of paragraphs, plus a margin note | a note on that passage (see below) |
| a wavy line under words | rephrase them |
| `order 3 1 2` in any margin, on any page (or the numbers in the New ¶ order box on page 1) | those paragraphs in that order, in their own places |
| a note in the margin beside a line | a comment on that line |

Margin notes that are instructions:

| Note | What happens |
|---|---|
| `rephrase`, `tighten`, `simpler`, `expand`, `awk`, `example?`, `tone: formal` | the local model offers up to three wordings; you pick one, edit it, keep your original or keep the note as a comment |
| `cut` | delete the passage (a whole paragraph for a line down the side) |
| `→ after ¶3`, `→ before ¶2`, `move to start`, `→ end` | move the passage there |
| `stet` | undo the strike-through it's next to |
| `order 3 1 2`, `¶ 3 1 2` or just `3 1 2` | put those paragraphs in that order |
| anything else | a comment; in the review you can also ask the model to rewrite the passage following it |

Only the handwritten words go to the local model (the replacement, the
insertion, the note), each with the printed words round it, so it knows that
"central" is replacing "very important" in "…paper is a ___ part of…". Lines
through, carets, circles and the rest are worked out from where the strokes
sit, with no model. The model's wordings never add facts that aren't in your
note, and they're labelled as its suggestions.

Ways to review:

```sh
rmsend edit --apply draft.md            # step through in the terminal: accept, skip, edit
rmsend edit --apply --critic draft.md   # write every change into the file as CriticMarkup
rmsend edit --apply --patch draft.md    # print the changes as a diff, change nothing
rmsend edit --apply --list draft.md     # only list what was found
```

`--critic` writes suggestions such as `{~~very important~>central~~}`,
`{--think that--}`, `{++very++}` and `{==notifications==}{>>red pen: which
ones?<<}`, which Obsidian's CriticMarkup plugins show and let you accept or
reject in place. In the terminal, accepted comments become
`<!-- red pen: … -->` after their paragraph, hidden in Obsidian's reading view.

The file is backed up before it's written (in
`~/.local/state/rmsend/redpen-backup/`). If you changed the file after sending
it, each change still applies as long as the lines it's on are unchanged; the
others are listed and left out. Send it again for a second round; words
changed in the last round show a small ◆.

**Calibrate first.** `rmsend edit --calibrate` sends a practice page that says
which mark to make where. Mark it up, then `rmsend edit --apply --calibrate`
scores how well each mark and word was read, from the strokes and the model's
readings, so the thresholds can be tuned to your handwriting without anyone
looking at the page.

## Word files

A Word file works the same way, and its marks come back the way Word
reviewers already know: as tracked changes and comments.

```sh
rmsend edit report.docx             # send it to /Edits
rmsend edit --apply report.docx     # writes "report (red pen).docx" beside it
```

Open `report (red pen).docx` in Word and use **Review → Accept / Reject**.
`report.docx` itself is never changed, and a second `--apply` writes
`report (red pen 2).docx` rather than over the first copy.

| Your mark | In Word |
|---|---|
| delete, replace, insert | tracked deletions and insertions, by "Red pen" |
| a note, an unreadable mark | a comment on the passage |
| `rephrase`, `tighten` and the rest | the model's first wording as a tracked change, and a comment with the other options |
| `cut` beside a paragraph, a move, a new ¶ order | whole paragraphs deleted and put in again where they go, with their formatting |

Changes are made run by run, so headings, styles, bold and italic, links and
images stay as they were. Only the body's paragraphs are shown on the device:
tables, text boxes, headers, footers and footnotes aren't, and stay as they
are. A document that already has tracked changes is refused: accept or reject
them first. `--list` works as for Markdown; `--critic` and `--patch` are for
Markdown only.

`rmsend pull` leaves red-pen documents alone.
