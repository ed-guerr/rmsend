import datetime as dt
import socket
import sys
import time
from dataclasses import replace

import pytest
import requests

from rmsend import config, model_server, paper

FAKE = r'''
import json, sys, time
from http.server import BaseHTTPRequestHandler, HTTPServer
args = sys.argv[1:]
open(args[args.index("--log") + 1] if "--log" in args else "/dev/null", "w").write(" ".join(args))
port = int(args[args.index("--port") + 1])
time.sleep(1)                                  # "loading the model"
class H(BaseHTTPRequestHandler):
    def do_GET(self):
        body = b'{"status":"ok"}' if self.path == "/health" else json.dumps({"data": [{"id": "m"}]}).encode()
        self.send_response(200); self.end_headers(); self.wfile.write(body)
    def log_message(self, *a): pass
HTTPServer(("127.0.0.1", port), H).serve_forever()
'''


def _port():
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


@pytest.fixture
def fresh(monkeypatch):
    monkeypatch.setattr(model_server, "_tried", False)
    monkeypatch.setattr(model_server, "_cleanup", [])
    yield
    model_server.stop_started()


def _cfg(tmp_path, port, **kw):
    exe = tmp_path / "llama-server"
    exe.write_text(f"#!{sys.executable}\n{FAKE}")
    exe.chmod(0o755)
    model = tmp_path / "m.gguf"
    model.write_bytes(b"gguf")
    return replace(config.Config(), ocr_url=f"http://127.0.0.1:{port}/v1", model_start="llama-server",
                   llama_server=str(exe), llama_model=str(model),
                   llama_args=["--log", str(tmp_path / "args.txt")], **kw)


def test_starts_llama_server_when_needed_and_stops_it(tmp_path, fresh):
    port = _port()
    cfg = _cfg(tmp_path, port)
    said = []
    assert model_server.ensure(cfg, report=said.append)
    args = (tmp_path / "args.txt").read_text()
    assert f"--port {port}" in args and "--host 127.0.0.1" in args and "m.gguf" in args
    assert any("ready" in m for m in said)
    assert model_server.ensure(cfg, report=said.append)        # already up: used as is
    model_server.stop_started()
    time.sleep(0.5)
    with pytest.raises(requests.RequestException):
        requests.get(f"http://127.0.0.1:{port}/health", timeout=1)


def test_a_running_server_is_used_and_left_alone(tmp_path, fresh, monkeypatch):
    cfg = _cfg(tmp_path, _port())
    monkeypatch.setattr(model_server, "_answers", lambda cfg: True)
    assert model_server.ensure(cfg) and model_server._cleanup == []


def test_off_or_misconfigured_never_starts(tmp_path, fresh):
    cfg = replace(_cfg(tmp_path, _port()), model_start="off")
    assert not model_server.ensure(cfg)
    said = []
    bad = replace(_cfg(tmp_path, _port()), llama_model=str(tmp_path / "missing.gguf"))
    assert not model_server.ensure(bad, report=said.append)
    assert "doesn't exist" in said[0]
    remote = replace(_cfg(tmp_path, _port()), ocr_url="http://example.com:8080/v1")
    model_server._tried = False
    assert not model_server.ensure(remote, report=said.append) and "isn't on this computer" in said[-1]


def test_config_rejects_unknown_model_start(tmp_path):
    p = tmp_path / "c.toml"
    p.write_text('model_start = "ollama"\n')
    with pytest.raises(ValueError, match="model_start"):
        config.load(p)


def test_edition_folders():
    cat = paper.load_catalog({"editions": {
        "monthly": {"folder": "/Monthly"},
        "tech": {"folder": "/Daily/{year}-{month}"}}})
    day = dt.date(2027, 3, 1)
    assert paper.folder_for(cat.editions["monthly"], cat.settings, day) == "/Monthly"
    assert paper.folder_for(cat.editions["tech"], cat.settings, day) == "/Daily/2027-03"
    assert paper.folder_for(cat.editions["world"], cat.settings, day) == "/Daily"
    with pytest.raises(ValueError, match="folder"):
        paper.load_catalog({"editions": {"tech": {"folder": "/Daily/{week}"}}})
