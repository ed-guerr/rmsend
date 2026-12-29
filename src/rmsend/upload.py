"""Get files onto the device: reMarkable cloud (rmapi) or the USB web interface.

Safety rule: rmsend only ever *adds* documents. It never runs rmapi's rm, mv,
or put --force / --content-only, so a bug here cannot touch existing notes.
"""

from __future__ import annotations

import os
import shutil
import stat
import subprocess
import sys
import tempfile
from pathlib import Path

import requests

USB_HOST = "http://10.11.99.1"
CONTENT_TYPES = {".pdf": "application/pdf", ".epub": "application/epub+zip"}


class UploadError(RuntimeError):
    pass


# ------------------------------------------------------------------------ cloud


def rmapi_bin() -> str:
    path = shutil.which("rmapi")
    if not path:
        raise UploadError("rmapi is not installed; see docs/install.md (Install rmapi)")
    return path


def user_config_dir() -> Path:
    """Go's os.UserConfigDir, which rmapi uses: ~/Library/Application Support
    on macOS, $XDG_CONFIG_HOME or ~/.config elsewhere."""
    if sys.platform == "darwin":
        return Path.home() / "Library" / "Application Support"
    xdg = os.environ.get("XDG_CONFIG_HOME", "")
    return Path(xdg) if os.path.isabs(xdg) else Path.home() / ".config"


def token_path() -> Path:
    """Where rmapi keeps its login token (mirrors rmapi's config.ConfigPath):
    $RMAPI_CONFIG, else ~/.rmapi if it exists, else <config dir>/rmapi/rmapi.conf."""
    if env := os.environ.get("RMAPI_CONFIG"):
        return Path(env).expanduser()
    legacy = Path.home() / ".rmapi"
    if legacy.exists():
        return legacy
    return user_config_dir() / "rmapi" / "rmapi.conf"


def is_paired() -> bool:
    path = token_path()
    try:
        return "devicetoken" in path.read_text() and path.stat().st_size > 40
    except OSError:
        return False


def secure_token() -> None:
    """The token grants full access to the cloud account: owner-only, always."""
    path = token_path()
    if not path.exists():
        return
    mode = stat.S_IMODE(path.stat().st_mode)
    if mode & 0o077:
        path.chmod(0o600)


def pair() -> int:
    """Run rmapi interactively once so it can ask for the one-time code."""
    print("Get a one-time code at https://my.remarkable.com/device/browser/connect")
    print("then paste it below. Type 'exit' at the rmapi prompt when it shows '[/]>'.\n")
    code = subprocess.call([rmapi_bin()])
    secure_token()
    return code


def _rmapi(*args: str) -> subprocess.CompletedProcess:
    return subprocess.run([rmapi_bin(), "-ni", *args], capture_output=True, text=True,
                          timeout=300)


def cloud_upload(file: Path, folder: str, first_page_cover: bool = False) -> str:
    """Upload under a name that is free in `folder`; returns the name used.
    first_page_cover: show page 1 as the document's thumbnail (paper covers),
    whatever the device's cover setting."""
    if not is_paired():
        raise UploadError("not paired with the reMarkable cloud yet: run `rmsend setup`")
    secure_token()
    folder = "/" + folder.strip("/") if folder.strip("/") else "/"
    if folder != "/":
        # Create each level; rmapi says "entry already exists" (exit 0) if present.
        parts = folder.strip("/").split("/")
        for i in range(1, len(parts) + 1):
            proc = _rmapi("mkdir", "/" + "/".join(parts[:i]))
            if proc.returncode != 0:
                raise UploadError(f"could not create {folder}: {_err(proc)}")

    with tempfile.TemporaryDirectory(prefix="rmsend-up-") as t:
        candidate = file
        for n in range(2, 50):
            flags = ["--coverpage=1"] if first_page_cover else []
            proc = _rmapi("put", *flags, str(candidate), folder)
            if flags and proc.returncode != 0 and "coverpage" in _err(proc):
                first_page_cover, flags = False, []  # an rmapi without the option
                proc = _rmapi("put", str(candidate), folder)
            if proc.returncode == 0:
                return candidate.stem
            if "already exists" not in _err(proc):
                raise UploadError(f"upload failed: {_err(proc)}")
            # Same name already on the device: send a copy named "Title (n)".
            candidate = Path(t) / f"{file.stem} ({n}){file.suffix}"
            shutil.copyfile(file, candidate)
    raise UploadError(f"too many documents named {file.stem!r} in {folder}")


def _err(proc: subprocess.CompletedProcess) -> str:
    text = (proc.stderr.strip() or proc.stdout.strip()).splitlines()
    return text[-1] if text else f"rmapi exited with {proc.returncode}"


# -------------------------------------------------------------------------- usb


def usb_available(timeout: float = 2.0) -> bool:
    try:
        requests.get(USB_HOST + "/", timeout=timeout)
        return True
    except requests.RequestException:
        return False


def usb_upload(file: Path) -> str:
    if not usb_available():
        raise UploadError(
            "device not reachable at 10.11.99.1: plug it in with USB, unlock it, and turn on "
            "Settings > Storage > USB web interface")
    ctype = CONTENT_TYPES.get(file.suffix.lower(), "application/octet-stream")
    with file.open("rb") as fh:
        resp = requests.post(
            USB_HOST + "/upload",
            files={"file": (file.name, fh, ctype)},
            headers={"Origin": USB_HOST, "Referer": USB_HOST + "/"},
            timeout=300,
        )
    if resp.status_code >= 400:
        raise UploadError(f"USB upload failed: HTTP {resp.status_code} {resp.text[:200]}")
    return file.stem


def send(file: Path, how: str, folder: str, first_page_cover: bool = False) -> str:
    """Put a file on the device the configured way ("cloud", "usb" or "none");
    says what happened."""
    if how == "cloud":
        name = cloud_upload(file, folder, first_page_cover)
        return f"uploaded to {folder.rstrip('/') or ''}/{name} (cloud)"
    if how == "usb":
        return f"uploaded {usb_upload(file)} over USB"
    return "not uploaded"
