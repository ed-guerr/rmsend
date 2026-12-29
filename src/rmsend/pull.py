"""rmsend pull: bring highlights, margin notes and handwritten notebooks from
the reMarkable cloud back into the vault.

- Annotated PDFs/EPUBs update the matching note (the one rmsend saved when the
  article was sent, matched by remarkable_id or by source URL), or get a new
  note in markdown_dir.
- Notebooks become one note each in notebooks_dir, page by page.
- rmsend's own documents are recognised by their PDF (pagemap.kind_of) and
  come back their own way (KINDS): a filled-in form becomes a note from its
  template; a red-pen edit is left for `rmsend edit --apply`.
- Handwriting is read by a local vision model (see ocr.py).

Everything rmsend writes sits between rmsend:start / rmsend:end markers and is
replaced on the next pull; anything you write outside them is kept.

Read-only on the device: it uses rmapi find / ls / get, nothing else.
"""

from __future__ import annotations

import datetime as dt
import hashlib
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile
from dataclasses import dataclass
from datetime import date
from pathlib import Path

from . import marks, pagemap, rmdoc, upload, webclip
from .config import Config
from .ocr import MARGIN_PROMPT, NOTEBOOK_PROMPT, PROMPT_VERSION, OcrError

def default_state_path() -> Path:
    """pull's state file: read when it's needed, so RMSEND_STATE set later
    (by a test, say) is honoured."""
    return Path(os.environ.get("RMSEND_STATE", "~/.local/state/rmsend/pull.json")).expanduser()
START = "<!-- rmsend:start (written by rmsend pull; changes inside are replaced) -->"
END = "<!-- rmsend:end -->"
BLOCK = re.compile(re.escape(START.split(" (")[0]) + r".*?" + re.escape(END), re.S)


# --------------------------------------------------------------------- device


@dataclass
class Entry:
    id: str
    name: str
    path: str
    modified: str
    tags: list[str]


def _rmapi_json(*args: str):
    proc = subprocess.run([upload.rmapi_bin(), "-ni", "-json", *args], capture_output=True,
                          text=True, timeout=300)
    if proc.returncode != 0:
        raise upload.UploadError(upload._err(proc))
    return json.loads(proc.stdout or "[]")


def list_documents() -> list[Entry]:
    proc = subprocess.run([upload.rmapi_bin(), "-ni", "find", "/"], capture_output=True,
                          text=True, timeout=300)
    if proc.returncode != 0:
        raise upload.UploadError(upload._err(proc))
    files = [line[4:] for line in proc.stdout.splitlines() if line.startswith("[f] ")]
    files = [f for f in files if not f.startswith("/trash/")]
    entries: list[Entry] = []
    for folder in sorted({f.rsplit("/", 1)[0] or "/" for f in files}):
        for item in _rmapi_json("ls", folder):
            if item.get("type") != "DocumentType":
                continue
            path = f"{folder.rstrip('/')}/{item['name']}"
            if path in files:
                tags = [t.get("name", t) if isinstance(t, dict) else t for t in item.get("tags") or []]
                entries.append(Entry(item["id"], item["name"], path, item.get("modifiedClient", ""), tags))
    return entries


def download(entry: Entry, into: Path) -> Path:
    proc = subprocess.run([upload.rmapi_bin(), "-ni", "get", entry.path], cwd=into,
                          capture_output=True, text=True, timeout=600)
    if proc.returncode != 0:
        raise upload.UploadError(f"download of {entry.path} failed: {upload._err(proc)}")
    found = list(into.glob("*.rmdoc")) + list(into.glob("*.zip"))
    if not found:
        raise upload.UploadError(f"rmapi saved nothing for {entry.path}")
    return found[0]


# ---------------------------------------------------------------------- notes


def _safe(name: str) -> str:
    return webclip.note_filename(name, "document")[: -len(".md")]


def _front_value(text: str, key: str) -> str:
    m = re.match(r"---\n(.*?)\n---", text, re.S)
    if not m:
        return ""
    line = re.search(rf"^{re.escape(key)}:\s*(.*)$", m[1], re.M)
    return line[1].strip().strip('"') if line else ""


def _add_front_value(text: str, key: str, value: str) -> str:
    if not text.startswith("---\n") or _front_value(text, key):
        return text
    end = text.index("\n---", 3)
    return f"{text[:end]}\n{key}: {webclip._yaml_str(value)}{text[end:]}"


