"""rmsend: send articles, notes and PDFs to a reMarkable Paper Pro Move."""

from __future__ import annotations

import argparse
import json
import shutil
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlparse

import requests

from . import config as config_mod
from . import devices, ink, pdftools, render, upload, webclip
from .notes import load_note

USAGE = """\
rmsend URL|FILE [URL|FILE ...] [options]
rmsend setup      pair with the reMarkable cloud (once)
rmsend doctor     check that everything rmsend needs is installed
rmsend pull       bring highlights and handwriting back into the vault
rmsend paper [EDITION]   today's bundle of news articles (see rmsend paper -h)
rmsend journal [MONTH]   a month of planner pages to write on (see rmsend journal -h)
rmsend forms [FORM]      note templates as forms to duplicate and write on (see rmsend forms -h)
rmsend edit FILE        send a Markdown or Word draft to mark up with a red pen; --apply brings the marks back
rmsend queue URL  save an article for the next paper
rmsend ocr-compare DOC   score local models on your handwriting (see rmsend ocr-compare -h)
rmsend schedule install|status|remove   make papers on time (launchd on macOS, systemd on Linux)
"""


def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(
        prog="rmsend", usage=USAGE,
        description="Send web articles, Markdown notes and PDFs to a reMarkable Paper Pro Move.",
        epilog=f"Defaults come from {config_mod.CONFIG_PATH}.")
    p.add_argument("inputs", nargs="+", metavar="URL|FILE")
    fmt = p.add_mutually_exclusive_group()
    fmt.add_argument("--pdf", dest="format", action="store_const", const="pdf",
                     help="make a PDF sized for the Move (default)")
    fmt.add_argument("--epub", dest="format", action="store_const", const="epub",
                     help="make a reflowable EPUB")
    dest = p.add_mutually_exclusive_group()
    dest.add_argument("--cloud", dest="upload", action="store_const", const="cloud",
                      help="upload through the reMarkable cloud (default)")
    dest.add_argument("--usb", dest="upload", action="store_const", const="usb",
                      help="upload over USB (USB web interface must be on)")
    dest.add_argument("--no-upload", dest="upload", action="store_const", const="none",
                      help="only make the file")
    p.add_argument("-d", "--device", choices=sorted(devices.DEVICES),
                   help="screen to size PDFs for: move (7.3\", default) or pro (11.8\")")
    p.add_argument("--ink", choices=ink.MODES,
                   help="contrast: normal, dark (grey/coloured text darker), bold (dark + "
                        "thicker letters) or vivid (default: bold + stronger colours, "
                        "bolder figures)")
    p.add_argument("-f", "--folder", help="device folder for cloud uploads (default: /Inbox)")
    p.add_argument("--notes-margin", action=argparse.BooleanOptionalAction, default=None,
                   help="wide right margin for handwritten notes")
    layout = p.add_mutually_exclusive_group()
    layout.add_argument("--reflow", action="store_true",
                        help="PDFs: turn two-column papers into one column")
    layout.add_argument("--sideways", action="store_true",
                        help="PDFs: wide strips for reading with the device turned sideways")
    p.add_argument("--turned", action="store_true",
                   help="with --sideways: store strips as upright pages turned a quarter "
                        "(for readers that don't rotate wide pages)")
    p.add_argument("--no-check", action="store_true",
                   help="PDFs: skip comparing --reflow/--sideways output with the original")
    p.add_argument("--no-crop", action="store_true", help="PDFs: send as they are")
    p.add_argument("--no-save-md", action="store_true",
                   help="articles: don't save the Markdown note")
    p.add_argument("-t", "--tag", action="append", default=[],
                   help="articles: extra tag for the saved note; repeatable")
    p.add_argument("--full-page", action="store_true",
                   help="articles: convert the whole page, not just the detected article")
    return p


# ------------------------------------------------------------------------ inputs


FILE_EXTS = (".pdf", ".epub", ".md", ".markdown")


def _is_url(value: str) -> bool:
    if Path(value).expanduser().exists():
        return False
    if "://" not in value and value.lower().endswith(FILE_EXTS) and "/" not in value:
        return False  # a file name (maybe mistyped), not a site
    parsed = urlparse(value if "://" in value else "https://" + value)
    return parsed.scheme in ("http", "https") and "." in parsed.netloc


