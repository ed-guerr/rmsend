"""`rmsend edit`: sending a draft, and bringing its marks back.

The command line (cli.py) only reads the options; this does the work.
"""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

from .. import devices, sent, upload

PRACTICE_KEY = "(practice)"


def send_draft(args, cfg) -> int:
    from .. import redpen, redpen_docx

    records = sent.load()
    if args.calibrate:
        text, expected = redpen.practice()
        key, name, path = PRACTICE_KEY, "Red pen practice", None
    else:
        path = args.file.expanduser().resolve()
        if redpen_docx.is_docx(path):
            word = redpen_docx.load(path)
            text, expected = word.md, None
            if word.tables:
                print(f"  {word.tables} table{'s' if word.tables > 1 else ''} won't be shown "
                      "and stay as they are")
        else:
            text, expected = path.read_text(encoding="utf-8"), None
        key, name = str(path), path.stem
    found = records.find(redpen.KIND, key)
    rec = found[1] if found else {}
    round_ = rec.get("round", 0) + 1
    doc_id = sent.new_id()
    changed = None
    if path is not None and not redpen_docx.is_docx(path) and rec.get("applied_sha") == redpen.sha(text):
        changed = redpen.changed_tokens(text, rec.get("changed", []))
    device = devices.get(args.device or cfg.device)
    built = redpen.build(text, name, cfg.output_path / "edits", device=device,
                         ink_mode=args.ink or cfg.ink, round_=round_, changed=changed,
                         practice=expected, doc_id=doc_id)
    print(name if path is None else str(path))
    print(f"  file: {built.path}")
    if built.meta.get("missing"):
        print(f"  ! {built.meta['missing']} words couldn't be placed on the page; marks on "
              "them won't be read", file=sys.stderr)
    how = args.upload or cfg.upload
    folder = args.folder or redpen.FOLDER
    if how == "cloud":
        doc_name = upload.cloud_upload(built.path, folder)
        print(f"  uploaded to {folder}/{doc_name} (cloud), {built.meta['pages']} pages, "
              "read it with the device turned sideways")
    else:
        print(f"  {upload.send(built.path, how, folder)}")
        doc_name = built.path.stem
    if how != "none":
        records.put(doc_id, redpen.KIND, key, name=doc_name, folder=folder, round=round_,
                    sha=redpen.sha(text))
        sent.save(records)
        print("  when you've marked it up: rmsend edit --apply "
              + ("--calibrate" if path is None else f"\"{args.file}\""))
    return 0


