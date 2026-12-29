import os
import stat
import sys
from pathlib import Path

import pytest

from rmsend import cli, config, upload


def test_is_url():
    assert cli._is_url("https://example.com/x")
    assert cli._is_url("example.com/post")
    assert not cli._is_url("notes.md")


def test_note_path_reuses_same_source(tmp_path):
    (tmp_path / "T.md").write_text('---\nsource: "https://a.com/1"\n---\n')
    assert cli._note_path(tmp_path, "T.md", "https://a.com/1") == tmp_path / "T.md"
    assert cli._note_path(tmp_path, "T.md", "https://b.com/2") == tmp_path / "T (2).md"


def test_config_rejects_unknown_keys(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('uplod = "cloud"\n')
    with pytest.raises(ValueError, match="uplod"):
        config.load(p)


def test_config_written_on_first_run(tmp_path):
    p = tmp_path / "sub" / "c.toml"
    cfg = config.load(p)
    assert p.exists() and cfg.upload == "cloud" and cfg.format == "pdf"


@pytest.fixture
def fake_rmapi(tmp_path, monkeypatch):
    """A stand-in rmapi that logs its arguments and says 'entry already
    exists' for documents named in EXISTING."""
    bin_dir, log = tmp_path / "bin", tmp_path / "rmapi.log"
    bin_dir.mkdir()
    script = bin_dir / "rmapi"
    script.write_text(f"""#!{sys.executable}
import os, sys
open({str(log)!r}, "a").write(" ".join(sys.argv[1:]) + "\\n")
args = sys.argv[1:]
if args[:2] == ["-ni", "put"]:
    if os.environ.get("OLD_RMAPI") and any(a.startswith("--coverpage") for a in args):
        print("flag provided but not defined: -coverpage", file=sys.stderr)
        sys.exit(1)
    name = os.path.splitext(os.path.basename(args[-2]))[0]
    if name in os.environ.get("EXISTING", "").split("|"):
        print("Error: entry already exists (use --force to recreate)", file=sys.stderr)
        sys.exit(1)
""")
    script.chmod(0o755)
    token = tmp_path / "rmapi.conf"
    token.write_text("devicetoken: " + "x" * 60 + "\nusertoken: y\n")
    token.chmod(0o644)
    monkeypatch.setenv("PATH", f"{bin_dir}{os.pathsep}{os.environ['PATH']}")
    monkeypatch.setenv("RMAPI_CONFIG", str(token))
    return log, token


def test_cloud_upload_adds_never_replaces(fake_rmapi, tmp_path, monkeypatch):
    log, token = fake_rmapi
    monkeypatch.setenv("EXISTING", "Doc|Doc (2)")
    f = tmp_path / "Doc.pdf"
    f.write_bytes(b"%PDF-1.4")
    assert upload.cloud_upload(f, "Papers/2026") == "Doc (3)"
    calls = log.read_text()
    assert "-ni mkdir /Papers\n" in calls and "-ni mkdir /Papers/2026\n" in calls
    for forbidden in ("--force", "--content-only", " rm ", " mv "):
        assert forbidden not in calls
    assert stat.S_IMODE(token.stat().st_mode) == 0o600  # token locked down


def test_cloud_upload_first_page_cover(fake_rmapi, tmp_path, monkeypatch):
    log, _ = fake_rmapi
    f = tmp_path / "Paper.pdf"
    f.write_bytes(b"%PDF-1.4")
    assert upload.cloud_upload(f, "/Daily", first_page_cover=True) == "Paper"
    assert f"-ni put --coverpage=1 {f} /Daily" in log.read_text()
    # an rmapi without the option: sent anyway, without it
    monkeypatch.setenv("OLD_RMAPI", "1")
    g = tmp_path / "Other.pdf"
    g.write_bytes(b"%PDF-1.4")
    assert upload.cloud_upload(g, "/Daily", first_page_cover=True) == "Other"
    assert f"-ni put {g} /Daily" in log.read_text()
    assert "--force" not in log.read_text()


def test_cloud_upload_requires_pairing(tmp_path, monkeypatch):
    monkeypatch.setenv("RMAPI_CONFIG", str(tmp_path / "nope.conf"))
    f = tmp_path / "Doc.pdf"
    f.write_bytes(b"%PDF")
    with pytest.raises(upload.UploadError, match="rmsend setup"):
        upload.cloud_upload(f, "/Inbox")


def test_cli_markdown_to_pdf_no_upload(tmp_path, capsys):
    note = tmp_path / "Hello.md"
    note.write_text("# Hello\n\nSome text.\n")
    assert cli.main([str(note)]) == 0
    assert (tmp_path / "out" / "Hello.pdf").exists()
    assert "not uploaded" in capsys.readouterr().out


def test_device_option_from_cli_and_config(tmp_path, isolated_config):
    note = tmp_path / "Pro.md"
    note.write_text("Text.\n")
    assert cli.main([str(note), "--device", "pro"]) == 0
    import pymupdf
    w = pymupdf.open(tmp_path / "out" / "Pro.pdf")[0].rect.width * 25.4 / 72
    assert w == pytest.approx(179.7, abs=0.1)
    isolated_config.write_text(isolated_config.read_text() + 'device = "tablet"\n')
    with pytest.raises(ValueError, match="device"):
        config.load(isolated_config)


def test_ink_option_for_pdfs(tmp_path, one_column_pdf, isolated_config):
    import pymupdf
    # default "vivid": a copy is made even with --no-crop
    assert cli.main([str(one_column_pdf), "--no-crop"]) == 0
    assert (tmp_path / "out" / "plain.pdf").exists()
    # "normal" + --no-crop sends the original as it is
    (tmp_path / "out" / "plain.pdf").unlink()
    assert cli.main([str(one_column_pdf), "--no-crop", "--ink", "normal"]) == 0
    assert not (tmp_path / "out" / "plain.pdf").exists()
    # bold works through the layout too
    assert cli.main([str(one_column_pdf), "--sideways", "--ink", "bold"]) == 0
    assert pymupdf.open(tmp_path / "out" / "plain.pdf").page_count > 0
    assert cli.main([str(one_column_pdf), "--sideways", "--ink", "vivid"]) == 0
    isolated_config.write_text(isolated_config.read_text() + 'ink = "loud"\n')
    with pytest.raises(ValueError, match="ink"):
        config.load(isolated_config)


@pytest.mark.parametrize("platform, expected", [
    ("darwin", "Library/Application Support/rmapi/rmapi.conf"),
    ("linux", ".config/rmapi/rmapi.conf"),
])
def test_rmapi_token_where_rmapi_keeps_it(platform, expected, tmp_path, monkeypatch):
    """Same order as rmapi's config.ConfigPath: $RMAPI_CONFIG, ~/.rmapi, config dir."""
    from rmsend import upload
    monkeypatch.setattr(upload.sys, "platform", platform)
    monkeypatch.setattr(upload.Path, "home", classmethod(lambda cls: tmp_path))
    monkeypatch.delenv("RMAPI_CONFIG", raising=False)
    monkeypatch.delenv("XDG_CONFIG_HOME", raising=False)
    assert upload.token_path() == tmp_path / expected
    if platform == "linux":
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        assert upload.token_path() == tmp_path / "xdg" / "rmapi" / "rmapi.conf"
    (tmp_path / ".rmapi").write_text("old")
    assert upload.token_path() == tmp_path / ".rmapi"
    monkeypatch.setenv("RMAPI_CONFIG", str(tmp_path / "elsewhere.conf"))
    assert upload.token_path() == tmp_path / "elsewhere.conf"


def test_layout_option_and_config(tmp_path, one_column_pdf, isolated_config, monkeypatch):
    seen = []
    monkeypatch.setattr(cli.pdftools, "sideways",
                        lambda path, out, **kw: seen.append(("sideways", kw["rotate"], kw["verify"]))
                        or cli.shutil.copyfile(path, out) or out)
    monkeypatch.setattr(cli.pdftools, "crop",
                        lambda path, out: seen.append(("crop",)) or cli.shutil.copyfile(path, out) or out)
    # --layout original with normal ink sends the file as it is
    assert cli.main([str(one_column_pdf), "--layout", "original", "--ink", "normal"]) == 0
    assert not (tmp_path / "out" / "plain.pdf").exists() and seen == []
    assert cli.main([str(one_column_pdf), "--ink", "normal"]) == 0          # default: crop
    assert cli.main([str(one_column_pdf), "--layout", "sideways", "--ink", "normal"]) == 0
    # the config sets the layout and the rare settings
    isolated_config.write_text(isolated_config.read_text()
                               + 'layout = "sideways"\nturned = true\ncheck = false\n')
    assert cli.main([str(one_column_pdf), "--ink", "normal"]) == 0
    assert seen == [("crop",), ("sideways", 0, True), ("sideways", 90, False)]
    # old spellings still work
    assert cli.main([str(one_column_pdf), "--no-crop", "--ink", "normal"]) == 0
    assert len(seen) == 3
    isolated_config.write_text(isolated_config.read_text().replace('"sideways"', '"zoom"'))
    with pytest.raises(ValueError, match="layout"):
        config.load(isolated_config)


def test_rare_options_stay_out_of_the_help(capsys):
    with pytest.raises(SystemExit):
        cli.main(["--help"])
    out = capsys.readouterr().out
    assert "--layout" in out
    for hidden in ("--reflow", "--sideways", "--turned", "--no-check", "--no-crop",
                   "--no-save-md", "--full-page", "--notes-margin"):
        assert hidden not in out


def test_old_lm_studio_settings(tmp_path, capsys):
    cfg = tmp_path / "c.toml"
    cfg.write_text('ocr_model = "x"\nocr_api_key_env = "LM_API_TOKEN"\n')
    assert config.load(cfg).ocr_url == "http://127.0.0.1:8080/v1"
    assert "no longer used" in capsys.readouterr().err
    cfg.write_text('model_start = "lmstudio"\n')
    with pytest.raises(ValueError, match="llama-server"):
        config.load(cfg)
