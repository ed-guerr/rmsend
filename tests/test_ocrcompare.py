from pathlib import Path

import pytest

from rmsend import cli, ocrcompare, rmdoc

NOTEBOOK = Path(__file__).parent / "fixtures" / "move-notebook.rmdoc"


def test_scores():
    assert ocrcompare.cer("Better reMarkable OS", "Better reMarkable OS") == 0
    assert ocrcompare.cer("abcd", "abed") == pytest.approx(0.25)
    assert ocrcompare.cer("- one\n- two", "one two") == 0          # list marks and spacing ignored
    assert ocrcompare.words_found("the cat sat", "sat the dog") == pytest.approx(2 / 3)
    assert ocrcompare.words_found("", "x") == 1.0


def test_parse_model(tmp_path):
    (tmp_path / "m.gguf").write_text("x")
    (tmp_path / "p.gguf").write_text("x")
    m = ocrcompare.parse_model(f"qwen={tmp_path / 'm.gguf'},{tmp_path / 'p.gguf'}")
    assert m.name == "qwen" and m.mmproj.endswith("p.gguf")
    for bad in ("qwen", "=x.gguf", f"q={tmp_path / 'missing.gguf'}"):
        with pytest.raises(ValueError):
            ocrcompare.parse_model(bad)


def test_compare_ranks_models(isolated_config, tmp_path, monkeypatch, capsys):
    from rmsend import config
    cfg = config.load(isolated_config)
    texts = {"good": "Better reMarkable OS", "poor": "Bitter remarkable of"}
    monkeypatch.setattr(ocrcompare, "run_model", lambda cfg, m, doc, layout: (texts[m.name], 3.0))
    models = [ocrcompare.Model("poor", "a"), ocrcompare.Model("good", "b")]
    assert ocrcompare.compare(cfg, rmdoc.load(NOTEBOOK), models, "Better reMarkable OS",
                              tmp_path / "out") == 0
    out = capsys.readouterr().out
    table = out[out.index("errors (CER)"):]
    assert table.index("good") < table.index("poor") and "0.0%" in table
    assert (tmp_path / "out" / "poor.txt").read_text() == "Bitter remarkable of\n"


def test_cli_needs_a_model(isolated_config, capsys):
    assert cli.main(["ocr-compare", "x.rmdoc"]) == 2
    assert "no models" in capsys.readouterr().err
