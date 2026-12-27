"""rmsend schedule: make daily papers on time with a macOS launchd job.

The job runs `rmsend paper --due` every half hour (and when you log in or the
Mac wakes); that makes only the editions whose scheduled time has passed since
they were last made. When each edition comes is set in the config
([paper.editions.NAME] schedule = "daily 06:00"), so changing a time needs no
reinstall. Nothing runs in the cloud: a Mac that is shut down makes nothing.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.rmsend.paper"
INTERVAL = 1800  # seconds between checks


def agents_dir() -> Path:
    return Path(os.environ.get("RMSEND_LAUNCH_AGENTS", "~/Library/LaunchAgents")).expanduser()


def plist_path() -> Path:
    return agents_dir() / f"{LABEL}.plist"


def log_path() -> Path:
    from .paper import state_dir
    return state_dir() / "paper.log"


def _program() -> list[str]:
    exe = shutil.which("rmsend")
    if exe:
        return [exe]
    return [sys.executable, "-m", "rmsend.cli"]


def _path_env() -> str:
    """launchd jobs get a bare PATH: give it the folders of the tools rmsend
    runs (pandoc, typst, rmapi), wherever they are installed."""
    dirs = []
    for tool in ("pandoc", "typst", "rmapi", "rmsend"):
        if found := shutil.which(tool):
            dirs.append(str(Path(found).parent))
    dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    return ":".join(dict.fromkeys(dirs))


def job() -> dict:
    env = {"PATH": _path_env()}
    for name in ("RMSEND_CONFIG", "RMSEND_STATE", "RMAPI_CONFIG"):
        if os.environ.get(name):  # a non-default config or token location
            env[name] = os.environ[name]
    log = str(log_path())
    return {
        "Label": LABEL,
        "ProgramArguments": [*_program(), "paper", "--due"],
        "StartInterval": INTERVAL,
        "RunAtLoad": True,
        "EnvironmentVariables": env,
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
        "LowPriorityIO": True,
    }


def _launchctl(*args: str) -> subprocess.CompletedProcess:
    if "RMSEND_LAUNCH_AGENTS" in os.environ:  # a test or trial folder: never touch launchd
        return subprocess.CompletedProcess(["launchctl", *args], 1, "", "launchd not used")
    return subprocess.run(["launchctl", *args], capture_output=True, text=True)


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install(*, load: bool = True) -> Path:
    path = plist_path()
    path.parent.mkdir(parents=True, exist_ok=True)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    with path.open("wb") as fh:
        plistlib.dump(job(), fh)
    if load:
        _launchctl("bootout", f"{_domain()}/{LABEL}")  # an older copy, if loaded
        proc = _launchctl("bootstrap", _domain(), str(path))
        if proc.returncode != 0 and "RMSEND_LAUNCH_AGENTS" not in os.environ:
            raise RuntimeError(f"launchctl could not load {path}: {proc.stderr.strip()}")
    return path


def remove(*, unload: bool = True) -> bool:
    path = plist_path()
    if unload:
        _launchctl("bootout", f"{_domain()}/{LABEL}")
    if path.exists():
        path.unlink()
        return True
    return False


def loaded() -> bool:
    return _launchctl("print", f"{_domain()}/{LABEL}").returncode == 0


def last_log_lines(n: int = 8) -> list[str]:
    try:
        return log_path().read_text(errors="replace").splitlines()[-n:]
    except OSError:
        return []
