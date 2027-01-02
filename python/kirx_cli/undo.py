import json
import os
import sys
import time

import kittymux_switches
import kittymux_undo

from . import HOME_DIR
from .common import BAD, OK, c
from .sockets import _no_socket, _own_kitty_socket, _run, _socket_pid

KIT = os.path.join(HOME_DIR, "python", "focus-kit.py")


def kept(sock) -> list[dict]:
    pid = str(_socket_pid(sock) or os.environ.get("KITTY_PID", ""))          # a socket of your own may have no number in its name
    return kittymux_undo.load(kittymux_switches.state_dir(), int(pid)) if pid.isdigit() else []


def bring_back(sock, number: int) -> bool:
    """Only the request that restored this entry may report success. Expiry also removes it from the list."""
    status, reply = _run(["kitty", "@", "--to", sock, "kitten", KIT, "undo", str(number)], 6)
    return status == 0 and reply.strip() == str(number)


def panes(sock) -> list[dict] | None:
    """The panes a closed tab or pane still keeps running, as `kitty @ ls` gives the others. None when kitty did not say."""
    status, reply = _run(["kitty", "@", "--to", sock, "kitten", KIT, "kept"], 6)
    try:
        found = json.loads(reply) if status == 0 else None
    except ValueError:
        return None
    return found if isinstance(found, list) else None


def end(sock, window: int, pid: int) -> bool:
    """End that pane now, as it would end when its time is up."""
    status, reply = _run(["kitty", "@", "--to", sock, "kitten", KIT, "end", str(window), str(pid)], 6)
    return status == 0 and reply.strip() == str(window)


def undo_cmd(argv: list[str]) -> int:
    """`kirx undo [list | ID]`: bring back the tab or pane you just closed, still running. Without an ID the one closed last."""
    if len(argv) > 1 or (argv and argv[0] != "list" and not argv[0].isdecimal()):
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
    row = next((r for r in rows if not argv or str(r["id"]) == argv[0]), None)
    if row is None:
        print(f"{BAD} {'nothing closed is still running' if not argv else argv[0] + ' is not in the list. See: kirx undo list'}", file=sys.stderr)
        return 1
    if not bring_back(sock, row["id"]):
        print(f"{BAD} {row['name']} did not come back", file=sys.stderr)
        return 1
    print(f"{OK} {row['name']} is back")
    return 0