def _output_for(cfg: config_mod.Config, title: str, fallback: str, ext: str) -> Path:
    cfg.output_path.mkdir(parents=True, exist_ok=True)
    # Generated copies: a re-send replaces the old file (the device keeps its own).
    name = webclip.note_filename(title, fallback)[: -len(".md")] + ext
    return cfg.output_path / name


def _note_path(md_dir: Path, name: str, url: str) -> Path:
    """Re-sending an article updates its note; a different article with the
    same title gets 'Title (2).md'."""
    candidate = md_dir / name
    source_line = f"source: {webclip._yaml_str(url)}\n"
    n = 2
    while candidate.exists():
        try:
            if source_line in candidate.read_text(encoding="utf-8"):
                return candidate
        except (OSError, UnicodeDecodeError):
            pass
        candidate = md_dir / f"{Path(name).stem} ({n}).md"
        n += 1
    return candidate


def article(url: str, args, cfg, session, tmp: Path) -> Path:
    if "://" not in url:
        url = "https://" + url
    html, final_url = webclip.fetch(url, session)
    page = webclip.parse_page(html, final_url, full_page=args.full_page,
                              tags=tuple(args.tag), keep_data_images=True)
    fallback = urlparse(final_url).netloc

    md_dir = None if args.no_save_md else cfg.markdown_path
    if md_dir:
        md_dir.mkdir(parents=True, exist_ok=True)
        note = _note_path(md_dir, webclip.note_filename(page.clip.title, fallback), final_url)
        attach = md_dir / "attachments"
    else:
        note = tmp / "article.md"
        attach = tmp / "attachments"
    count = webclip.download_images(page.article, final_url, attach, note.parent, session,
                                    30, page.svgs)
    clip = page.finish()
    if md_dir:
        note.write_text(webclip.render(clip), encoding="utf-8")
        print(f"  note: {note}" + (f" (+{count} image(s))" if count else ""))

    doc = render.Doc(title=clip.title or fallback, body=clip.body, resource_dir=note.parent,
                     authors=clip.authors, source=clip.url, published=clip.published)
    return _render_doc(doc, args, cfg, fallback)


def _render_doc(doc: render.Doc, args, cfg, fallback: str) -> Path:
    fmt = args.format or cfg.format
    out = _output_for(cfg, doc.title, fallback, "." + fmt)
    if fmt == "epub":
        return render.to_epub(doc, out)
    margin = cfg.notes_margin if args.notes_margin is None else args.notes_margin
    pdf = render.to_pdf(doc, out, notes_margin=margin, device=_device(args, cfg))
    mode = _ink(args, cfg)
    if mode in ("bold", "vivid"):  # the template is already dark; this thickens letters
        tmp = pdf.with_suffix(".ink.pdf")
        ink.enhance(pdf, tmp, mode)
        tmp.replace(pdf)
    return pdf


def _ink(args, cfg) -> str:
    return args.ink or cfg.ink


def _device(args, cfg) -> devices.Device:
    return devices.get(args.device or cfg.device)


def markdown_file(path: Path, args, cfg) -> Path:
    return _render_doc(load_note(path), args, cfg, path.stem)


def pdf_file(path: Path, args, cfg, tmp: Path) -> Path:
    mode = _ink(args, cfg)
    if args.no_crop and not (args.reflow or args.sideways) and mode == "normal":
        return path
    out = _output_for(cfg, path.stem, "document", ".pdf")
    if mode != "normal":
        # Darken first, so the layout and its checks see the final colours.
        # Thicker letters ("bold") are added to the finished file: they're
        # slow to draw, and the checks draw every page several times.
        darker = tmp / f"ink-{path.name}"
        ink.rewrite_pdf(path, darker, darken=True, outline=False,
                        colours=mode == "vivid")
        path = darker
    result = _lay_out(path, out, args, cfg)
    if mode in ("bold", "vivid"):
        bold = tmp / f"bold-{out.name}"
        ink.rewrite_pdf(result, bold, darken=False, outline=True)
        shutil.copyfile(bold, out)
        return out
    return result


def _lay_out(path: Path, out: Path, args, cfg) -> Path:
    if args.no_crop and not (args.reflow or args.sideways):
        shutil.copyfile(path, out)
        return out
    report = lambda msg: print(f"  {msg}")  # noqa: E731
    if args.sideways:
        return pdftools.sideways(path, out, device=_device(args, cfg),
                                 rotate=90 if args.turned else 0,
                                 verify=not args.no_check, report=report)
    if args.reflow:
        device = _device(args, cfg)
        if device.name == "Paper Pro":
            print("  note: on the 11.8\" Paper Pro, reflowed columns show text about twice its "
                  "printed size; plain cropping is often easier to read")
        try:
            return pdftools.reflow(path, out, device=device, verify=not args.no_check,
                                   report=report)
        except pdftools.NotTwoColumn as exc:
            print(f"  doesn't look like a two-column paper ({exc}); cropping margins instead")
    return pdftools.crop(path, out)