def apply_marks(args, cfg) -> int:
    import difflib

    from .. import model_server, redpen, rmdoc
    from ..pull import Puller

    records = sent.load()
    key = PRACTICE_KEY if args.calibrate else str(args.file.expanduser().resolve())
    found = records.find(redpen.KIND, key)
    doc_id, rec = found if found else (None, None)
    with tempfile.TemporaryDirectory(prefix="rmsend-edit-") as t:
        if args.rmdoc:
            doc_path = args.rmdoc
        elif rec:
            print(f"fetching {rec['folder']}/{rec['name']}")
            doc_path = sent.fetch(rec, Path(t))
        else:
            print("error: this file hasn't been sent for editing (rmsend edit FILE), "
                  "or use --rmdoc", file=sys.stderr)
            return 1
        doc = rmdoc.load(doc_path)
    pdf = doc.pdf_document()
    meta = redpen.read_layout(pdf) if pdf is not None else None
    if meta is None:
        print("error: that document isn't a red-pen edit", file=sys.stderr)
        return 1
    if doc_id and meta.get("id") and meta["id"] != doc_id:
        print("  ! the document there isn't the one sent last (an earlier round?): reading "
              "its marks against the text it carries", file=sys.stderr)
    lay = redpen.Layout(meta)
    marks, notes, warnings = redpen.find_marks(lay, doc)
    strokes = sum(len(p.pen_lines) for p in doc.pages)
    print(f"{doc.name}: {strokes} strokes, {len(marks)} marks, "
          f"{sum(1 for n in notes)} bits of handwriting")
    puller = Puller(cfg, use_ocr=not args.no_ocr)
    if puller.ocr is not None:
        model_server.ensure(cfg)
        if not puller.ocr.available():
            print(f"  ! no model at {cfg.ocr_url}: handwriting won't be read", file=sys.stderr)
            puller.ocr = None
    changes = redpen.changes_from(lay, marks, notes, puller.read, warnings)
    puller.save_state()
    for w in warnings:
        print(f"  ! {w}")
    if args.calibrate:
        results = redpen.score(meta.get("practice") or [], changes)
        ok = sum(1 for _, _, v in results if v == "ok")
        for want, got, verdict in results:
            print(f"  {'✓' if verdict == 'ok' else '✗'} {want['kind']:8} {want['target']!r}: {verdict}")
        kinds = {}
        for m in marks:
            kinds[m.kind] = kinds.get(m.kind, 0) + 1
        print(f"  {ok}/{len(results)} right · marks seen: "
              + ", ".join(f"{k} {n}" for k, n in sorted(kinds.items())))
        return 0 if ok == len(results) else 1
    if not changes:
        print("  no changes found")
        return 0
    path = args.file.expanduser().resolve()
    from .. import redpen_docx
    if redpen_docx.is_docx(path):
        return _apply_docx(args, path, changes, meta, puller, records, doc_id)
    current = path.read_text(encoding="utf-8")
    original = meta["source"]
    remap = redpen.Remap(original, current)
    if not remap.same:
        print("  the file has changed since it was sent: changes are fitted to the new text "
              "where its lines are unchanged")

    def rewrite(c):
        if puller.ocr is None:
            return []
        try:
            reply = puller.ocr.complete(redpen.rewrite_prompt(current, c.target, c.instruction))
        except Exception as exc:  # the model's errors are many; a suggestion is optional
            print(f"  ! no suggestions: {exc}", file=sys.stderr)
            return []
        return redpen.parse_options(reply)

    if args.list:
        for c in changes:
            print(f"  line {c.line:>3}  {c.describe():10} \"{redpen._short(c.target)}\""
                  + (f" → \"{c.text}\"" if c.text else ""))
        return 0
    if args.critic or args.patch:
        edits = []
        style = "critic" if args.critic else "plain"
        for c in changes:
            choice = None
            if c.kind == "rewrite":
                opts = rewrite(c)
                if opts and args.critic:
                    choice = opts[0]
                else:
                    c = redpen.Change("comment", c.start, c.end,
                                      f"{c.instruction}" + (": " + " | ".join(opts) if opts else ""),
                                      block_end=c.block_end, line=c.line)
            if c.kind == "unclear":
                c = redpen.Change("comment", c.start, c.end,
                                  f"unclear mark at line {c.line}" + (f": {c.text}" if c.text else ""),
                                  block_end=c.block_end, line=c.line)
            these = redpen.primitives(c, original, choice, style)
            moved = remap.edits(these)
            if moved is None or redpen.overlaps(edits, moved):
                print(f"  ! line {c.line}: {c.describe()} left out (the text there changed, "
                      "or another change covers it)")
                continue
            edits += moved
        new = redpen.apply(current, edits)
        if args.patch:
            sys.stdout.writelines(difflib.unified_diff(
                current.splitlines(keepends=True), new.splitlines(keepends=True),
                f"a/{path.name}", f"b/{path.name}"))
            return 0
        return _write(path, current, new, records, doc_id)
    if not sys.stdin.isatty():
        print("error: reviewing needs a terminal; use --critic, --patch or --list",
              file=sys.stderr)
        return 2

    def show(c):
        import subprocess

        from ..formnotes import ink_image
        img = ink_image([s.line for s in c.note.strokes])
        out = Path(tempfile.mkdtemp(prefix="rmsend-redpen-")) / "handwriting.png"
        img.save(out)
        subprocess.run(["open" if sys.platform == "darwin" else "xdg-open", str(out)])

    accepted = redpen.review(changes, original, rewrite=rewrite, show=show)
    edits, lost = [], 0
    for these in accepted:
        moved = remap.edits(these)
        if moved is None:
            lost += 1
            continue
        edits += moved
    if lost:
        print(f"  ! {lost} accepted change(s) fell on lines you've changed since: not applied")
    if not edits:
        print("no changes accepted; the file is unchanged")
        return 0
    return _write(path, current, redpen.apply(current, edits), records, doc_id)


def _apply_docx(args, path: Path, changes, meta: dict, puller, records, doc_id) -> int:
    """A Word file's marks: tracked changes and comments in a copy of it."""
    import datetime as dt

    from .. import redpen, redpen_docx

    if args.critic or args.patch:
        print("error: a Word file's changes come back as tracked changes in a copy; "
              "use --list to only see them", file=sys.stderr)
        return 2
    if args.list:
        for c in changes:
            print(f"  line {c.line:>3}  {c.describe():10} \"{redpen._short(c.target)}\""
                  + (f" → \"{c.text}\"" if c.text else ""))
        return 0
    current = redpen_docx.load(path)
    if current.md != meta["source"]:
        print("  the file has changed since it was sent: changes are fitted to the new text "
              "where its paragraphs are unchanged")

    def rewrite(c):
        if puller.ocr is None:
            return []
        try:
            reply = puller.ocr.complete(redpen.rewrite_prompt(current.md, c.target, c.instruction))
        except Exception as exc:  # the model's errors are many; a suggestion is optional
            print(f"  ! no suggestions: {exc}", file=sys.stderr)
            return []
        return redpen.parse_options(reply)

    plan = redpen_docx.plan(changes, meta["source"], current, rewrite)
    for label in plan.left_out:
        print(f"  ! {label} left out (the text there changed, or another change covers it)")
    if not plan.ops and not plan.notes:
        print("no changes to write; nothing was made")
        return 0
    out = redpen_docx.output_path(path)
    w = redpen_docx.write(current, plan, out)
    if doc_id:
        records.update(doc_id, applied=dt.date.today().isoformat(), output=str(out))
        sent.save(records)
    print(f"wrote {out}\n  {w.changes} tracked change{'s' if w.changes != 1 else ''}, "
          f"{w.comments} comment{'s' if w.comments != 1 else ''}: open it in Word and use "
          f"Review → Accept or Reject. {path.name} is unchanged.")
    return 0


def _write(path: Path, current: str, new: str, records, doc_id) -> int:
    from .. import redpen

    if new == current:
        print("no changes; the file is unchanged")
        return 0
    saved = redpen.backup(path, current)
    path.write_text(new, encoding="utf-8")
    if doc_id:
        records.update(doc_id, applied_sha=redpen.sha(new),
                       changed=redpen.changed_ranges(current, new))
        sent.save(records)
    print(f"wrote {path}\n  backup: {saved}")
    return 0
