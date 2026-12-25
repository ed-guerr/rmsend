from rmsend.notes import load_note


def test_obsidian_note(tmp_path):
    vault = tmp_path / "vault"
    (vault / ".obsidian").mkdir(parents=True)
    (vault / "Images").mkdir()
    (vault / "Images" / "diagram.png").write_bytes(b"\x89PNG\r\n")
    (vault / "Notes").mkdir()
    note = vault / "Notes" / "My note.md"
    note.write_text(
        "---\ntitle: Real Title\nauthor:\n  - \"[[Ada Lovelace]]\"\nsource: https://x.org\n---\n"
        "# Real Title\n\nSee [[Other note|the other one]] and [[Plain]].\n\n"
        "![[diagram.png|300]]\n\n![[Some note]]\n\n> [!warning] Careful\n> body\n\n%%hidden%%done\n")
    doc = load_note(note)
    assert doc.title == "Real Title"
    assert doc.authors == ["Ada Lovelace"]
    assert doc.source == "https://x.org"
    assert "# Real Title" not in doc.body
    assert "the other one" in doc.body and "Plain" in doc.body and "[[" not in doc.body
    assert str((vault / "Images" / "diagram.png").resolve()) in doc.body
    assert "embedded: Some note" in doc.body
    assert "**Warning: Careful**" in doc.body
    assert "hidden" not in doc.body and "done" in doc.body


def test_plain_note_title_from_filename(tmp_path):
    note = tmp_path / "Shopping list.md"
    note.write_text("- eggs\n")
    assert load_note(note).title == "Shopping list"