def make(item: str, args, cfg, session, tmp: Path) -> Path:
    if _is_url(item):
        return article(item, args, cfg, session, tmp)
    path = Path(item).expanduser()
    if not path.is_file():
        raise ValueError(f"no such file: {item}")
    ext = path.suffix.lower()
    if ext == ".pdf":
        return pdf_file(path, args, cfg, tmp)
    if ext in (".md", ".markdown"):
        return markdown_file(path, args, cfg)
    if ext == ".epub":
        return path
    raise ValueError(f"don't know how to send {ext or 'this'} files (PDF, EPUB, Markdown or a URL)")


def send(file: Path, how: str, folder: str, first_page_cover: bool = False) -> str:
    if how == "cloud":
        name = upload.cloud_upload(file, folder, first_page_cover)
        return f"uploaded to {folder.rstrip('/') or ''}/{name} (cloud)"
    if how == "usb":
        return f"uploaded {upload.usb_upload(file)} over USB"
    return "not uploaded"


# ---------------------------------------------------------------------- commands


def doctor() -> int:
    ok = True
    from .system import install_hint
    for tool, hint in ((t, install_hint(t)) for t in ("pandoc", "typst", "rmapi")):
        path = shutil.which(tool)
        print(f"{'ok ' if path else 'MISSING'}  {tool:7} {path or hint}")
        ok &= bool(path)
    from .ocr import Ocr
    cfg = config_mod.load()
    vision = Ocr(cfg.ocr_url, cfg.ocr_model, cfg.ocr_api_key_env).available()
    from . import model_server
    print(f"{'ok ' if vision else 'no '}  model   {cfg.ocr_url}"
          f"{' answering' if vision else ' not answering'}; {model_server.describe(cfg)}")
    paired = upload.is_paired()
    print(f"{'ok ' if paired else 'no '}  cloud   {'paired' if paired else 'not paired: run rmsend setup'}"
          f" ({upload.token_path()})")
    usb = upload.usb_available(timeout=1)
    print(f"{'ok ' if usb else 'no '}  usb     {'device reachable' if usb else 'device not connected'}")
    print(f"     config  {config_mod.CONFIG_PATH}")
    return 0 if ok else 1


def pull_command(argv: list[str], cfg) -> int:
    from .pull import Puller

    p = argparse.ArgumentParser(
        prog="rmsend pull",
        description="Bring highlights, margin notes and handwritten notebooks back into the vault.")
    p.add_argument("names", nargs="*", metavar="NAME",
                   help="only documents whose path contains this (re-pulls them)")
    p.add_argument("--all", action="store_true", help="re-pull everything, not just changes")
    p.add_argument("--no-ocr", action="store_true", help="don't read handwriting")
    p.add_argument("--dry-run", action="store_true", help="list what would be pulled")
    args = p.parse_args(argv)
    try:
        return Puller(cfg, use_ocr=not args.no_ocr).run(
            everything=args.all, only=args.names, dry_run=args.dry_run)
    except upload.UploadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _destination(p: argparse.ArgumentParser) -> None:
    dest = p.add_mutually_exclusive_group()
    dest.add_argument("--cloud", dest="upload", action="store_const", const="cloud",
                      help="upload through the reMarkable cloud (default)")
    dest.add_argument("--usb", dest="upload", action="store_const", const="usb",
                      help="upload over USB")
    dest.add_argument("--no-upload", dest="upload", action="store_const", const="none",
                      help="only make the file (articles are not marked as sent)")
    p.add_argument("-f", "--folder", help="device folder for cloud uploads")


