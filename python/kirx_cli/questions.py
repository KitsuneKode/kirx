"""Script requests are tied to the caller's own kitty and exact pane."""
import json
import os
from pathlib import Path
import sys
import tempfile
import time

from . import HOME_DIR
from .common import STATE
from .sockets import _ls, _own_kitty_socket, _run

CANCEL, TIMEOUT, NO_KITTY = 130, 124, 4


def ask_card(sock, wid, request, timeout=30):
    Path(STATE).mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(dir=STATE, prefix="question-") as tmp:
        folder = Path(tmp)
        until = time.monotonic() + timeout
        (folder / "request").write_text(json.dumps(dict(request, until=until), ensure_ascii=False))
        kit = os.path.join(HOME_DIR, "python", "palette-kit.py")
        rc, _ = _run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{wid}",
                      kit, "--origin", str(wid), "--dialog", folder.name], 5)
        if rc:
            return NO_KITTY, None
        while time.monotonic() < until:
            if (folder / "answer").exists():
                value = json.loads((folder / "answer").read_text())
                return (CANCEL if value is None else 0), value
            time.sleep(0.025)
    return TIMEOUT, None


def question(cmd, args):
    try:
        timeout = 30
        if "--timeout" in args:
            i = args.index("--timeout")
            timeout = float(args[i + 1])
            del args[i:i + 2]
        if not 0 < timeout <= 3600:
            raise ValueError
        if cmd == "ask":
            if len(args) != 1 or not args[0].isprintable() or not 0 < len(args[0]) <= 160:
                raise ValueError
            request = dict(kind=cmd, title=args[0])
        else:
            if sys.stdin.isatty():
                raise ValueError
            raw = sys.stdin.buffer.read(65537)
            choices = raw.decode().splitlines()
            if args or len(raw) > 65536 or not 0 < len(choices) <= 1000 or any(
                    not s.strip() or len(s) > 160 or not s.isprintable() for s in choices):
                raise ValueError
            request = dict(kind=cmd, choices=choices)
    except (IndexError, ValueError):
        print('usage: kirx ask "Question" [--timeout SECONDS] or pipe one choice per line to kirx pick [--timeout SECONDS]', file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    wid = os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not wid.isdecimal() or not any(str(w["id"]) == wid for o in _ls(sock) or []
                                                for t in o["tabs"] for w in t["windows"]):
        return NO_KITTY
    try:
        code, answer = ask_card(sock, wid, request, timeout)
    except OSError:
        print("kirx: check permissions on the state folder", file=sys.stderr)
        return 1
    if code == 0:
        print(answer if cmd == "ask" else choices[answer])
    return code
