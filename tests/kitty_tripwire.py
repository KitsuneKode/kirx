"""Compare pane counts for kitties that survived a rig. Only the read-only ls command goes to other sockets."""
import json
import os
from pathlib import Path
import stat
import subprocess
import sys


def identity(path, info):
    """The standard socket ends in its kitty PID. Include start ticks so PID reuse is a new process."""
    suffix = path.name.rsplit("-", 1)[-1]
    if suffix.isascii() and suffix.isdigit():
        try:
            start = Path(f"/proc/{int(suffix)}/stat").read_text().rsplit(")", 1)[1].split()[19]
            return f"{suffix}:{start}"
        except (OSError, IndexError, ValueError):
            pass
    return f"{suffix if suffix.isdigit() else '?'}:socket:{info.st_dev}:{info.st_ino}"


def snapshot(own):
    result = {}
    for root in {Path("/tmp"), Path(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent")}:
        for path in root.glob("mykitty-*"):
            try:
                info = path.stat()
                if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
                    continue
                if own and os.path.exists(own) and os.path.samefile(path, own):
                    continue
                key = identity(path, info)
                if key in result:
                    continue  # legacy symlink to a socket already counted
                data = subprocess.check_output(["kitty", "@", "--to", f"unix:{path}", "ls"],
                                               timeout=4, stderr=subprocess.DEVNULL)
                count = sum(len(t["windows"]) for window in json.loads(data) for t in window["tabs"])
                if identity(path, path.stat()) == key:
                    result[key] = [str(path), count]
            except (OSError, subprocess.SubprocessError, ValueError, KeyError, TypeError):
                continue  # a socket that disappeared during the sample
    return result


def changes(before, after):
    return [f"{after[key][0]!r} pid {key.split(':')[0]} panes {before[key][1]} -> {after[key][1]}"
            for key in sorted(before.keys() & after.keys()) if before[key][1] != after[key][1]]


def check(before, after):
    for key in sorted(before.keys() ^ after.keys()):
        started = key in after
        path, count = (after if started else before)[key]
        pid, start = key.split(":", 1)
        if not started and start.isdigit():
            try:
                same = Path(f"/proc/{pid}/stat").read_text().rsplit(")", 1)[1].split()[19] == start
            except (OSError, IndexError):
                same = False
            if same:
                print(f"FAIL: {path!r} pid {pid} still running but no count available", file=sys.stderr)
                return False
        print(f"note: {path!r} pid {pid} {'appeared' if started else 'ended'} ({count} panes)", file=sys.stderr)
    errors = changes(before, after)
    for error in errors:
        print(f"FAIL: {error}", file=sys.stderr)
    return not errors


if __name__ == "__main__":
    current = snapshot(sys.argv[1].removeprefix("unix:"))
    if len(sys.argv) == 2:
        print(json.dumps(current))
    else:
        sys.exit(0 if check(json.loads(sys.argv[2]), current) else 1)