def paper_command(argv: list[str], cfg) -> int:
    import datetime as dt

    from . import paper

    p = argparse.ArgumentParser(
        prog="rmsend paper",
        description="Make a bundle of today's articles from news feeds and send it.",
        epilog="Editions and sources: rmsend paper --list. Configure them under [paper] "
               f"in {config_mod.CONFIG_PATH}.")
    p.add_argument("editions", nargs="*", metavar="EDITION",
                   help="tech, world, india, mexico, monthly, headlines or your own; join with + (tech+mexico)")
    p.add_argument("--minutes", type=int, help="reading time to fill (default: the edition's)")
    p.add_argument("--translate", choices=("off", "en", "bilingual"),
                   help="non-English articles: keep (off), English, or both, paragraph by "
                        "paragraph (uses the local model)")
    p.add_argument("--summaries", action=argparse.BooleanOptionalAction, default=None,
                   help="a briefing up front: a short summary of each article, linking to it "
                        "(uses the local model; default: the edition's and [paper] summaries)")
    p.add_argument("--list", action="store_true", help="show editions and sources")
    p.add_argument("--due", action="store_true",
                   help="make the scheduled editions that are due (what `rmsend schedule` runs)")
    _destination(p)
    args = p.parse_args(argv)
    cat = paper.load_catalog(cfg.paper)
    if args.list:
        paper.describe(cat)
        return 0
    how = args.upload or cfg.upload

    def run(edition) -> tuple[bool, str]:
        print(f"{edition.title} paper")
        folder = args.folder or paper.folder_for(edition, cat.settings, dt.date.today())
        with tempfile.TemporaryDirectory(prefix="rmsend-paper-") as t:
            try:
                made = paper.make(edition, cat, cfg, Path(t), translate=args.translate,
                                  minutes=args.minutes, summaries=args.summaries,
                                  report=lambda m: print(f"  {m}"))
                if made is None:
                    print("  nothing new to read")
                    return True, "nothing new"
                print(f"  file: {made.pdf}")
                print(f"  {send(made.pdf, how, folder, first_page_cover=edition.cover != 'off')}")
            except (requests.RequestException, ValueError, render.RenderError,
                    upload.UploadError, RuntimeError, OSError) as exc:
                print(f"  error: {exc}", file=sys.stderr)
                return False, str(exc)
        if how != "none":
            paper.mark_sent(made.articles, edition, made.passed)
        note = f", {len(made.passed)} saved for a long-read paper" if made.passed else ""
        return True, f"{len(made.articles)} articles{note}"

    if not args.due:
        ok, _ = run(paper.combine(cat, args.editions))
        return 0 if ok else 1

    now = dt.datetime.now().astimezone()
    state = paper.load_state()
    due = [e for e in cat.editions.values() if paper.is_due(e, state, now)]
    failed = 0
    for edition in due:
        print(f"--- {now:%Y-%m-%d %H:%M} scheduled: {edition.id}")
        ok, message = run(edition)
        state = paper.load_state()  # run() saved what was sent
        state["results"][edition.id] = {"when": now.isoformat(), "ok": ok, "message": message}
        if ok:  # a failure (offline, say) is tried again at the next check
            state["scheduled"][edition.id] = now.isoformat()
        paper.save_state(state)
        failed += not ok
    state = paper.load_state()
    journal_ok = due_journal(cfg, state, now)
    paper.save_state(state)
    failed += journal_ok is False
    return 1 if failed else 0


def journal_command(argv: list[str], cfg) -> int:
    from . import journal

    p = argparse.ArgumentParser(
        prog="rmsend journal",
        description="Make a month of journal pages (calendar and goals, habits, sleep, "
                    "expenses, weeks, books) and send it.",
        epilog=f"Habits, categories and more: [journal] in {config_mod.CONFIG_PATH}.")
    p.add_argument("month", nargs="?", default="this",
                   help="2026-12, 12 (this year), this (default) or next")
    p.add_argument("-d", "--device", choices=sorted(devices.DEVICES),
                   help="screen to size the pages for (default: the config's)")
    p.add_argument("--ink", choices=ink.MODES,
                   help="contrast (default: the config's ink, normally vivid)")
    _destination(p)
    args = p.parse_args(argv)
    year, month = journal.parse_month(args.month)
    ok, _ = make_journal(cfg, year, month, how=args.upload, folder=args.folder,
                         device=args.device, ink_mode=args.ink)
    return 0 if ok else 1


def make_journal(cfg, year: int, month: int, how: str | None = None, folder: str | None = None,
                 device: str | None = None, ink_mode: str | None = None) -> tuple[bool, str]:
    from . import journal

    settings = journal.load_settings(cfg.journal)
    title = journal.title_for(settings, year, month)
    print(title)
    try:
        out = journal.build(settings, year, month, cfg.output_path / "journal",
                            devices.get(device or cfg.device), ink_mode or cfg.ink)
        print(f"  file: {out}")
        print(f"  {send(out, how or cfg.upload, folder or settings.folder)}")
    except (render.RenderError, upload.UploadError, OSError) as exc:
        print(f"  error: {exc}", file=sys.stderr)
        return False, str(exc)
    return True, title


