"""Choosing a handwriting model: read one document's handwriting with several
local models and score each against what you meant to write. A development
tool, not an everyday command:

    python -m rmsend.ocrcompare 'OCR test' --truth wrote.txt \\
        --model qwen=~/models/qwen.gguf,~/models/mmproj-qwen.gguf

Each model gets its own llama-server on a spare port, started and stopped
here, so a server you already run is never used or touched. Nothing is cached:
every model reads every part afresh. Scores need only the text, never the page.
"""

from __future__ import annotations

import dataclasses
import re
import socket
import time
from dataclasses import dataclass
from pathlib import Path

from . import formnotes, model_server, rmdoc
from .ocr import NOTEBOOK_PROMPT, Ocr, OcrError


@dataclass
class Model:
    name: str
    gguf: str
    mmproj: str = ""


def parse_model(spec: str) -> Model:
    """NAME=MODEL.gguf[,MMPROJ.gguf]"""
    name, eq, files = spec.partition("=")
    if not eq or not name.strip() or not files.strip():
        raise ValueError(f"--model {spec!r}: use NAME=MODEL.gguf,MMPROJ.gguf")
    gguf, _, mmproj = files.partition(",")
    for f in filter(None, (gguf, mmproj)):
        if not Path(f).expanduser().is_file():
            raise ValueError(f"--model {name}: no file {f}")
    return Model(name.strip(), gguf.strip(), mmproj.strip())


# --------------------------------------------------------------------- scores


def _norm(text: str) -> str:
    text = re.sub(r"^\s*(?:[-*]|\d+[.)])\s+", "", text, flags=re.M)   # list marks aren't writing
    return " ".join(text.split())


def cer(truth: str, read: str) -> float:
    """Character error rate: edits needed to turn what was read into the
    truth, per character of the truth (spacing and list marks ignored)."""
    a, b = _norm(truth), _norm(read)
    if not a:
        return 0.0 if not b else 1.0
    prev = list(range(len(b) + 1))
    for i, ca in enumerate(a, 1):
        cur = [i]
        for j, cb in enumerate(b, 1):
            cur.append(min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + (ca != cb)))
        prev = cur
    return prev[-1] / len(a)


def _words(text: str) -> list[str]:
    return re.findall(r"[\w']+", text.lower())


def words_found(truth: str, read: str) -> float:
    """Share of the truth's words that were read, in any order."""
    want = _words(truth)
    if not want:
        return 1.0
    have: dict[str, int] = {}
    for w in _words(read):
        have[w] = have.get(w, 0) + 1
    found = 0
    for w in want:
        if have.get(w):
            have[w] -= 1
            found += 1
    return found / len(want)


# ---------------------------------------------------------------------- reading


def read_document(doc: rmdoc.RmDoc, ocr: Ocr, layout: dict | None) -> str:
    """All handwriting in the document, in reading order."""
    if layout is not None:
        kind = layout["type"]

        def read(lines, short, label):
            prompt = (formnotes.field_prompt(kind, label) if short
                      else formnotes.form_prompt(kind, label))
            return ocr.read(formnotes.ink_image(lines), prompt)
        return formnotes.plain_text(formnotes.read_values(layout, doc, read))
    if doc.file_type != "notebook":
        raise ValueError("ocr-compare reads forms and notebooks (this is an annotated PDF)")
    texts = []
    for page in doc.pages:
        if page.pen_lines:
            got = ocr.read(rmdoc.render_page(doc, page), NOTEBOOK_PROMPT).strip()
            texts.append("" if got.upper() == "NONE" else got)
    return "\n\n".join(t for t in texts if t)


def free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def run_model(cfg, model: Model, doc: rmdoc.RmDoc, layout: dict | None) -> tuple[str, float]:
    """(text, seconds spent reading) with this model on its own server."""
    port = free_port()
    mcfg = dataclasses.replace(cfg, ocr_url=f"http://127.0.0.1:{port}/v1", ocr_model="",
                               model_start="llama-server", llama_model=model.gguf,
                               llama_mmproj=model.mmproj)
    try:
        model_server._start_llama(mcfg, lambda m: print(f"  {m.strip()}"))
        ocr = Ocr(mcfg.ocr_url, "", "", timeout=600)
        began = time.monotonic()
        text = read_document(doc, ocr, layout)
        return text, time.monotonic() - began
    finally:
        model_server.stop_started()


