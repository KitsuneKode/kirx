"""Serialize setup and removal. Publish only complete files and links."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
from contextlib import contextmanager


def fingerprint(path):
    if path.is_symlink():
        return "link:" + os.readlink(path)
    if not path.exists():
        return None
    return hashlib.sha256(path.read_bytes()).hexdigest()


def identity(value):
    if isinstance(value, Path):
        return "link:" + str(value)
    return hashlib.sha256(value).hexdigest()


def atomic(path, data, mode=None):
    """Keep the previous file intact until the replacement is complete."""
    with tempfile.TemporaryDirectory(dir=path.parent) as tmp:
        new = Path(tmp) / "new"
        if isinstance(data, Path):
            new.symlink_to(data)
        else:
            with new.open("wb") as f:
                f.write(data)
                f.flush()
                os.fsync(f.fileno())
            new.chmod(mode if mode is not None else (path.stat().st_mode & 0o777 if path.is_file() else 0o600))
        new.replace(path)


def recover(journal):
    if not journal.exists():
        return
    # Compatibility only. New installs never write an undo log.
    entries = json.loads(journal.read_bytes() or b"[]")
    if not isinstance(entries, list):
        raise ValueError("invalid undo log")
    for name, before, after, content, mode in reversed(entries):
        path = Path(name)
        now = fingerprint(path)
        if now == before:
            continue
        if now != after:
            raise SystemExit(f"Cannot recover {journal}. Save changes to {path} before recovery.")
        if before is None:
            path.unlink()
        elif before.startswith("link:"):
            atomic(path, Path(before[5:]))
        else:
            atomic(path, base64.b64decode(content), mode)
    journal.unlink()


def writable(path):
    if not os.access(path.parent, os.W_OK | os.X_OK) or not path.parent.stat().st_mode & 0o222:
        raise SystemExit(f"Cannot install. Directory is read-only: {path.parent}")
    if not path.is_symlink() and path.exists() and (
            not path.is_file() or not path.stat().st_mode & 0o222 or not os.access(path, os.W_OK)):
        raise SystemExit(f"Cannot install. File is read-only: {path}")


def write(path, data):
    if fingerprint(path) != identity(data):
        atomic(path, data)


def refresh_fonts(folder):
    if shutil.which("fc-cache"):
        try:
            subprocess.run(["fc-cache", "-f", folder], capture_output=True, check=True, timeout=30)
        except (OSError, subprocess.SubprocessError):
            print("Could not refresh fonts. Retry with fc-cache -f.", file=sys.stderr)


@contextmanager
def transaction(data):
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (data / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = data / ".install-undo.json"
        try:
            recover(journal)
        except (OSError, ValueError, TypeError, AttributeError) as exc:
            raise SystemExit(f"Cannot recover {journal}. Check the file and permissions: {exc}") from None
        yield