def find_note(dirs: list[Path], doc_id: str, sources: list[str]) -> Path | None:
    for d in dirs:
        if not d.is_dir():
            continue
        for note in d.glob("*.md"):
            try:
                text = note.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if doc_id and _front_value(text, "remarkable_id") == doc_id:
                return note
            if sources and _front_value(text, "source") in sources:
                return note
    return None


def pdf_sources(doc: rmdoc.RmDoc) -> list[str]:
    """URLs that identify the original: rmsend's metadata, else page-1 links."""
    pdf = doc.pdf_document()
    if pdf is None:
        return []
    found = []
    subject = (pdf.metadata or {}).get("subject", "")
    if subject.startswith(("http://", "https://")):
        found.append(subject)
    if len(pdf):
        found += [l["uri"] for l in pdf[0].get_links() if l.get("uri")]
    return found


def paper_manifest(doc: rmdoc.RmDoc) -> dict | None:
    """The manifest of a daily paper (named in its PDF's subject), if it is one."""
    from . import paper
    pdf = doc.pdf_document()
    if pdf is None:
        return None
    return paper.find_manifest((pdf.metadata or {}).get("subject", ""))


def form_layout(doc: rmdoc.RmDoc) -> dict | None:
    """The layout embedded in a form made by `rmsend forms`, if this is a copy of one."""
    from . import forms

    pdf = doc.pdf_document()
    return forms.read_layout(pdf) if pdf is not None else None


def document_kind(doc: rmdoc.RmDoc) -> str | None:
    """Which of rmsend's own documents this is ("edit", "form", "paper"), or None."""
    if doc.file_type != "pdf":
        return None
    pdf = doc.pdf_document()
    if pdf is None:
        return None
    with pdf:
        return pagemap.kind_of(pdf)


def is_red_pen(doc: rmdoc.RmDoc) -> bool:
    return document_kind(doc) == "edit"


def find_note_anywhere(near: Path, doc_id: str) -> Path | None:
    """The note for this document anywhere in the vault (it may have been moved)."""
    from .notes import _vault_root

    root = _vault_root(near) or near
    if not root.is_dir():
        return None
    for note in root.rglob("*.md"):
        if ".obsidian" in note.parts or ".trash" in note.parts:
            continue
        try:
            text = note.read_text(encoding="utf-8")
        except (OSError, UnicodeDecodeError):
            continue
        if doc_id in text and _front_value(text, "remarkable_id") == doc_id:
            return note
    return None


def _copy_paper_note(article: dict, folder: Path, note: Path) -> None:
    """Write the article's note as kept with the paper, with its pictures."""
    note.parent.mkdir(parents=True, exist_ok=True)
    text = article["note"]
    src = folder / "attachments"
    if src.is_dir():
        dest = note.parent / "attachments"
        dest.mkdir(exist_ok=True)
        for f in src.iterdir():
            if f.name in text or f.name.replace(" ", "%20") in text:
                if not (dest / f.name).exists():
                    shutil.copyfile(f, dest / f.name)
    note.write_text(text, encoding="utf-8")


def upsert_block(note: Path, block: str, front: dict[str, str], title: str) -> None:
    body = f"{START}\n{block.strip()}\n{END}\n"
    if note.exists():
        text = note.read_text(encoding="utf-8")
        for key, value in front.items():
            text = _add_front_value(text, key, value)
        if BLOCK.search(text):
            text = BLOCK.sub(lambda _: body.rstrip("\n"), text, count=1)
        else:
            text = text.rstrip("\n") + "\n\n" + body
    else:
        lines = ["---", f"title: {webclip._yaml_str(title)}"]
        lines += [f"{k}: {webclip._yaml_str(v)}" for k, v in front.items()]
        lines += [f"created: {date.today().isoformat()}", "tags:", '  - "remarkable"', "---", ""]
        text = "\n".join(lines) + "\n" + body
    note.parent.mkdir(parents=True, exist_ok=True)
    note.write_text(text, encoding="utf-8")


def save_image(img, note: Path, doc: rmdoc.RmDoc, page: rmdoc.Page) -> str:
    attach = note.parent / "attachments"
    attach.mkdir(parents=True, exist_ok=True)
    stem = f"{_safe(doc.name)}-p{page.index + 1}"
    name = f"{stem}-{page.digest}.png"
    for old in attach.glob(f"{stem}-*.png"):  # earlier versions of this page
        if old.name != name and re.fullmatch(re.escape(stem) + r"-[0-9a-f]{12}\.png", old.name):
            old.unlink()
    img.save(attach / name)
    return "attachments/" + name.replace(" ", "%20")


