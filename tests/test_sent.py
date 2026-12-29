"""The record of what rmsend sent, the one-time import of the older files,
and the state kept beside it (history, handwriting cache)."""

import json

import pymupdf

from rmsend import forms, paper, pull, redpen, sent


def test_put_find_update_and_prune(isolated_config):
    s = sent.load()
    assert s.documents == {}
    s.put("a1", "edit", "/d/draft.md", name="Edit - Draft", folder="/Edits", round=1)
    s.put("a2", "edit", "/d/draft.md", name="Edit - Draft (2)", folder="/Edits", round=2)
    assert list(s.of_kind("edit")) == ["a2"]               # only the newest comes back
    doc_id, rec = s.find("edit", "/d/draft.md")
    assert doc_id == "a2" and rec["round"] == 2
    s.update("a2", applied_sha="x")
    s.put("p1", "paper", "tech", replace=False, name="2026-12-30-Tech Paper", folder="/Daily")
    s.put("p2", "paper", "tech", replace=False, name="2026-12-31-Tech Paper", folder="/Daily")
    s.documents["p1"]["sent"] = "2020-01-01"
    s.prune("paper", 90)
    assert list(s.of_kind("paper")) == ["p2"]
    sent.save(s)
    back = sent.load()
    assert back.get("a2")["applied_sha"] == "x" and back.find("nothing", "x") is None
    assert len(sent.new_id()) == 16 and sent.new_id() != sent.new_id()


def test_older_records_are_read_once(isolated_config):
    d = paper.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "edits.json").write_text(json.dumps({"files": {
        "(practice)": {"name": "Edit - Red pen practice", "folder": "/Edits", "round": 1,
                       "sha": "abc", "sent": "2026-12-29"}}}))
    (d / "forms.json").write_text(json.dumps({"sent": {"/Forms/Ideas/Idea": "f00d"}}))
    s = sent.load()
    _, edit = s.find("edit", "(practice)")
    assert edit["name"] == "Edit - Red pen practice" and edit["sent"] == "2026-12-29"
    _, form = s.find("form", "/Forms/Ideas/Idea")
    assert form["fingerprint"] == "f00d" and form["folder"] == "/Forms/Ideas"
    sent.save(s)
    (d / "edits.json").write_text("{}")             # the old files are no longer read
    assert sent.load().find("edit", "(practice)")
    assert (d / "forms.json").exists()               # and are left in place


def test_documents_carry_their_id(tmp_path, isolated_config):
    built = redpen.build("Some words to edit.\n", "x", tmp_path, ink_mode="normal", doc_id="e1")
    with pymupdf.open(built.path) as pdf:
        assert redpen.read_layout(pdf)["id"] == "e1"
    settings = forms.load_settings({})
    t = next(t for t in settings.types if t.name == "Meeting")   # its template ships with rmsend
    out = forms.build(settings, t, tmp_path, ink_mode="normal", doc_id="f1")
    with pymupdf.open(out) as pdf:
        assert forms.read_layout(pdf)["id"] == "f1"


def test_paper_history_moves_to_history_json(isolated_config):
    d = paper.state_dir()
    d.mkdir(parents=True, exist_ok=True)
    (d / "paper.json").write_text(json.dumps({"sent": {"https://a/1": "2099-01-01"}, "queue": []}))
    state = paper.load_state()
    assert "https://a/1" in state["sent"]
    paper.save_state(state)
    assert json.loads((d / "history.json").read_text())["sent"] == {"https://a/1": "2099-01-01"}


def test_handwriting_cache_has_its_own_file(isolated_config, tmp_path):
    from rmsend import config
    state = tmp_path / "s" / "pull.json"
    state.parent.mkdir()
    state.write_text(json.dumps({"docs": {"d": "t"}, "ocr": {"k": "read before"}}))
    p = pull.Puller(config.load(), use_ocr=False, state_path=state)
    assert p.read(None, "prompt", "k") == "read before"
    p.save_state()
    assert "ocr" not in json.loads(state.read_text())
    assert json.loads((tmp_path / "s" / "cache" / "handwriting.json").read_text()) == {"k": "read before"}
