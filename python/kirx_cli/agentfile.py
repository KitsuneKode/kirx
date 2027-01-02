"""Changing an agent's own settings file, in one careful way for every caller: a backup first, a change the agent makes meanwhile is never lost, a linked file stays a
link, its layout stays, and taking our part out gives back the bytes that were there before we came."""
import ctypes
import glob
import hashlib
import json
import os
import re
import stat
import tempfile
import time

BACKUP = ".bak-kittymux-"


class Unchanged(ValueError):
    """The file was left as it is; the message says why."""


class ByHand(Unchanged):
    """This disk cannot put our file in the place of theirs without a chance to lose what the agent writes meanwhile. A person changes it."""

    def __init__(self):
        super().__init__("files on that disk cannot be swapped in one step, so a change the agent makes at that moment could be lost")


def _read(path: str) -> bytes | None:
    try:
        with open(path, "rb") as f:
            return f.read()
    except FileNotFoundError:
        return None


def was(raw: bytes | None) -> str:
    """What a yes is tied to, beside the path: the exact bytes it was given for."""
    return hashlib.sha256(raw).hexdigest() if raw is not None else "new"


def read_only(path: str) -> bool:
    """A file (or the folder a new one goes in) that is not for changing: somebody made it so, or a package manager did."""
    try:
        return not os.stat(path).st_mode & stat.S_IWUSR or not os.access(path, os.W_OK) or not os.access(os.path.dirname(path), os.W_OK)
    except FileNotFoundError:
        folder = os.path.dirname(path)
        return os.path.isdir(folder) and not os.access(folder, os.W_OK)


def _exchange(a: str, b: str) -> bool:
    """Swap two files in one step, so that what was at `b` up to that very moment is at `a` afterwards. False: this system cannot."""
    try:
        return ctypes.CDLL(None, use_errno=True).renameat2(-100, os.fsencode(a), -100, os.fsencode(b), 2) == 0
    except (OSError, AttributeError):
        return False


def _put(tmp: str, path: str, raw: bytes | None, ours: bytes) -> bool:
    """Put our file at `path` if `raw` is still what is there. False, and theirs stays, when the agent wrote it meanwhile, up to the last moment."""
    if raw is None:
        try:
            os.link(tmp, path)
            return True
        except FileExistsError:
            return False
        except OSError:
            raise ByHand from None
    if not _exchange(tmp, path):
        raise ByHand
    if not os.path.islink(tmp) and _read(tmp) == raw:
        return True
    put, theirs = ours, _read(tmp)
    while True:                                       # theirs goes back. What comes out must be what we put there: if not, they wrote once more, and that goes back
        _exchange(tmp, path)
        out = _read(tmp)
        if out in (put, theirs):
            return False
        put, theirs = theirs, out


def _take(tmp: str, path: str, raw: bytes | None) -> bool:
    """Remove the file at `path` if `raw` is still what is there."""
    os.replace(path, tmp)
    if _read(tmp) == raw:
        return True
    try:
        os.link(tmp, path)
    except FileExistsError:
        pass                                          # a newer one is there already
    except OSError:
        os.replace(tmp, path)                         # a disk without links: theirs goes back
    return False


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


def edit(path: str, change, *, undo: bool = False, seen: tuple | None = None) -> tuple[str, list[str]]:
    """Apply `change(settings) -> (new settings, what changed)` to the file at `path`. Returns (the backup, "" when there was no file; what changed).
    `undo`: the change takes our part out, so the original bytes come back when nothing else was changed since, and a file that we made goes.
    `seen`: (the resolved file, `was` of its bytes) somebody said yes to; any other file or content is left alone.
    Unchanged: the file cannot be read as settings, is read-only, is not what was `seen`, or something else keeps writing it."""
    path = os.path.realpath(path)
    if read_only(path):
        raise Unchanged("it is read-only")
    for _ in range(3):
        raw = _read(path)
        if seen is not None and seen != (path, was(raw)):
            raise Unchanged("it is not the file you saw any more")
        new, changed = change(parse(raw))
        if not changed:
            return "", []
        original = _original(path, new) if undo else None
        gone = undo and original is None and not _meaning(new) and _ours_from_the_start(path, change)
        mode = stat.S_IMODE(os.stat(path).st_mode) & 0o600 if raw is not None else 0o600
        parent = os.path.dirname(path)
        os.makedirs(parent, mode=0o700, exist_ok=True)
        ours = original if original is not None else _dump(new, raw)
        fd, tmp = tempfile.mkstemp(dir=parent, prefix=".settings-")
        try:
            with os.fdopen(fd, "wb") as f:
                os.fchmod(fd, mode)
                f.write(ours)
            if _read(path) != raw:                        # the agent wrote it while we worked: start again from what it says now
                continue
            backup, done = _backup(path, raw, mode) if raw is not None and not gone else "", False
            try:
                done = _take(tmp, path, raw) if gone else _put(tmp, path, raw, ours)
            finally:
                if backup and not done:
                    os.unlink(backup)
            if done:
                return backup, changed
        finally:
            if os.path.exists(tmp):
                os.unlink(tmp)
    raise Unchanged("something else is writing it just now")