def _tag(name: str) -> str:
    return "#" + re.sub(r"[^\w/-]+", "-", name.strip()).strip("-")


# ------------------------------------------------------------------- pulling


class Puller:
    def __init__(self, cfg: Config, *, use_ocr: bool = True, state_path: Path | None = None):
        self.cfg = cfg
        self.state_path = state_path or default_state_path()
        self.state = self._load_state()
        # Handwriting already read, by what was written and how it was asked:
        # cache/handwriting.json beside the state (safe to delete). It was in
        # pull.json before; that is read once.
        self.cache_path = self.state_path.parent / "cache" / "handwriting.json"
        try:
            self.cache = json.loads(self.cache_path.read_text())
        except (OSError, ValueError):
            self.cache = {}
        self.cache = {**self.state.pop("ocr", {}), **self.cache}
        self.ocr = cfg.model() if use_ocr else None
        self.ocr_warned = False
        self.missed = False  # some handwriting went unread: retry this doc next time

    def _load_state(self) -> dict:
        try:
            return json.loads(self.state_path.read_text())
        except (OSError, ValueError):
            return {"docs": {}}

    def save_state(self) -> None:
        self.state_path.parent.mkdir(parents=True, exist_ok=True)
        self.state_path.write_text(json.dumps(self.state, indent=1))
        self.cache_path.parent.mkdir(parents=True, exist_ok=True)
        self.cache_path.write_text(json.dumps(self.cache, indent=1, ensure_ascii=False))

    def read(self, img, prompt: str, key: str) -> str | None:
        """Cached handwriting recognition; None when no model is available."""
        if key in self.cache:
            return self.cache[key]
        if self.ocr is None:
            self.missed = True
            return None
        try:
            text = self.ocr.read(img, prompt)
        except OcrError as exc:
            if not self.ocr_warned:
                print(f"  ! handwriting not read: {exc}", file=sys.stderr)
                self.ocr_warned = True
            self.missed = True
            return None
        self.cache[key] = text
        return text

    def process(self, path: Path, entry_path: str = "") -> Path | None:
        doc = rmdoc.load(path)
        marked = [p for p in doc.pages if p.has_marks]
        # rmsend's own documents that come back their own way (see KINDS).
        handler = KINDS.get(document_kind(doc) or "")
        if handler is not None:
            done, result = handler(self, doc, marked, entry_path)
            if done:
                return result
        if not marked:
            if doc.file_type != "notebook":
                self.clear_marks(doc)
            return None
        if doc.file_type == "notebook":
            return self.notebook(doc, marked, entry_path)
        return self.annotated(doc, marked, entry_path)

    def annotated(self, doc: rmdoc.RmDoc, pages: list[rmdoc.Page], entry_path: str) -> Path:
        md_dir = self.cfg.markdown_path or self.cfg.notebooks_path
        if (manifest := paper_manifest(doc)) is not None:
            return self.paper(doc, pages, entry_path, manifest, md_dir)
        note = (find_note([md_dir, self.cfg.notebooks_path], doc.id, pdf_sources(doc))
                or md_dir / f"{_safe(doc.name)}.md")
        return self.annotate_note(doc, pages, entry_path, note, {"remarkable_id": doc.id},
                                  doc.name)

    def paper(self, doc: rmdoc.RmDoc, pages: list[rmdoc.Page], entry_path: str,
              manifest: dict, md_dir: Path) -> Path:
        """A daily paper: each article you marked gets its own note (made from
        the copy kept when the paper was built), with only its pages."""
        last = None
        for art in manifest["articles"]:
            mine = [p for p in pages if art["first_page"] <= p.index <= art["last_page"]]
            if not mine:
                continue
            note = find_note([md_dir], "", [art["url"]])
            if note is None:
                note = md_dir / webclip.note_filename(art["title"], "article")
                note = webclip.unique_path(note)
                _copy_paper_note(art, Path(manifest["folder"]), note)
            print(f"  {art['title'][:70]}")
            last = self.annotate_note(doc, mine, entry_path, note,
                                      {"remarkable_paper": manifest["name"]}, art["title"])
        return last or md_dir

    def annotate_note(self, doc: rmdoc.RmDoc, pages: list[rmdoc.Page], entry_path: str,
                      note: Path, front: dict[str, str], title: str) -> Path:
        pdf = doc.pdf_document()
        located: list[tuple[str, float, str]] = []  # (highlight, position, colour) for marks
        parts = [f"## reMarkable annotations", f"*Pulled {date.today().isoformat()} from "
                 f"`{entry_path or doc.name}`*"]
        for page in pages:
            parts.append(f"### Page {page.index + 1}")
            passages = [(h.text, h.hex) for h in page.glyph_highlights]
            if pdf is not None:
                passages += rmdoc.marker_text(page, pdf)
            parts += [f"> {text}" for text, _ in passages]
            where = page.index / max(1, len(doc.pages) - 1)
            located += [(text, where, hex_colour) for text, hex_colour in passages]
            if page.pen_lines:
                img = rmdoc.render_page(doc, page, pdf=pdf, ink=(220, 0, 0))
                notes = self.read(img, MARGIN_PROMPT, f"margin:{PROMPT_VERSION}:{page.digest}")
                if notes:
                    parts.append("\n".join(f"- ✍️ {n.strip()}" for n in notes.splitlines() if n.strip()))
                elif notes is None:
                    parts.append("- ✍️ *(handwriting not transcribed)*")
            if page.pen_lines or (pdf is not None and page.pdf_page is not None):
                ref = save_image(rmdoc.render_page(doc, page, pdf=pdf), note, doc, page)
                parts.append(f"![Page {page.index + 1}]({ref})")
        upsert_block(note, "\n\n".join(parts), front, title)
        text, count = marks.mark(note.read_text(encoding="utf-8"), located)
        note.write_text(text, encoding="utf-8")
        if located:
            print(f"  marked {count} of {len(located)} highlight(s) in the note's text")
        return note

    def clear_marks(self, doc: rmdoc.RmDoc) -> None:
        """Everything was erased on the device: unmark the note's text too."""
        md_dir = self.cfg.markdown_path or self.cfg.notebooks_path
        if (manifest := paper_manifest(doc)) is not None:
            notes = [find_note([md_dir], "", [a["url"]]) for a in manifest["articles"]]
        else:
            notes = [find_note([md_dir, self.cfg.notebooks_path], doc.id, pdf_sources(doc))]
        for note in filter(None, notes):
            text = note.read_text(encoding="utf-8")
            if marks.OLD_MARK.search(text):
                note.write_text(marks.unmark(text), encoding="utf-8")

    # ------------------------------------------------------------ rmsend's kinds

    def _edit(self, doc, marked, entry_path):
        print("  a red-pen document: bring its marks back with `rmsend edit --apply FILE`")
        return True, None

    def _form(self, doc, marked, entry_path):
        layout = form_layout(doc)
        if layout is None:           # a form whose layout is missing: an ordinary PDF
            return False, None
        return True, (self.form(doc, layout, entry_path) if marked else None)

    # ------------------------------------------------------------------ forms

    def form(self, doc: rmdoc.RmDoc, meta: dict, entry_path: str) -> Path | None:
        """A filled-in copy of a form: a note made from the form's template,
        each part of the page read on its own and put in its place."""
        from . import formnotes, forms

        kind = meta["type"]
        if doc.name.startswith(forms.PREFIX):
            print(f"  ! this is the form itself ({doc.name}): duplicate it before writing, "
                  "so it stays blank for the next note", file=sys.stderr)
        unread = False

        def read(lines, short: bool, label: str) -> str:
            nonlocal unread
            prompt = (formnotes.field_prompt(kind, label) if short
                      else formnotes.form_prompt(kind, label))
            ask = hashlib.sha1(prompt.encode()).hexdigest()[:8]
            key = f"form:{PROMPT_VERSION}:{ask}:{formnotes.ink_key(lines)}"
            text = self.read(formnotes.ink_image(lines), prompt, key)
            if text is None:
                unread = True
            return text or ""

        v = formnotes.read_values(meta, doc, read)
        if unread:
            self.missed = True
            print("  handwriting not read yet: the note is made on a later pull", file=sys.stderr)
            return None

        when = (dt.datetime.fromtimestamp(doc.created_ms / 1000) if doc.created_ms
                else dt.datetime.now())
        records = self.state.setdefault("forms", {})
        rec = records.get(doc.id)
        note = Path(rec["note"]) if rec and Path(rec["note"]).exists() else None
        dest = self.form_notes_dir(kind)
        if note is None:
            note = find_note_anywhere(dest, doc.id)
        if note is not None:
            current = note.read_text(encoding="utf-8")
            if not rec or hashlib.sha256(current.encode()).hexdigest() != rec.get("hash"):
                print(f"  {note.name} was changed in the vault since it was pulled: left as is")
                return note
        else:
            name = formnotes.note_name(doc.name, kind, v.title, when)
            note = webclip.unique_path(dest / webclip.note_filename(name, kind.lower()))
        if not v.title:
            v.title = note.stem
        pdf = doc.pdf_document()
        pictures = [(page.index + 1, save_image(rmdoc.render_page(doc, page, pdf=pdf), note, doc, page))
                    for page in doc.pages if page.has_marks]
        text = formnotes.make_note(meta, v, when, {"remarkable_id": doc.id, "remarkable_form": kind},
                                   pictures)
        note.parent.mkdir(parents=True, exist_ok=True)
        note.write_text(text, encoding="utf-8")
        records[doc.id] = {"note": str(note), "hash": hashlib.sha256(text.encode()).hexdigest()}
        print(f"  {kind}: {v.title}")
        return note

    def form_notes_dir(self, kind: str) -> Path:
        from . import forms
        from .notes import _vault_root

        try:
            types = forms.load_settings(self.cfg.forms).types
        except ValueError:
            types = []
        where = next((t.notes for t in types if t.name == kind), "")
        if not where:
            return self.cfg.notebooks_path
        path = Path(where).expanduser()
        if path.is_absolute():
            return path
        return (_vault_root(self.cfg.notebooks_path) or self.cfg.notebooks_path) / path

    def notebook(self, doc: rmdoc.RmDoc, pages: list[rmdoc.Page], entry_path: str) -> Path:
        nb_dir = self.cfg.notebooks_path
        note = find_note([nb_dir], doc.id, []) or nb_dir / f"{_safe(doc.name)}.md"
        tags = " ".join(_tag(t) for t in doc.tags)
        parts = [f"*Handwritten notebook, pulled {date.today().isoformat()} from "
                 f"`{entry_path or doc.name}`* {tags}".rstrip()]
        for page in pages:
            heading = f"## Page {page.index + 1}"
            if page.tags:
                heading += " " + " ".join(_tag(t) for t in page.tags)
            img = rmdoc.render_page(doc, page)
            text = self.read(img, NOTEBOOK_PROMPT, f"notebook:{PROMPT_VERSION}:{page.digest}")
            ref = save_image(img, note, doc, page)
            body = text if text else ("*(handwriting not transcribed)*" if text is None else "")
            parts.append(f"{heading}\n\n{body}\n\n![Page {page.index + 1}]({ref})".replace("\n\n\n", "\n\n"))
        upsert_block(note, "\n\n".join(parts),
                     {"source": f"remarkable://{doc.id}", "remarkable_id": doc.id}, doc.name)
        return note

    def run(self, *, everything: bool = False, only: list[str] | None = None,
            dry_run: bool = False) -> int:
        if not upload.is_paired():
            raise upload.UploadError("not paired with the reMarkable cloud yet: run `rmsend setup`")
        if self.ocr is not None:
            from . import model_server
            model_server.ensure(self.cfg)
        if self.ocr is not None and not self.ocr.available():
            print(f"  ! no vision model at {self.cfg.ocr_url}; handwriting will be marked "
                  "untranscribed (start LM Studio or llama-server, or see `ocr_url` in the config)",
                  file=sys.stderr)
            self.ocr = None
        entries = list_documents()
        if only:
            wanted = [o.lower() for o in only]
            entries = [e for e in entries if any(w in e.path.lower() for w in wanted)]
        changed = [e for e in entries
                   if everything or only or self.state["docs"].get(e.id) != e.modified]
        if not changed:
            print("nothing changed since the last pull")
            return 0
        failed = 0
        for entry in changed:
            if dry_run:
                print(f"would pull {entry.path}")
                continue
            print(entry.path)
            self.missed = False
            try:
                with tempfile.TemporaryDirectory(prefix="rmsend-pull-") as t:
                    note = self.process(download(entry, Path(t)), entry.path)
                print(f"  note: {note}" if note else "  no annotations")
                if not self.missed:
                    self.state["docs"][entry.id] = entry.modified
            except (upload.UploadError, OSError, ValueError, KeyError) as exc:
                print(f"  error: {exc}", file=sys.stderr)
                failed += 1
            self.save_state()
        return 1 if failed else 0


# What pull does with each of rmsend's own documents, by the kind its PDF
# says it is (pagemap.kind_of). A handler returns (done, result); not done
# means "treat it as any other document". Papers need nothing special here:
# an annotated paper is matched to its manifest in Puller.annotated.
KINDS = {
    "edit": Puller._edit,
    "form": Puller._form,
}
