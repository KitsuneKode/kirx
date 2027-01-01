"""The desktop's Trash, as the freedesktop.org Trash specification describes it. One rename each way: nothing here copies, empties or deletes."""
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


def rename_new(src, dst):
    """Rename, but never onto something that is already there (os.rename replaces a file or an empty folder)."""
    code = errno.ENOSYS
    if hasattr(_libc, "renameat2"):
        if _libc.renameat2(-100, os.fsencode(src), -100, os.fsencode(dst), 1) == 0:   # AT_FDCWD, RENAME_NOREPLACE
            return
        code = ctypes.get_errno()
    if code not in (errno.ENOSYS, errno.EINVAL):
        raise OSError(code, os.strerror(code), str(dst))
    if os.path.lexists(dst):       # A filesystem without the flag.
        raise FileExistsError(errno.EEXIST, os.strerror(errno.EEXIST), str(dst))
    os.rename(src, dst)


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
    yield (data if os.path.isabs(data) else os.path.expanduser("~/.local/share")) + "/Trash", None
    top, uid = holding(path), os.getuid()
    try:
        mode = os.lstat(os.path.join(top, ".Trash")).st_mode
        if stat.S_ISDIR(mode) and mode & stat.S_ISVTX:
            yield os.path.join(top, ".Trash", str(uid)), top
    except OSError:
        pass
    yield os.path.join(top, f".Trash-{uid}"), top


def _ready(trash, path, top):
    """Make the Trash if this filesystem can hold it. False when a rename into it could not work."""
    near = trash
    while not os.path.lexists(near):
        near = os.path.dirname(near)
    if os.stat(near).st_dev != os.lstat(path).st_dev:
        return False
    os.makedirs(os.path.dirname(trash), exist_ok=True)
    for folder in (trash, trash + "/files", trash + "/info"):
        try:
            os.mkdir(folder, 0o700)
        except FileExistsError:
            pass
    info = os.lstat(trash)
    return top is None or stat.S_ISDIR(info.st_mode) and info.st_uid == os.getuid()


def note(there):
    """The .trashinfo beside a trashed item."""
    files, name = os.path.split(there)
    return os.path.join(os.path.dirname(files), "info", name + ".trashinfo")


def _describe(there, path, top):
    raw = f"[Trash Info]\nPath={quote(os.fsencode(os.path.relpath(path, top) if top else path))}\nDeletionDate={time.strftime('%Y-%m-%dT%H:%M:%S')}\n"
    with open(note(there), "x") as f:       # The exclusive create reserves the name.
        f.write(raw)
        f.flush()
        os.fsync(f.fileno())                # A power cut must not leave a moved folder without its old path.


def send(path, before=lambda there: None):
    """Move a folder to the Trash and return where it is now. `before` hears that place first, so a caller that is killed can find it again."""
    why = "the Trash is on another disk"
    for trash, top in _trashes(path):
        try:
            if not _ready(trash, path, top):
                continue
        except OSError as e:
            why = f"{trash}: {e.strerror}"
            continue
        for n in count(1):
            there = os.path.join(trash, "files", os.path.basename(path) + (f".{n}" if n > 1 else ""))
            try:
                before(there)
                _describe(there, path, top)
            except FileExistsError:
                continue
            except OSError as e:
                forget(there, path)
                why = f"{trash}: {e.strerror}"
                break
            try:
                rename_new(path, there)
                return there
            except FileExistsError:         # Somebody's folder without a note.
                forget(there, path, taken=True)
            except OSError as e:
                forget(there, path)
                if e.errno == errno.EXDEV:
                    break
                hint = {errno.EACCES: f"Make it writable with: chmod u+w {path}", errno.ENOSPC: "Free some disk space and try again"}.get(
                    e.errno, f"Move {path} yourself with your file manager")
                raise ValueError(f"Nothing was moved ({e.strerror}). {hint}") from e
    raise ValueError(f"Nothing was moved: {why}. kirX only moves a folder in one step. Move {path} yourself with your file manager")


def about(there, path):
    """Does the note in the Trash name this path?"""
    try:
        said = os.fsdecode(unquote_to_bytes(re.search(r"^Path=(.*)$", Path(note(there)).read_text(), re.M)[1]))
    except (OSError, ValueError, TypeError):
        return False
    return said == path or path.endswith("/" + said)


def forget(there, path, *, taken=False):
    """Drop our own note once its folder has left (or never reached) the Trash. Never the folder, never a note about something else."""
    mine, gone = note(there), not os.path.lexists(there)
    if (taken or gone) and about(there, path) or gone and os.path.exists(mine) and not os.path.getsize(mine):      # Empty: killed before the first word.
        os.unlink(mine)
