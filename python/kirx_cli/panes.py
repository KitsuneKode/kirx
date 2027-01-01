import os
import subprocess
import sys
import time

from . import HOME_DIR
from .sockets import _focused_socket, _no_socket, _own_kitty_socket, _run


def focus_cmd(argv: list[str]) -> int:
    """`kirx focus back|forward|reopen` — Back / Forward through the panes you were in, and Reopen Closed Pane, in the kitty this runs inside
    (the keys run the same kitten directly: ctrl+alt+shift+comma / period / backspace)."""
    if len(argv) != 1 or argv[0] not in ("back", "forward", "reopen"):
        print("usage: kirx focus back|forward|reopen", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if sock is None:
        return _no_socket("focus")
    kit = os.path.join(HOME_DIR, "python", "focus-kit.py")
    return 0 if _run(["kitty", "@", "--to", sock, "action", "kitten", kit, argv[0]], 6)[0] == 0 else 1


def float_cmd(argv: list[str]) -> int:
    """`kirx float toggle|new|minimize|show WINDOW_ID` — floating panes in the kitty this runs inside (see kittymux_float)."""
    ok = (len(argv) == 1 and argv[0] in ("toggle", "new", "minimize")) or (len(argv) == 2 and argv[0] == "show" and argv[1].isdigit())
    from kittymux_drawer import KINDS
    if not ok and not (len(argv) == 2 and argv[0] == "drawer" and argv[1] in KINDS):
        print("usage: kirx float toggle|new|minimize|show WINDOW_ID|drawer right|bottom|lazygit", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if sock is None:
        return _no_socket("float")
    kit = os.path.join(HOME_DIR, "python", "float-kit.py")
    match = ["--match", f"id:{os.environ['KITTY_WINDOW_ID']}"] if os.environ.get("KITTY_WINDOW_ID", "").isdigit() else []
    return 0 if _run(["kitty", "@", "--to", sock, "kitten", *match, kit, *argv], 6)[0] == 0 else 1


def join_cmd(argv: list[str]) -> int:
    """`kirx join [--to TAB] [--side right|below|left|above|auto] [--pane]` — move this tab's panes into another tab as splits, keeping their shape.
    Without --to it opens the picker over this pane (what ctrl+alt+shift+j does). Acts on the kitty it was started inside and on THIS pane's tab."""
    usage = "usage: kirx join [--to TAB_ID] [--side right|below|left|above|auto] [--pane]"
    args, it = [], iter(argv)
    for a in it:
        if a == "--to":
            v = next(it, "")
            if not v.isdigit():
                print(usage, file=sys.stderr)
                return 2
            args += ["--to", v]
        elif a == "--side":
            v = next(it, "")
            if v not in ("right", "below", "left", "above", "auto"):
                print(usage, file=sys.stderr)
                return 2
            args += ["--side", v]
        elif a == "--pane":
            args.append("--pane")
        else:
            print(usage, file=sys.stderr)
            return 2
    sock, win = _own_kitty_socket(), os.environ.get("KITTY_WINDOW_ID", "")
    if sock is None or not win.isdigit():
        print("kirx join: run it from a pane of the kitty whose tab you want to move "
              "(needs allow_remote_control socket-only and listen_on unix:${XDG_RUNTIME_DIR}/mykitty)", file=sys.stderr)
        return 1
    kit = os.path.join(HOME_DIR, "python", "join-kit.py")
    r = subprocess.run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{win}", kit, *args], stdin=subprocess.DEVNULL, check=False)
    return r.returncode


def screenshot(argv: list[str]) -> int:
    """`screenshot [--tab|--window] [FILE]`: kitty's own PNG of the OS window (tab bar included), the active tab, or the focused
    window. The file is private (0600): a screenshot of agent sessions can hold anything that was on screen."""
    scope = "os"
    rest = []
    for a in argv:
        if a in ("--tab", "--window"):
            scope = a[2:]
        elif a.startswith("-"):
            print("usage: kirx screenshot [--tab|--window] [FILE]", file=sys.stderr)
            return 2
        else:
            rest.append(a)
    sock = _focused_socket()
    if not sock:
        return _no_socket("screenshot")
    out = os.path.abspath(os.path.expanduser(rest[0])) if rest else os.path.join(
        os.environ.get("XDG_PICTURES_DIR") or os.path.expanduser("~/Pictures"), time.strftime("kittymux-%Y%m%d-%H%M%S.png"))
    os.makedirs(os.path.dirname(out), exist_ok=True)
    match = {"os": [], "tab": ["--match-tab", "state:focused"], "window": ["--match", "state:focused"]}[scope]
    rc, _ = _run(["kitten", "@", "--to", sock, "screenshot", *match, out], 15)
    if rc != 0 or not os.path.exists(out):
        print("kirx screenshot: kitty could not take it (needs kitty ≥ 0.49 and a visible window)", file=sys.stderr)
        return 1
    os.chmod(out, 0o600)
    print(out)
    return 0
