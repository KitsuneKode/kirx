"""Bounded JSON boundary reads. Existing file formats and unknown keys stay compatible."""
import json
import os
import stat


def open_state(path):
    """Only open regular files. A symlink or FIFO in the state directory is not a snapshot."""
    fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
    stream = os.fdopen(fd, "rb")
    if not stat.S_ISREG(os.fstat(fd).st_mode):
        stream.close()
        raise OSError("Expected a regular state file")
    return stream


def read_json(path, default=None, limit=2 * 1024 * 1024, root=dict):
    try:
        with open_state(path) as f:
            raw = f.read(limit + 1)
        if len(raw) > limit:
            return default
        obj = json.loads(raw)
        return obj if isinstance(obj, root) else default
    except (OSError, ValueError, TypeError, RecursionError):
        return default

def read_text(path, limit):
    """The file's text, or None when it cannot be read or holds more than `limit` bytes."""
    try:
        with open_state(path) as f:
            raw = f.read(limit + 1)
    except OSError:
        return None
    return raw.decode('utf-8', 'replace') if len(raw) <= limit else None

def positive_id(value):
    return isinstance(value, int) and (not isinstance(value, bool)) and (value > 0)
