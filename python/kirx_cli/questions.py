"""Script requests are tied to the caller's own kitty and exact pane."""
import os
import select
import sys
import time

import kittymux_channel
from . import HOME_DIR
from .common import STATE
from .sockets import _ls, _own_kitty_socket, _run

CANCEL, TIMEOUT, NO_KITTY = 130, 124, 4
OPEN_S = 10                       # for kitty to open the card or the window, on a busy machine
MAX_INPUT = 65536


def ask_card(sock, wid, request, timeout=30):
    """(exit code, answer). `timeout` None: as long as the card is open. The card closes by itself when this command ends."""
    until = None if timeout is None else time.monotonic() + timeout
    with kittymux_channel.Door(STATE, "question") as door:
        rc, _ = _run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{wid}",
                      os.path.join(HOME_DIR, "python", "modal-kit.py"), "--dialog", door.name], 5)
        opened = time.monotonic() + OPEN_S
        link = None if rc else door.accept(opened if until is None else min(opened, until))
        if link is None:
            return TIMEOUT if until is not None and time.monotonic() >= until else NO_KITTY, None
        with link:
            try:
                link.send(request, until)
                value = link.recv(until)
            except TimeoutError:
                return TIMEOUT, None
            except (EOFError, OSError):
                return CANCEL, None
    return (CANCEL if value is None else 0), value


def _read(until):
    """Everything piped in. The time limit counts here too: a pipe that never closes must not hold the script."""
    fd, raw = sys.stdin.fileno(), b""
    while len(raw) <= MAX_INPUT:
        left = until - time.monotonic()
        if left <= 0 or not select.select([fd], [], [], left)[0]:
            raise TimeoutError
        block = os.read(fd, MAX_INPUT + 1 - len(raw))
        if not block:
            break
        raw += block
    return raw


def question(cmd, args):
    try:
        timeout = 30
        if "--timeout" in args:
            i = args.index("--timeout")
            timeout = float(args[i + 1])
            args = args[:i] + args[i + 2:]
        if not 0 < timeout <= 3600 or len(args) > 1:
            raise ValueError
        until = time.monotonic() + timeout
        title = args[0] if args else "Choose one" if cmd == "pick" else ""
        if not title.strip() or title.startswith("--") or not title.isprintable() or len(title) > 160:
            raise ValueError
        request = dict(kind=cmd, title=title)
        if cmd == "pick":
            if sys.stdin.isatty():
                raise ValueError
            raw = _read(until)
            choices = raw.decode().splitlines()
            if len(raw) > MAX_INPUT or not 0 < len(choices) <= 1000 or any(
                    not s.strip() or len(s) > 160 or not s.isprintable() for s in choices):
                raise ValueError
            request["choices"] = choices
    except TimeoutError:
        return TIMEOUT
    except (IndexError, ValueError):
        print('usage: kirx ask "Question" [--timeout SECONDS] or pipe one choice per line to kirx pick ["Title"] [--timeout SECONDS]', file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    wid = os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not wid.isdecimal() or not any(str(w["id"]) == wid for o in _ls(sock) or []
                                                for t in o["tabs"] for w in t["windows"]):
        return NO_KITTY
    try:
        code, answer = ask_card(sock, wid, request, max(.1, until - time.monotonic()))
    except KeyboardInterrupt:
        return CANCEL
    except OSError:
        print("kirx: check permissions on the state folder", file=sys.stderr)
        return 1
    if code == 0:
        print(answer if cmd == "ask" else choices[answer])
    return code