def forms_command(argv: list[str], cfg) -> int:
    from . import forms, paper

    p = argparse.ArgumentParser(
        prog="rmsend forms",
        description="Make your note templates into forms and send each to its folder under "
                    "/Forms. On the device, duplicate a form, rename the copy and write on it.",
        epilog=f"Templates and folders: [forms] in {config_mod.CONFIG_PATH}.")
    p.add_argument("names", nargs="*", metavar="FORM", help="only these forms (default: all)")
    p.add_argument("--list", action="store_true", help="list the forms and their sections")
    p.add_argument("--again", action="store_true",
                   help="send forms even if they haven't changed since they were last sent")
    p.add_argument("-d", "--device", choices=sorted(devices.DEVICES),
                   help="screen to size the pages for (default: the config's)")
    p.add_argument("--ink", choices=ink.MODES,
                   help="contrast (default: the config's ink, normally vivid)")
    _destination(p)
    args = p.parse_args(argv)
    settings = forms.load_settings(cfg.forms)
    try:
        chosen = [forms.find_type(settings, n) for n in args.names] or settings.types
    except ValueError as exc:
        print(f"rmsend forms: {exc}", file=sys.stderr)
        return 2
    if args.list:
        for t in chosen:
            try:
                tpl = forms.parse(forms.template_text(settings, t))
            except ValueError as exc:
                print(f"{t.name}: {exc}")
                continue
            print(f"{t.name}  ({t.template} -> {forms.device_folder(settings, t)})")
            for f in tpl.fields:
                print(f"    field   {f.label}" + (f" ({' / '.join(f.options)})" if f.options else ""))
            for sec in tpl.sections:
                print(f"    {'page   ' if not sec.lead and sec.kind != 'checks' else 'page 1 '} "
                      f"{sec.name}" + (f"  [{', '.join(sec.items)}]" if sec.items else ""))
        return 0
    how = args.upload or cfg.upload
    device = devices.get(args.device or cfg.device)
    ink_mode = args.ink or cfg.ink
    state_path = paper.state_dir() / "forms.json"
    try:
        state = json.loads(state_path.read_text())
    except (OSError, ValueError):
        state = {}
    sent = state.setdefault("sent", {})
    failed = 0
    for t in chosen:
        print(t.name)
        try:
            text = forms.template_text(settings, t)
            mark = forms.fingerprint(text, device, ink_mode, t)
            where = forms.device_folder(settings, t)
            out = forms.build(settings, t, cfg.output_path / "forms", device, ink_mode)
            print(f"  file: {out}")
            if how != "none" and sent.get(f"{where}/{t.name}") == mark and not args.again:
                print(f"  unchanged since it was sent to {where} (--again to send it anyway)")
                continue
            print(f"  {send(out, how, where)}")
            if how != "none":
                sent[f"{where}/{t.name}"] = mark
                state_path.parent.mkdir(parents=True, exist_ok=True)
                state_path.write_text(json.dumps(state, indent=1))
        except (render.RenderError, upload.UploadError, OSError, ValueError) as exc:
            print(f"  error: {exc}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


def edit_command(argv: list[str], cfg) -> int:
    from . import redpen

    p = argparse.ArgumentParser(
        prog="rmsend edit",
        description="Red-pen editing. Send a Markdown or Word file to mark up with proofreading "
                    "marks on the device, then bring the marks back as changes you accept or "
                    "skip. A Word file's marks come back as tracked changes and comments in a "
                    "copy, \"NAME (red pen).docx\", to accept or reject in Word.",
        epilog="Marks: strike through words (delete), strike and write above or in the margin "
               "(replace), a caret with words above (insert), circle/underline/brackets/a line "
               "down the side plus a margin note (comment, or rephrase, tighten, simpler, "
               "expand, awk, example?, tone: formal, cut, stet, move after ¶3), a wavy underline "
               "(rephrase), and paragraph numbers in the New ¶ order box.")
    p.add_argument("file", nargs="?", type=Path, help="the Markdown (.md) or Word (.docx) file")
    p.add_argument("--apply", action="store_true",
                   help="bring the marks back from the device and review them")
    how = p.add_mutually_exclusive_group()
    how.add_argument("--critic", action="store_true",
                     help="with --apply: write every change into the file as CriticMarkup "
                          "suggestions, to accept or reject in Obsidian")
    how.add_argument("--patch", action="store_true",
                     help="with --apply: print the changes as a diff and change nothing")
    how.add_argument("--list", action="store_true", help="with --apply: only list the changes")
    p.add_argument("--rmdoc", type=Path, help="with --apply: read this downloaded .rmdoc "
                                               "instead of fetching from the device")
    p.add_argument("--calibrate", action="store_true",
                   help="send a practice page; with --apply, score how well your marks were read")
    p.add_argument("--no-ocr", action="store_true", help="don't read handwriting")
    p.add_argument("-d", "--device", choices=sorted(devices.DEVICES),
                   help="screen to size the pages for (default: the config's)")
    p.add_argument("--ink", choices=ink.MODES, help="contrast (default: the config's ink)")
    _destination(p)
    args = p.parse_args(argv)
    if args.file is None and not args.calibrate:
        p.error("name a Markdown or Word file (or use --calibrate)")
    try:
        if args.apply:
            return _edit_apply(args, cfg)
        return _edit_send(args, cfg)
    except (render.RenderError, upload.UploadError, OSError, ValueError, redpen.Conflict) as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


PRACTICE_KEY = "(practice)"


def _edit_send(args, cfg) -> int:
    import datetime as dt

    from . import redpen, redpen_docx

    state = redpen.load_state()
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
    rec = state["files"].get(key, {})
    round_ = rec.get("round", 0) + 1
    changed = None
    if path is not None and not redpen_docx.is_docx(path) and rec.get("applied_sha") == redpen.sha(text):
        changed = redpen.changed_tokens(text, rec.get("changed", []))
    device = devices.get(args.device or cfg.device)
    built = redpen.build(text, name, cfg.output_path / "edits", device=device,
                         ink_mode=args.ink or cfg.ink, round_=round_, changed=changed,
                         practice=expected)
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
        print(f"  {send(built.path, how, folder)}")
        doc_name = built.path.stem
    if how != "none":
        state["files"][key] = {**rec, "name": doc_name, "folder": folder, "round": round_,
                               "sha": redpen.sha(text), "sent": dt.date.today().isoformat()}
        redpen.save_state(state)
        print("  when you've marked it up: rmsend edit --apply "
              + ("--calibrate" if path is None else f"\"{args.file}\""))
    return 0


def _edit_fetch(rec: dict, tmp: Path) -> Path:
    from . import pull

    folder, name = rec["folder"], rec["name"]
    entry = pull.Entry("", name, f"{folder.rstrip('/')}/{name}", "", [])
    return pull.download(entry, tmp)


def _edit_apply(args, cfg) -> int:
    import difflib

    from . import model_server, redpen, rmdoc
    from .pull import Puller

    state = redpen.load_state()
    key = PRACTICE_KEY if args.calibrate else str(args.file.expanduser().resolve())
    rec = state["files"].get(key)
    with tempfile.TemporaryDirectory(prefix="rmsend-edit-") as t:
        if args.rmdoc:
            doc_path = args.rmdoc
        elif rec:
            print(f"fetching {rec['folder']}/{rec['name']}")
            doc_path = _edit_fetch(rec, Path(t))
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
    from . import redpen_docx
    if redpen_docx.is_docx(path):
        return _edit_apply_docx(args, path, changes, meta, puller, state, key)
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
        return _edit_write(path, current, new, state, key)
    if not sys.stdin.isatty():
        print("error: reviewing needs a terminal; use --critic, --patch or --list",
              file=sys.stderr)
        return 2

    def show(c):
        from .formnotes import ink_image
        import subprocess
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
    return _edit_write(path, current, redpen.apply(current, edits), state, key)


def _edit_apply_docx(args, path: Path, changes, meta: dict, puller, state: dict, key: str) -> int:
    """A Word file's marks: tracked changes and comments in a copy of it."""
    import datetime as dt

    from . import redpen, redpen_docx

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
    rec = state["files"].setdefault(key, {})
    rec["applied"] = dt.date.today().isoformat()
    rec["output"] = str(out)
    redpen.save_state(state)
    print(f"wrote {out}\n  {w.changes} tracked change{'s' if w.changes != 1 else ''}, "
          f"{w.comments} comment{'s' if w.comments != 1 else ''}: open it in Word and use "
          f"Review → Accept or Reject. {path.name} is unchanged.")
    return 0


def _edit_write(path: Path, current: str, new: str, state: dict, key: str) -> int:
    from . import redpen

    if new == current:
        print("no changes; the file is unchanged")
        return 0
    saved = redpen.backup(path, current)
    path.write_text(new, encoding="utf-8")
    rec = state["files"].setdefault(key, {})
    rec["applied_sha"] = redpen.sha(new)
    rec["changed"] = redpen.changed_ranges(current, new)
    redpen.save_state(state)
    print(f"wrote {path}\n  backup: {saved}")
    return 0


def ocr_compare_command(argv: list[str], cfg) -> int:
    from . import ocrcompare

    p = argparse.ArgumentParser(
        prog="rmsend ocr-compare",
        description="Read one document's handwriting with several local models (each on its "
                    "own llama-server) and score them against what you wrote.",
        epilog="Example: rmsend ocr-compare 'OCR test' --truth wrote.txt "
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
        models = [ocrcompare.parse_model(m) for m in args.model]
    except ValueError as exc:
        print(f"rmsend ocr-compare: {exc}", file=sys.stderr)
        return 2
    current = ocrcompare.current_model(cfg)
    if current and not args.no_current and all(
            Path(m.gguf).expanduser() != Path(current.gguf).expanduser() for m in models):
        models.insert(0, current)
    if not models:
        print("rmsend ocr-compare: no models: pass --model NAME=GGUF,MMPROJ", file=sys.stderr)
        return 2
    truth = args.truth.read_text(encoding="utf-8") if args.truth else None
    try:
        return _ocr_compare(cfg, args, models, truth)
    except upload.UploadError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1


def _ocr_compare(cfg, args, models, truth) -> int:
    from . import ocrcompare, pull, rmdoc

    with tempfile.TemporaryDirectory(prefix="rmsend-ocr-") as t:
        if Path(args.document).suffix == ".rmdoc" and Path(args.document).is_file():
            path = Path(args.document)
        else:
            wanted = args.document.lower()
            found = [e for e in pull.list_documents() if wanted in e.path.lower()]
            if len(found) != 1:
                names = ", ".join(e.path for e in found[:8]) or "none"
                print(f"rmsend ocr-compare: {len(found)} documents match {args.document!r} "
                      f"({names}): be more specific", file=sys.stderr)
                return 2
            print(found[0].path)
            path = pull.download(found[0], Path(t))
        doc = rmdoc.load(path)
        return ocrcompare.compare(cfg, doc, models, truth, cfg.output_path / "ocr-compare")


def due_journal(cfg, state: dict, now) -> bool | None:
    """The scheduled journal (`[journal] schedule`), if its time has come:
    made once for the coming month, never twice. None if it wasn't due."""
    from types import SimpleNamespace

    from . import journal, paper

    settings = journal.load_settings(cfg.journal)
    job = SimpleNamespace(id=JOURNAL_JOB, schedule=settings.schedule)
    if not paper.is_due(job, state, now):
        return None
    year, month = journal.coming_month(now.date())
    made = state.setdefault("journals", [])
    key = f"{year}-{month:02d}"
    print(f"--- {now:%Y-%m-%d %H:%M} scheduled: journal {key}")
    if key in made:
        ok, message = True, f"{key} already made"
        print(f"  {message}")
    else:
        ok, message = make_journal(cfg, year, month)
        if ok and (cfg.upload != "none"):
            made.append(key)
    state["results"][JOURNAL_JOB] = {"when": now.isoformat(), "ok": ok, "message": message}
    if ok:
        state["scheduled"][JOURNAL_JOB] = now.isoformat()
    return ok


JOURNAL_JOB = "@journal"   # its key in the schedule's state (no edition can be named this)


def queue_command(argv: list[str], cfg) -> int:
    from . import paper

    p = argparse.ArgumentParser(prog="rmsend queue",
                                description="Save articles for the next paper.")
    p.add_argument("urls", nargs="*", metavar="URL")
    p.add_argument("-e", "--edition", help="only for this edition (default: the next paper made)")
    p.add_argument("--list", action="store_true", help="show what's saved")
    p.add_argument("--clear", action="store_true", help="forget everything saved")
    args = p.parse_args(argv)
    if args.clear:
        state = paper.load_state()
        state["queue"] = []
        paper.save_state(state)
        print("queue cleared")
        return 0
    if args.urls:
        n = paper.queue_add(args.urls, args.edition)
        print(f"saved {n} article(s) for the next paper" + ("" if n == len(args.urls)
                                                            else " (others already saved)"))
    if args.list or not args.urls:
        queue = paper.load_state()["queue"]
        if not queue:
            print("nothing saved")
        for q in queue:
            only = f" [{q['edition']}]" if q.get("edition") else ""
            print(f"{q['added']}{only} {q['url']}")
    return 0


def schedule_command(argv: list[str], cfg) -> int:
    import datetime as dt

    from . import paper, schedule

    p = argparse.ArgumentParser(
        prog="rmsend schedule",
        description="Make papers on time: a job (launchd on macOS, a systemd timer on Linux) "
                    "checks every half hour and makes the editions whose schedule, set in "
                    "the config, has come.")
    p.add_argument("action", choices=("install", "status", "remove"))
    args = p.parse_args(argv)
    cat = paper.load_catalog(cfg.paper)
    timed = [e for e in cat.editions.values() if e.schedule]
    from . import journal
    journal_schedule = journal.load_settings(cfg.journal).schedule
    try:
        if args.action == "install":
            for path in schedule.install():
                print(f"installed {path}")
            for note in schedule.notes():
                print(f"note: {note}")
            if not timed and not journal_schedule:
                print("no edition has a schedule yet: add one to the config, e.g.\n"
                      "  [paper.editions.tech]\n  schedule = \"daily 06:00\"")
        elif args.action == "remove":
            print("removed" if schedule.remove() else "was not installed")
            return 0
        installed = schedule.installed()
        kind = schedule.system()
        print(f"job ({kind}): {'installed' if installed else 'not installed'}"
              + (f", {'running' if schedule.running() else 'not running'}" if installed else ""))
    except schedule.ScheduleError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 1
    now = dt.datetime.now().astimezone()
    state = paper.load_state()
    for e in timed:
        last = state["results"].get(e.id)
        made = f"last: {last['when'][:16].replace('T', ' ')} {last['message']}" if last else "not made yet"
        nxt = paper.next_slot(e.schedule, now)
        print(f"  {e.id:10} {e.schedule:18} next {nxt:%a %b %-d %H:%M} · {made}")
    if journal_schedule:
        last = state["results"].get(JOURNAL_JOB)
        made = f"last: {last['when'][:16].replace('T', ' ')} {last['message']}" if last else "not made yet"
        nxt = paper.next_slot(journal_schedule, now)
        print(f"  {'journal':10} {journal_schedule:18} next {nxt:%a %b %-d %H:%M} · {made}")
    if installed:
        lines = schedule.last_log_lines()
        if lines:
            print(f"log ({schedule.log_path()}):")
            print("\n".join("  " + line for line in lines))
    return 0


def main(argv: list[str] | None = None) -> int:
    argv = sys.argv[1:] if argv is None else argv
    try:
        cfg = config_mod.load()
    except ValueError as exc:
        print(f"error: {exc}", file=sys.stderr)
        return 2
    if argv[:1] == ["setup"]:
        return upload.pair()
    if argv[:1] == ["doctor"]:
        return doctor()
    if argv[:1] == ["pull"]:
        return pull_command(argv[1:], cfg)
    commands = {"paper": paper_command, "journal": journal_command, "forms": forms_command,
                "edit": edit_command,
                "queue": queue_command, "ocr-compare": ocr_compare_command,
                "schedule": schedule_command}
    if argv[:1] and argv[0] in commands:
        try:
            return commands[argv[0]](argv[1:], cfg)
        except ValueError as exc:
            print(f"error: {exc}", file=sys.stderr)
            return 2

    args = build_parser().parse_args(argv)
    how = args.upload or cfg.upload
    folder = args.folder or cfg.folder
    session = webclip.new_session()
    failed = 0
    for item in args.inputs:
        print(item)
        try:
            with tempfile.TemporaryDirectory(prefix="rmsend-") as t:
                out = make(item, args, cfg, session, Path(t))
                print(f"  file: {out}")
                print(f"  {send(out, how, folder)}")
        except (requests.RequestException, ValueError, render.RenderError,
                upload.UploadError, RuntimeError) as exc:
            print(f"  error: {exc}", file=sys.stderr)
            failed += 1
    return 1 if failed else 0


if __name__ == "__main__":
    sys.exit(main())
