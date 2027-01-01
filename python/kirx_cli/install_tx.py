"""A private undo log shared by checkout setup and release switching."""
import base64
import fcntl
import hashlib
import json
import os
from pathlib import Path
import signal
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
            new.write_bytes(data)
            new.chmod(mode if mode is not None else (path.stat().st_mode & 0o777 if path.is_file() else 0o600))
        new.replace(path)


def recover(journal):
    if not journal.exists():
        return
    for name, before, after, content, mode in reversed(json.loads(journal.read_bytes())):
        path = Path(name)
        now = fingerprint(path)
        if now == before:
            continue
        if now != after:
            raise SystemExit(f"Interrupted setup. Save changes to {path} before recovery.")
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


def apply(journal, targets, refresh):
    undo = []
    for path, value in targets.items():
        before, after = fingerprint(path), identity(value)
        if before == after:
            continue
        writable(path)
        content, mode = None, None
        if before and not path.is_symlink():
            content = base64.b64encode(path.read_bytes()).decode()
            mode = path.stat().st_mode & 0o777
        undo.append((str(path), before, after, content, mode))
    if not undo:
        return
    atomic(journal, json.dumps(undo).encode(), 0o600)
    for name, before, *_ in undo:
        path = Path(name)
        if fingerprint(path) != before:
            raise SystemExit(f"File changed during installation: {path}")
        atomic(path, targets[path])
        refresh(path)
    journal.unlink()


@contextmanager
def transaction(data):
    data.mkdir(mode=0o700, parents=True, exist_ok=True)
    with (data / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        journal = data / ".install-undo.json"

        def stop(signum, frame):
            raise SystemExit(128 + signum)

        handlers = {sig: signal.signal(sig, stop) for sig in (signal.SIGHUP, signal.SIGINT, signal.SIGTERM)}
        try:
            recover(journal)
            try:
                yield journal
            except BaseException:
                for sig in handlers:
                    signal.signal(sig, signal.SIG_IGN)
                recover(journal)
                raise
        finally:
            for sig, handler in handlers.items():
                signal.signal(sig, handler)
