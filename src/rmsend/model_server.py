"""Start the local model server when rmsend needs it and it isn't running.

With model_start = "llama-server" (or "lmstudio") in the config, the first
time a command needs the model (translation, briefing summaries, handwriting
in pull) and nothing answers at ocr_url, rmsend starts the server, waits for
the model to load, and stops it again when the command ends. A server that
was already running is used and left alone: rmsend only ever stops what it
started itself.
"""

from __future__ import annotations

import atexit
import shutil
import subprocess
import time
from pathlib import Path
from urllib.parse import urlparse

import requests

LOAD_TIMEOUT = 300          # seconds to wait for a model to load
_tried = False
_cleanup: list = []


class ModelStartError(RuntimeError):
    pass


def _find(tool: str, *extra: str) -> str | None:
    found = shutil.which(tool)
    if found:
        return found
    for d in ("/opt/homebrew/bin", "/usr/local/bin", *extra):
        p = Path(d).expanduser() / tool
        if p.exists():
            return str(p)
    return None


def _local_port(url: str) -> tuple[str, int]:
    u = urlparse(url)
    if u.hostname not in ("127.0.0.1", "localhost", "::1"):
        raise ModelStartError(f"ocr_url {url} isn't on this computer: start that server yourself")
    return u.hostname, u.port or 80


def log_path() -> Path:
    from .paper import state_dir
    return state_dir() / "model-server.log"


def _answers(cfg) -> bool:
    from .ocr import Ocr
    return Ocr(cfg.ocr_url, cfg.ocr_model, cfg.ocr_api_key_env).available()


def ensure(cfg, report=print) -> bool:
    """True if a model answers at cfg.ocr_url, starting one first if the
    config says to. Tries to start at most once per run."""
    global _tried
    if _answers(cfg):
        return True
    if cfg.model_start == "off" or _tried:
        return False
    _tried = True
    began = time.monotonic()
    try:
        ready = _start_llama(cfg, report) if cfg.model_start == "llama-server" else _start_lms(cfg, report)
    except (ModelStartError, OSError, subprocess.SubprocessError) as exc:
        report(f"! could not start {cfg.model_start}: {exc}")
        return False
    if ready:
        report(f"  {cfg.model_start} ready ({time.monotonic() - began:.0f}s)")
    return ready


# ------------------------------------------------------------------ llama.cpp


def llama_command(cfg) -> list[str]:
    exe = cfg.llama_server or _find("llama-server")
    if not exe:
        raise ModelStartError("llama-server not found: install llama.cpp (brew install llama.cpp) "
                              "or set llama_server in the config")
    if not cfg.llama_model:
        raise ModelStartError("set llama_model in the config: the .gguf file to load")
    model = Path(cfg.llama_model).expanduser()
    if not model.exists():
        raise ModelStartError(f"llama_model {model} doesn't exist")
    host, port = _local_port(cfg.ocr_url)
    cmd = [exe, "-m", str(model), "--host", host, "--port", str(port)]
    if cfg.llama_mmproj:
        mmproj = Path(cfg.llama_mmproj).expanduser()
        if not mmproj.exists():
            raise ModelStartError(f"llama_mmproj {mmproj} doesn't exist")
        cmd += ["--mmproj", str(mmproj)]
    return cmd + [str(a) for a in cfg.llama_args]


def _start_llama(cfg, report) -> bool:
    cmd = llama_command(cfg)
    host, port = _local_port(cfg.ocr_url)
    health = f"http://{host}:{port}/health"
    report(f"  starting llama-server ({Path(cfg.llama_model).name})...")
    log = log_path()
    log.parent.mkdir(parents=True, exist_ok=True)
    out = open(log, "ab")  # noqa: SIM115 - kept open for the server's lifetime
    proc = subprocess.Popen(cmd, stdout=out, stderr=subprocess.STDOUT, stdin=subprocess.DEVNULL,
                            start_new_session=True)

    def stop() -> None:
        if proc.poll() is None:
            proc.terminate()
            try:
                proc.wait(15)
            except subprocess.TimeoutExpired:
                proc.kill()
        out.close()
    _cleanup.append(stop)
    deadline = time.monotonic() + LOAD_TIMEOUT
    while time.monotonic() < deadline:
        if proc.poll() is not None:
            tail = log.read_text(errors="replace").strip().splitlines()[-3:]
            raise ModelStartError(f"llama-server stopped (exit {proc.returncode}): "
                                  + " | ".join(tail) + f" (see {log})")
        try:
            if requests.get(health, timeout=2).status_code == 200 and _answers(cfg):
                return True
        except requests.RequestException:
            pass
        time.sleep(1.5)
    raise ModelStartError(f"llama-server didn't load the model in {LOAD_TIMEOUT}s (see {log})")


# ------------------------------------------------------------------ LM Studio


def _start_lms(cfg, report) -> bool:
    lms = _find("lms", "~/.lmstudio/bin")
    if not lms:
        raise ModelStartError("LM Studio's lms command not found (~/.lmstudio/bin/lms)")
    if not cfg.ocr_model:
        raise ModelStartError("set ocr_model in the config: the model for LM Studio to load")
    _, port = _local_port(cfg.ocr_url)
    report(f"  starting LM Studio's server ({cfg.ocr_model})...")
    run = lambda *a: subprocess.run([lms, *a], capture_output=True, text=True, timeout=LOAD_TIMEOUT)  # noqa: E731
    r = run("server", "start", "--port", str(port))
    if r.returncode != 0:
        raise ModelStartError((r.stderr or r.stdout).strip()[:200])
    _cleanup.append(lambda: run("server", "stop"))
    r = run("load", cfg.ocr_model, "--yes")
    if r.returncode != 0:
        raise ModelStartError((r.stderr or r.stdout).strip()[:200])
    _cleanup.insert(0, lambda: run("unload", cfg.ocr_model))
    deadline = time.monotonic() + 60
    while time.monotonic() < deadline:
        if _answers(cfg):
            return True
        time.sleep(1.5)
    raise ModelStartError("LM Studio's server didn't answer")


@atexit.register
def stop_started() -> None:
    """Stop whatever this run started (and nothing else)."""
    while _cleanup:
        try:
            _cleanup.pop(0)()
        except Exception:  # noqa: BLE001 - best effort at exit
            pass


def describe(cfg) -> str:
    """For rmsend doctor."""
    if cfg.model_start == "off":
        return "not started by rmsend (model_start = \"off\")"
    if cfg.model_start == "llama-server":
        try:
            return "started when needed: " + " ".join(llama_command(cfg)[:3]) + " ..."
        except ModelStartError as exc:
            return f"can't be started: {exc}"
    lms = _find("lms", "~/.lmstudio/bin")
    return (f"started when needed with {lms}" if lms and cfg.ocr_model
            else "can't be started: needs LM Studio's lms and ocr_model")
