# Bringing notes back: `rmsend pull`

[← rmsend](../README.md)

```
rmsend pull                  # everything that changed since the last pull
rmsend pull "Things we"      # only documents whose path on the device contains this
rmsend pull --dry-run        # list what would be pulled, change nothing
rmsend pull --all            # pull everything again, changed or not
rmsend pull --no-ocr         # skip handwriting recognition
```

| Flag | Meaning |
|---|---|
| `NAME ...` | only documents whose path contains one of these (pulled again even if unchanged) |
| `--all` | pull every document, not only changed ones |
| `--no-ocr` | don't read handwriting (pages are still saved as pictures) |
| `--dry-run` | list what would be pulled |

## What you get

- **Annotated articles, PDFs and EPUBs** update their note: the note rmsend
  saved when you sent the article (found by its source URL), or a new note in
  `markdown_dir`. Each page you marked gets:
  - its highlights as quotes (freehand highlighter strokes are matched to the
    words under them);
  - your margin notes, transcribed by your local model;
  - a picture of the page with your ink on it, in `attachments/`.
- **Highlights are marked in the note's own text** as
  `<mark class="rmsend">…</mark>`, which Obsidian shows as a highlight, in the
  same colour you used on the device (yellow, green, pink, blue, orange,
  gray). Erase a highlight on the device and the next pull unmarks it. Your
  own `==highlights==` are never touched.
- **Handwritten notebooks** become one note each in `notebooks_dir`, page by
  page: the transcription, the page's tags as `#tags`, and a picture.
- **Daily papers** go article by article (see [Highlights in a paper](paper.md#highlights-in-a-paper)).
- **Filled-in forms** become notes made from their template, each section in
  its place (see [Forms back as notes](forms.md#forms-back-as-notes)).

rmsend writes only between `<!-- rmsend:start -->` and `<!-- rmsend:end -->`
in a note (plus the highlight marks), and replaces that block on each pull.
Anything you write outside it is kept. Transcriptions are cached per page, so
unchanged pages aren't read again; if the model is offline, the note says
*(handwriting not transcribed)* and the document is tried again next time.
`pull` only reads from the device (rmapi `find`, `ls` and `get`).

## The local vision model

Handwriting is read, and papers translated, by llama.cpp's `llama-server` on
your computer; nothing is sent anywhere else. `ocr_url` (default
`http://127.0.0.1:8080/v1`) is where it answers. Any other OpenAI-compatible
server you run yourself works too: point `ocr_url` at it.

- **llama.cpp** (`llama-server`, no token needed). Install it with
  `brew install llama.cpp` on macOS; on Linux, download a release from
  [github.com/ggml-org/llama.cpp/releases](https://github.com/ggml-org/llama.cpp/releases)
  (or build it). It needs a GGUF model and, to read handwriting, the model's
  `mmproj` file. If LM Studio has already downloaded one, use its files:
  ```
  M=~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF
  llama-server -m $M/Qwen3VL-8B-Instruct-Q8_0.gguf --mmproj $M/mmproj-Qwen3VL-8B-Instruct-F16.gguf \
    --host 127.0.0.1 --port 8080 -c 8192 -ngl 99
  ```
  or let llama-server download a model from Hugging Face with `-hf`
  (`llama-server -hf Qwen/Qwen3-VL-8B-Instruct-GGUF:Q8_0 --port 8080 -c 8192`),
  which fetches the matching `mmproj` too. Then set
  `ocr_url = "http://127.0.0.1:8080/v1"`. Translation alone works without
  `--mmproj`. Homebrew llama.cpp 1.1.0 can't load Qwen4 models yet ("unknown
  pre-tokenizer"); use Gemma there, or LM Studio for Qwen4.

The same server translates papers (`translate = "en"` or `"bilingual"`).
Models that "think" before answering (Gemma 4, Qwen) are asked not to, since
their thinking would use up the answer; with Gemma 4 12B on llama-server a
short article translates in about 20 seconds.

**Which model.** Qwen3-VL-8B (Qwen's own GGUF, `Q8_0` with the `F16` mmproj,
about 10 GB) is the suggested reader: on a cursive test page it read words
Gemma 4 12B got wrong ("OS", not "of"), and a two-page form takes about 13
seconds on an M1 Max. Gemma 4 12B (about 7 GB) also works and is a little
faster. Handwriting differs, so try models on your own with
[`python -m rmsend.ocrcompare`](#which-model-reads-your-writing-best).

### Starting the model automatically

A scheduled paper at 06:30 needs the model running. Rather than keeping a
server up all day, rmsend can start one when a command needs it (translation,
briefing summaries, handwriting in `pull`) and stop it when the command ends:

```toml
ocr_url = "http://127.0.0.1:8080/v1"
model_start = "llama-server"
llama_model = "~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF/Qwen3VL-8B-Instruct-Q8_0.gguf"
llama_mmproj = "~/.lmstudio/models/Qwen/Qwen3-VL-8B-Instruct-GGUF/mmproj-Qwen3VL-8B-Instruct-F16.gguf"
llama_args = ["-c", "8192", "-ngl", "99"]   # the default
```

- llama-server is found on your PATH or in Homebrew's folders (or set
  `llama_server` to its path); it listens on `ocr_url`'s port, which must be
  on this computer. A model loads in a few seconds.
- A server already answering at `ocr_url` is used and left running: rmsend
  only stops what it started itself.
- If the model doesn't load (a wrong path, not enough memory), the paper is
  made anyway, untranslated or with opening-line summaries, and the reason is
  printed. The server's output goes to `~/.local/state/rmsend/model-server.log`.
- `rmsend doctor` shows whether the model is answering and how it would be
  started.

### Which model reads your writing best

Handwriting differs a lot from person to person, so test models on your own.
Write a paragraph or two on a form copy or a notebook page, type the same
text into a file, and compare:

```sh
python -m rmsend.ocrcompare "OCR test" --truth wrote.txt \
  --model gemma-4-12b=~/models/gemma-4-12B-it-QAT-Q4_0.gguf,~/models/mmproj-gemma-4-12B-it-QAT-BF16.gguf
```

Your configured `llama_model` is always included (`--no-current` leaves it
out). Each model gets its own llama-server on a spare port, started and stopped
by rmsend, and reads everything afresh. You get a table like this (made-up numbers):

```
model                 errors (CER)  words found    time
qwen3-vl-8b                  2.1%        97.0%     14s
gemma-4-12B-it-QAT-Q4_0      5.8%        91.5%     31s
```

The error rate counts characters to change (spacing and list marks aside),
so type the text in reading order: the title, then each section from the top.
"Words found" ignores order. Each model's text is saved in
`output_dir/ocr-compare/`; without `--truth` the texts are printed to compare
by eye. `DOCUMENT` is part of a document's path on the device, or an `.rmdoc`
file.
