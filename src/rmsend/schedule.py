"""rmsend schedule: make daily papers on time, with the system's own scheduler.

- macOS: a launchd job (~/Library/LaunchAgents/com.rmsend.paper.plist).
- Linux: a systemd user timer and service (~/.config/systemd/user/rmsend-paper.*).

Either one runs `rmsend paper --due` every half hour (and at login, after
waking or booting); that makes only the editions whose scheduled time has
passed since they were last made. When each edition comes is set in the
config ([paper.editions.NAME] schedule = "daily 06:00"), so changing a time
needs no reinstall. Nothing runs in the cloud: a computer that is off makes
nothing.

With RMSEND_SCHEDULE_DIR set (tests, trials) the job files are written there
and launchctl / systemctl are never called.
"""

from __future__ import annotations

import os
import plistlib
import shutil
import subprocess
import sys
from pathlib import Path

LABEL = "com.rmsend.paper"          # launchd
UNIT = "rmsend-paper"               # systemd
INTERVAL = 1800                     # seconds between checks
OVERRIDE = "RMSEND_SCHEDULE_DIR"


class ScheduleError(RuntimeError):
    pass


def system() -> str:
    """launchd, systemd, or "" where neither is supported."""
    if sys.platform == "darwin":
        return "launchd"
    if sys.platform.startswith("linux"):
        return "systemd"
    return ""


def _require_system() -> str:
    kind = system()
    if not kind:
        raise ScheduleError(
            "rmsend schedule supports macOS (launchd) and Linux (systemd). Elsewhere, have "
            "your own scheduler run `rmsend paper --due` every half hour.")
    return kind


def jobs_dir() -> Path:
    if os.environ.get(OVERRIDE):
        return Path(os.environ[OVERRIDE]).expanduser()
    if system() == "launchd":
        return Path.home() / "Library" / "LaunchAgents"
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    base = Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config"
    return base / "systemd" / "user"


def job_paths() -> list[Path]:
    d = jobs_dir()
    if _require_system() == "launchd":
        return [d / f"{LABEL}.plist"]
    return [d / f"{UNIT}.service", d / f"{UNIT}.timer"]


def log_path() -> Path:
    from .paper import state_dir
    return state_dir() / "paper.log"


def _program() -> list[str]:
    exe = shutil.which("rmsend")
    if exe:
        return [exe]
    return [sys.executable, "-m", "rmsend.cli"]


def _environment() -> dict[str, str]:
    """Scheduled jobs get a bare PATH: give them the folders of the tools
    rmsend runs (pandoc, typst, rmapi), wherever they are installed, and a
    non-default config or token location if one is in use."""
    dirs = []
    for tool in ("pandoc", "typst", "rmapi", "rmsend"):
        if found := shutil.which(tool):
            dirs.append(str(Path(found).parent))
    dirs += ["/opt/homebrew/bin", "/usr/local/bin", "/usr/bin", "/bin", "/usr/sbin", "/sbin"]
    env = {"PATH": ":".join(dict.fromkeys(dirs))}
    for name in ("RMSEND_CONFIG", "RMSEND_STATE", "RMAPI_CONFIG", "XDG_CONFIG_HOME"):
        if os.environ.get(name):
            env[name] = os.environ[name]
    return env


def launchd_job() -> dict:
    log = str(log_path())
    return {
        "Label": LABEL,
        "ProgramArguments": [*_program(), "paper", "--due"],
        "StartInterval": INTERVAL,
        "RunAtLoad": True,
        "EnvironmentVariables": _environment(),
        "StandardOutPath": log,
        "StandardErrorPath": log,
        "ProcessType": "Background",
        "LowPriorityIO": True,
    }


def _quote(arg: str) -> str:
    """A word in a systemd command line or setting (spaces and quotes escaped)."""
    if arg and not any(c in arg for c in ' "\'\\$%;'):
        return arg
    return '"' + arg.replace("\\", "\\\\").replace('"', '\\"').replace("%", "%%").replace("$", "$$") + '"'


def systemd_units() -> dict[str, str]:
    log = str(log_path())
    command = " ".join(_quote(a) for a in [*_program(), "paper", "--due"])
    env = "\n".join(f"Environment={_quote(f'{k}={v}')}" for k, v in _environment().items())
    service = f"""[Unit]
Description=rmsend: make the daily papers that are due

[Service]
Type=oneshot
ExecStart={command}
{env}
StandardOutput=append:{log}
StandardError=append:{log}
Nice=10
IOSchedulingClass=idle
"""
    timer = f"""[Unit]
Description=rmsend: check for due papers every half hour

[Timer]
OnStartupSec=2min
OnCalendar=*:0/{INTERVAL // 60}
Persistent=true

[Install]
WantedBy=timers.target
"""
    return {f"{UNIT}.service": service, f"{UNIT}.timer": timer}


def _run(*cmd: str) -> subprocess.CompletedProcess:
    if os.environ.get(OVERRIDE):  # a test or trial folder: never touch the real scheduler
        return subprocess.CompletedProcess(list(cmd), 1, "", "scheduler not used")
    try:
        return subprocess.run(list(cmd), capture_output=True, text=True)
    except FileNotFoundError as exc:
        return subprocess.CompletedProcess(list(cmd), 127, "", str(exc))


def _domain() -> str:
    return f"gui/{os.getuid()}"


def install() -> list[Path]:
    kind = _require_system()
    folder = jobs_dir()
    folder.mkdir(parents=True, exist_ok=True)
    log_path().parent.mkdir(parents=True, exist_ok=True)
    if kind == "launchd":
        path = folder / f"{LABEL}.plist"
        with path.open("wb") as fh:
            plistlib.dump(launchd_job(), fh)
        written = [path]
        _run("launchctl", "bootout", f"{_domain()}/{LABEL}")  # an older copy, if loaded
        proc = _run("launchctl", "bootstrap", _domain(), str(path))
    else:
        written = []
        for name, text in systemd_units().items():
            (folder / name).write_text(text, encoding="utf-8")
            written.append(folder / name)
        _run("systemctl", "--user", "daemon-reload")
        proc = _run("systemctl", "--user", "enable", "--now", f"{UNIT}.timer")
    if proc.returncode != 0 and not os.environ.get(OVERRIDE):
        raise ScheduleError(f"the job files are written, but {proc.args[0]} could not start "
                            f"them: {proc.stderr.strip()}")
    return written


def remove() -> bool:
    kind = _require_system()
    if kind == "launchd":
        _run("launchctl", "bootout", f"{_domain()}/{LABEL}")
    else:
        _run("systemctl", "--user", "disable", "--now", f"{UNIT}.timer")
    found = False
    for path in job_paths():
        if path.exists():
            path.unlink()
            found = True
    if kind == "systemd" and found:
        _run("systemctl", "--user", "daemon-reload")
    return found


def installed() -> bool:
    return all(p.exists() for p in job_paths())


def running() -> bool:
    if _require_system() == "launchd":
        return _run("launchctl", "print", f"{_domain()}/{LABEL}").returncode == 0
    return _run("systemctl", "--user", "is-active", "--quiet", f"{UNIT}.timer").returncode == 0


def notes() -> list[str]:
    """Things worth knowing after installing, for this system."""
    if system() == "systemd":
        return ["systemd runs user timers only while you're logged in. To make papers when "
                "you're not (on a server, say): loginctl enable-linger $USER"]
    return []


def last_log_lines(n: int = 8) -> list[str]:
    try:
        return log_path().read_text(errors="replace").splitlines()[-n:]
    except OSError:
        return []
