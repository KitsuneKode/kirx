"""Changing an agent's own settings file, in one careful way for every caller: a backup first, a change the agent makes meanwhile is never lost, a linked file stays a
link, its layout stays, and taking our part out gives back the bytes that were there before we came."""
import glob
import json
import os
import re
import stat
import tempfile
import time

BACKUP = ".bak-kittymux-"


class Unchanged(ValueError):
    """The file was left as it is; the message says why."""


def _read(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def parse(raw: bytes | None) -> dict:
    """The settings in `raw` ({} for no file). Only a JSON object whose `hooks` is the shape the agents document (or nothing) can be changed."""
    if raw is None:
        return {}
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError):
        raise Unchanged("it is not plain JSON that kirX can read") from None
    events = data.get("hooks") if isinstance(data, dict) else 0
    good = not events and events != 0 or isinstance(events, dict) and all(
        groups is None or isinstance(groups, list) and all(
            isinstance(g, dict) and isinstance(g.get("hooks", []), list) and all(isinstance(h, dict) for h in g.get("hooks", [])) for g in groups) for groups in events.values())
    if not isinstance(data, dict) or not good:
        raise Unchanged("its hooks are not in a form kirX knows")
    return data


def _meaning(data: dict) -> dict:
    """`data` without empty hook containers: what an uninstall is compared by."""
    hooks = {event: groups for event, groups in (data.get("hooks") or {}).items() if groups}
    return {**{k: v for k, v in data.items() if k != "hooks"}, **({"hooks": hooks} if hooks else {})}


def _dump(data: dict, like: bytes | None) -> bytes:
    """`data` laid out like the file it came from."""
    was = (like or b"").decode("utf-8", "replace")
    step = re.search(r"\n([ \t]+)\S", was)
    compact = bool(was) and "\n" not in was.strip()
    text = json.dumps(data, ensure_ascii="\\u" in was, indent=None if compact else step[1] if step else 2,
                      separators=(",", ":" if re.search(r'":\S', was) else ": ") if compact else None)
    if "\r\n" in was:
        text = text.replace("\n", "\r\n")
    return (text + ("" if was and not was.endswith("\n") else "\r\n" if "\r\n" in was else "\n")).encode("utf-8", "surrogatepass")


def _original(path: str, data: dict) -> bytes | None:
    """The bytes of our newest backup that says exactly what `data` says."""
    for name in sorted(glob.glob(glob.escape(path) + BACKUP + "*"), key=lambda p: os.stat(p).st_mtime_ns, reverse=True):
        try:
            raw = _read(name)
            if raw is not None and _meaning(parse(raw)) == _meaning(data):
                return raw
        except (OSError, Unchanged):
            pass
    return None


def _ours_from_the_start(path: str, change) -> bool:
    """No backup shows this file without our part: there was no file before we came."""
    for name in glob.glob(glob.escape(path) + BACKUP + "*"):
        try:
            if not change(parse(_read(name)))[1]:
                return False
        except (OSError, Unchanged):
            return False
    return True


def _backup(path: str, raw: bytes, mode: int) -> str:
    stem = f"{path}{BACKUP}{time.strftime('%Y%m%d-%H%M%S')}"
    name, n = stem, 1
    while True:
        try:
            fd = os.open(name, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
            break
        except FileExistsError:
            n += 1
            name = f"{stem}-{n}"
    with os.fdopen(fd, "wb") as f:
        f.write(raw)
    return name


def edit(path: str, change, *, undo: bool = False) -> tuple[str, list[str]]:
    """Apply `change(settings) -> (new settings, what changed)` to the file at `path`. Returns (the backup, "" when there was no file; what changed).
    `undo`: the change takes our part out, so the original bytes come back when nothing else was changed since, and a file that we made goes.
    Unchanged: the file cannot be read as settings, or something else keeps writing it."""
    path = os.path.realpath(path)
    for _ in range(3):
        raw = _read(path)
        new, changed = change(parse(raw))
        if not changed:
            return "", []
        original = _original(path, new) if undo else None
        gone = undo and original is None and not _meaning(new) and _ours_from_the_start(path, change)
        mode = stat.S_IMODE(os.stat(path).st_mode) & 0o600 if raw is not None else 0o600
        parent = os.path.dirname(path)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".settings-")
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(fd, mode)
                f.write(original if original is not None else _dump(new, raw))
            if _read(path) != raw:                        # the agent wrote it while we worked: start again from what it says now
                continue
            backup = _backup(path, raw, mode) if raw is not None and not gone else ""
            if _read(path) != raw:
                if backup:
                    os.unlink(backup)
                continue
            if gone:
                os.unlink(path)
            else:
                os.replace(tmp, path)
            return backup, changed
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    raise Unchanged("something else is writing it just now")