def current_model(cfg) -> Model | None:
    if cfg.llama_model:
        return Model(Path(cfg.llama_model).stem, cfg.llama_model, cfg.llama_mmproj)
    return None


def compare(cfg, doc: rmdoc.RmDoc, models: list[Model], truth: str | None,
            out_dir: Path) -> int:
    from .pull import form_layout

    layout = form_layout(doc) if doc.file_type == "pdf" else None
    out_dir.mkdir(parents=True, exist_ok=True)
    rows = []
    for m in models:
        print(m.name)
        try:
            text, took = run_model(cfg, m, doc, layout)
        except (model_server.ModelStartError, OcrError, OSError) as exc:
            print(f"  error: {exc}")
            rows.append((m.name, None, None, None))
            continue
        path = out_dir / f"{m.name}.txt"
        path.write_text(text + "\n", encoding="utf-8")
        print(f"  read in {took:.0f}s: {path}")
        rows.append((m.name, cer(truth, text) if truth else None,
                     words_found(truth, text) if truth else None, took))
        if not truth:
            print("\n" + "\n".join(f"    {line}" for line in text.splitlines()) + "\n")
    width = max(len(r[0]) for r in rows)
    print()
    if truth:
        print(f"{'model':<{width}}  {'errors (CER)':>12}  {'words found':>11}  {'time':>6}")
        for name, c, w, t in sorted(rows, key=lambda r: (r[1] is None, r[1] or 0)):
            if c is None:
                print(f"{name:<{width}}  {'failed':>12}")
            else:
                print(f"{name:<{width}}  {c:>11.1%}  {w:>11.1%}  {t:>5.0f}s")
    else:
        print("No --truth given: compare the texts above (or type what you wrote into a file "
              "and pass --truth FILE for scores).")
    return 0 if all(r[3] is not None for r in rows) else 1


# ---------------------------------------------------------------- command line


def main(argv: list[str] | None = None, cfg=None) -> int:
    """python -m rmsend.ocrcompare DOC --model NAME=GGUF,MMPROJ ..."""
    import argparse
    import sys

    from . import config, upload

    cfg = cfg or config.load()

    p = argparse.ArgumentParser(
        prog="python -m rmsend.ocrcompare",
        description="Read one document's handwriting with several local models (each on its "
                    "own llama-server) and score them against what you wrote.",
        epilog="Example: python -m rmsend.ocrcompare 'OCR test' --truth wrote.txt "
               "--model qwen=~/models/qwen.gguf,~/models/mmproj-qwen.gguf")
    p.add_argument("document", help="a document on the device (part of its path), or an .rmdoc file")
    p.add_argument("--truth", type=Path,
                   help="a text file with what you wrote (title, then each section, top to bottom)")
    p.add_argument("--model", action="append", default=[], metavar="NAME=GGUF[,MMPROJ]",
                   help="a model to try; repeat for more (default: the config's llama_model)")
    p.add_argument("--no-current", action="store_true",
                   help="don't include the config's own model")
    args = p.parse_args(argv)
    try:
        models = [parse_model(m) for m in args.model]
    except ValueError as exc:
        print(f"ocrcompare: {exc}", file=sys.stderr)
        return 2
    current = current_model(cfg)
    if current and not args.no_current and all(
            Path(m.gguf).expanduser() != Path(current.gguf).expanduser() for m in models):
        models.insert(0, current)
    if not models:
        print("ocrcompare: no models: pass --model NAME=GGUF,MMPROJ", file=sys.stderr)
        return 2
    truth = args.truth.read_text(encoding="utf-8") if args.truth else None
    try:
        return _run(cfg, args, models, truth)
    except upload.UploadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _run(cfg, args, models, truth) -> int:
    import sys
    import tempfile

    from . import pull

    with tempfile.TemporaryDirectory(prefix="rmsend-ocr-") as t:
        if Path(args.document).suffix == ".rmdoc" and Path(args.document).is_file():
            path = Path(args.document)
        else:
            wanted = args.document.lower()
            found = [e for e in pull.list_documents() if wanted in e.path.lower()]
            if len(found) != 1:
                names = ", ".join(e.path for e in found[:8]) or "none"
                print(f"ocrcompare: {len(found)} documents match {args.document!r} "
                      f"({names}): be more specific", file=sys.stderr)
                return 2
            print(found[0].path)
            path = pull.download(found[0], Path(t))
        doc = rmdoc.load(path)
        return compare(cfg, doc, models, truth, cfg.output_path / "ocr-compare")


if __name__ == "__main__":
    raise SystemExit(main())
