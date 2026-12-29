"""What rmsend has put on the device and expects back: one record, sent.json.

Every document rmsend means to read back (a red-pen edit, a form, a paper,
later an annotated copy) gets a stable id when it is made. The id is embedded
in the document (in its layout, or for a paper in its PDF subject) and keys
its record here:

    {"version": 1, "documents": {ID: {"kind": "edit", "source": "/path/draft.md",
                                       "name": "Edit - Draft", "folder": "/Edits",
                                       "sent": "2026-12-30", ...}}}

`source` is what the document was made from (a file, a form's device path,
an edition), so `rmsend edit --apply FILE` finds its document from the file.
Kinds add their own fields (a red-pen edit's round, a form's fingerprint).

The record is only about what was sent. The device documents describe
themselves (pagemap), so one rmsend doesn't know about still comes back
through pull as any other document.

On first use, the older per-feature files (edits.json, forms.json) are read
into it once; they are left in place, untouched.
"""

from __future__ import annotations

import datetime as dt
import json
import uuid
from pathlib import Path

VERSION = 1


def state_dir() -> Path:
    from .paper import state_dir as base
    return base()


def path() -> Path:
    return state_dir() / "sent.json"


def new_id() -> str:
    return uuid.uuid4().hex[:16]


class Sent:
    def __init__(self, data: dict | None = None):
        self.data = data or {"version": VERSION, "documents": {}}

    @property
    def documents(self) -> dict[str, dict]:
        return self.data["documents"]

    # -- reading

    def get(self, doc_id: str) -> dict | None:
        return self.documents.get(doc_id)

    def find(self, kind: str, source: str) -> tuple[str, dict] | None:
        """The latest document of this kind made from this source."""
        hits = [(i, r) for i, r in self.documents.items()
                if r.get("kind") == kind and r.get("source") == source]
        return max(hits, key=lambda h: h[1].get("sent", "")) if hits else None

    def of_kind(self, kind: str) -> dict[str, dict]:
        return {i: r for i, r in self.documents.items() if r.get("kind") == kind}

    # -- writing

    def put(self, doc_id: str, kind: str, source: str, *, replace: bool = True, **fields) -> dict:
        """Record a document just sent. With replace, earlier documents of the
        same kind and source are forgotten: only the newest comes back."""
        if replace:
            for i in [i for i, r in self.documents.items()
                      if r.get("kind") == kind and r.get("source") == source and i != doc_id]:
                del self.documents[i]
        rec = {"kind": kind, "source": source, "sent": dt.date.today().isoformat(), **fields}
        self.documents[doc_id] = rec
        return rec

    def update(self, doc_id: str, **fields) -> None:
        self.documents.setdefault(doc_id, {}).update(fields)

    def forget(self, doc_id: str) -> None:
        self.documents.pop(doc_id, None)

    def prune(self, kind: str, days: int) -> None:
        """Forget documents of this kind sent more than `days` ago."""
        cutoff = (dt.date.today() - dt.timedelta(days=days)).isoformat()
        for i in [i for i, r in self.of_kind(kind).items() if r.get("sent", "") < cutoff]:
            del self.documents[i]


def load() -> Sent:
    p = path()
    try:
        data = json.loads(p.read_text(encoding="utf-8"))
        if data.get("version") == VERSION:
            return Sent(data)
    except (OSError, ValueError):
        pass
    s = Sent()
    _import_older(s)
    return s


def save(s: Sent) -> None:
    p = path()
    p.parent.mkdir(parents=True, exist_ok=True)
    tmp = p.with_suffix(".tmp")
    tmp.write_text(json.dumps(s.data, indent=1, ensure_ascii=False), encoding="utf-8")
    tmp.replace(p)


def _import_older(s: Sent) -> None:
    """The records kept before sent.json: red-pen edits and forms."""
    d = state_dir()
    try:
        edits = json.loads((d / "edits.json").read_text(encoding="utf-8")).get("files", {})
    except (OSError, ValueError):
        edits = {}
    for source, rec in edits.items():
        rec = dict(rec)
        s.put(new_id(), "edit", source, sent=rec.pop("sent", ""), **rec)
    try:
        forms = json.loads((d / "forms.json").read_text(encoding="utf-8")).get("sent", {})
    except (OSError, ValueError):
        forms = {}
    for where, mark in forms.items():
        folder, _, name = where.rpartition("/")
        s.put(new_id(), "form", where, name=name, folder=folder or "/", fingerprint=mark, sent="")


# ---------------------------------------------------------------- the device


def fetch(rec: dict, tmp: Path) -> Path:
    """Download the document a record names (read-only: rmapi get)."""
    from . import pull

    folder, name = rec["folder"], rec["name"]
    entry = pull.Entry("", name, f"{folder.rstrip('/')}/{name}", "", [])
    return pull.download(entry, tmp)
