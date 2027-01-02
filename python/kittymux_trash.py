"""The desktop's Trash, as the freedesktop.org Trash specification describes it. One rename each way: nothing here copies, empties or deletes."""
from contextlib import contextmanager, suppress
import ctypes
import errno
from itertools import count
import os
from pathlib import Path
import re
import stat
import time
from urllib.parse import quote, unquote_to_bytes

_libc = ctypes.CDLL(None, use_errno=True)


@contextmanager
def opened(path, make=False):
    """A folder held open, so nobody can swap it for a link meanwhile. Refuses one that is reached through a link."""
    real = os.path.realpath(path)
    if real == path:
        if make:
            os.makedirs(path, mode=0o700, exist_ok=True)
        fd = os.open(path, os.O_RDONLY | os.O_DIRECTORY)
        try:
            real = os.readlink(f"/proc/self/fd/{fd}")
            if real == path:
                yield fd
                return
        finally:
            os.close(fd)
    raise ValueError(f"{path} goes through a link to {real}, and kirX does not follow links when it moves files. Put a real folder there and try again")


def move(src, dst, make=False):
    """Rename, never onto something that is already there."""
    with opened(os.path.dirname(src)) as a, opened(os.path.dirname(dst), make) as b:
        if _libc.renameat2(a, os.fsencode(os.path.basename(src)), b, os.fsencode(os.path.basename(dst)), 1):      # RENAME_NOREPLACE
            code = ctypes.get_errno()
            raise OSError(code, "this disk has no safe rename" if code == errno.EINVAL else os.strerror(code), dst)


def mounts():
    """Every mount point with its filesystem type. Device numbers miss bind mounts, this list does not."""
    try:
        rows = [row.split(b" ") for row in Path("/proc/self/mountinfo").read_bytes().splitlines()]
    except OSError:
        raise ValueError("kirX cannot read the list of mounts here, so it moved nothing. Move the folder with your file manager") from None
    return {os.fsdecode(re.sub(rb"\\([0-7]{3})", lambda m: bytes([int(m[1], 8)]), row[4])): row[row.index(b"-") + 1].decode() for row in rows}


def holding(path):
    """The mount point this path lives on."""
    return max((m for m in mounts() if m == "/" or path == m or path.startswith(m + "/")), key=len)


def _trashes(path):
    """(Trash folder, the folder its paths are relative to), in the order the specification gives."""
    data = os.environ.get("XDG_DATA_HOME", "")
    yield (data if os.path.isabs(data) else os.path.expanduser("~/.local/share")).rstrip("/") + "/Trash", None
    top, uid = holding(path), os.getuid()
    try:
        mode = os.lstat(os.path.join(top, ".Trash")).st_mode
        if stat.S_ISDIR(mode) and mode & stat.S_ISVTX:
            yield os.path.join(top, ".Trash", str(uid)), top
    except OSError:
        pass
    yield os.path.join(top, f".Trash-{uid}"), top


def _ready(trash, path):
    """Make the Trash if this filesystem can hold it. False when a rename into it could not work."""
    near = trash
    while not os.path.lexists(near):
        near = os.path.dirname(near)
    if os.stat(near).st_dev != os.lstat(path).st_dev:
        return False
    for folder in (trash, trash + "/files", trash + "/info"):
        with opened(folder, make=True) as fd:
            if os.fstat(fd).st_uid != os.getuid():
                return False
    return True


def note(there):
    """The .trashinfo beside a trashed item."""
    files, name = os.path.split(there)
    return os.path.join(os.path.dirname(files), "info", name + ".trashinfo")


def _describe(there, path, top):
    raw = f"[Trash Info]\nPath={quote(os.fsencode(os.path.relpath(path, top) if top else path))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n"
    folder, name = os.path.split(note(there))
    with opened(folder) as fd, open(name, "x", opener=lambda name, flags: os.open(name, flags, 0o600, dir_fd=fd)) as f:      # "x" reserves the name.
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())                # A power cut must not leave a moved folder without its old path.


def send(path, before):
    """Move a folder to the Trash and return where it is now. `before` hears that place first, so a caller that is killed can find it again."""
    why = "the Trash is on another disk"
    for trash, top in _trashes(path):
        try:
            if not _ready(trash, path):
                continue
        except OSError as e:
            why = f"{trash}: {e.strerror}"
            continue
        for n in count(1):
            there = os.path.join(trash, "files", os.path.basename(path) + (f".{n}" if n > 1 else ""))
            if os.path.lexists(there):
                continue
            before(there)
            try:
                _describe(there, path, top)
                move(path, there)
                return there
            except FileExistsError as e:
                if e.filename == there:     # Somebody's folder arrived without a note.
                    forget(there, path, taken=True)
            except (OSError, ValueError) as e:
                forget(there, path)
                if getattr(e, "errno", None) != errno.EXDEV:
                    raise
                break
    raise ValueError(f"Nothing was moved: {why}. kirX only moves a folder in one step. Move {path} yourself with your file manager")


def forget(there, path, taken=False):
    """Drop our own note once its folder has left the Trash, or never got there (`taken`: somebody's did). Never the folder, never another note."""
    folder, name = os.path.split(note(there))
    with suppress(OSError, ValueError, TypeError), opened(folder) as fd:
        with open(name, opener=lambda name, flags: os.open(name, flags | os.O_NOFOLLOW, dir_fd=fd)) as f:
            text = f.read()
        said = os.fsdecode(unquote_to_bytes(re.search(r"^Path=(.*)$", text, re.M)[1])) if text else path      # Empty: killed before the first word.
        if (taken or not os.path.lexists(there)) and (said == path or path.endswith("/" + said)):
            os.unlink(name, dir_fd=fd)
