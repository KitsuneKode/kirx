import os
import sys
import time

import kittymux_switches
import kittymux_undo

from . import HOME_DIR
from .common import BAD, OK, c
from .sockets import _no_socket, _own_kitty_socket, _run, _socket_pid


def kept(sock) -> list[dict]:
    pid = str(_socket_pid(sock) or os.environ.get("KITTY_PID", ""))          # a socket of your own may have no number in its name
    return kittymux_undo.load(kittymux_switches.state_dir(), int(pid)) if pid.isdigit() else []


def bring_back(sock, number: int) -> bool:
    """Ask that kitty for one, and look: it is out of the list when it came back."""
    kit = os.path.join(HOME_DIR, "python", "focus-kit.py")
    if _run(["kitty", "@", "--to", sock, "action", "kitten", kit, "undo", str(number)], 6)[0] != 0:
        return False
    until = time.monotonic() + 2
    while time.monotonic() < until:
        if not any(r["id"] == number for r in kept(sock)):
            return True
        time.sleep(.03)
    return False


def undo_cmd(argv: list[str]) -> int:
    """`kirx undo [list | ID]`: bring back the tab or pane you just closed, still running. Without an ID the one closed last."""
    if len(argv) > 1 or (argv and argv[0] != "list" and not argv[0].isdigit()):
        print("usage: kirx undo [list | ID]", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if sock is None:
        return _no_socket("undo")
    rows = kept(sock)
    if argv == ["list"]:
        for r in rows:
            left = f"{r['what']}, ends in {max(0, round(r['until'] - time.time()))} s"
            print(f"  {r['id']:<4} {r['name']:<30} {c('2', left)}")
        if not rows:
            print("Nothing closed is still running.")
        return 0
    row = next((r for r in rows if not argv or r["id"] == int(argv[0])), None)
    if row is None:
        print(f"{BAD} {'nothing closed is still running' if not argv else argv[0] + ' is not in the list. See: kirx undo list'}", file=sys.stderr)
        return 1
    if not bring_back(sock, row["id"]):
        print(f"{BAD} {row['name']} did not come back", file=sys.stderr)
        return 1
    print(f"{OK} {row['name']} is back")
    return 0
