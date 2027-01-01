import os
import subprocess
import sys

import kittymux_modal

from . import HOME_DIR
from .sockets import _ls, _no_socket, _own_kitty_socket, _run


def peek_cmd(argv: list[str]) -> int:
    """`kirx peek [TAB_ID]`: what you can do with one tab (what a right-click on it opens); without a tab, the activity page."""
    if argv in ([], ["--waiting"]):
        return modal_cmd(["activity"])
    if len(argv) != 1 or not argv[0].isdigit():
        print("usage: kirx peek [TAB_ID]", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if sock is None:
        return _no_socket("peek")
    data = _ls(sock) or []
    if not any(t.get("id") == int(argv[0]) for o in data for t in o.get("tabs", [])):
        print(f"kirx peek: no tab {argv[0]} in this kitty (see `kitty @ ls`)", file=sys.stderr)
        return 1
    win = _pane_to_cover(sock)
    return _modal_launch(sock, "tab", int(win), (argv[0],)) if win.isdigit() else 1


def _pane_to_cover(sock: str) -> str:
    """The pane an overlay should open over: $KITTY_WINDOW_ID when it is a real pane of that kitty (a shell), else the focused pane (a key-bound background command gets the id
    of its own hidden window, which is no pane of any tab)."""
    panes = [w for o in (_ls(sock) or []) for t in o.get("tabs", []) for w in t.get("windows", [])]
    mine = os.environ.get("KITTY_WINDOW_ID", "")
    return mine if mine.isdigit() and any(w.get("id") == int(mine) for w in panes) else next((str(w["id"]) for w in panes if w.get("is_focused")), "")


def _tab_windows_for(sock: str, window_id: int) -> list | None:
    data = _ls(sock) or []
    for o in data:
        for tab in o.get("tabs", []) or []:
            wins = tab.get("windows") or []
            if any(isinstance(w, dict) and w.get("id") == window_id for w in wins):
                dock_ids = {wid for g in (tab.get("groups") or []) if isinstance(g, dict) and g.get("is_dock")
                            for wid in (g.get("windows") or [])}
                parents = {wid: g["windows"][0] for g in tab.get("groups") or [] if isinstance(g, dict)
                           for wid in (g.get("windows") or [])[1:]}
                return [dict(w, is_dock=True) if w.get("id") in dock_ids else
                        dict(w, overlay_parent=parents[w["id"]], is_overlay=True) if w.get("id") in parents else w
                        for w in wins if isinstance(w, dict)]
    return None


def _modal_launch(sock: str, kind: str, window_id: int, args=()) -> int:
    """Open, replace or close the card in the tab that contains `window_id` (python/modal-kit.py)."""
    wins = _tab_windows_for(sock, window_id)
    if not wins:
        print(f"kirx {kind}: that pane is gone", file=sys.stderr)
        return 1
    origin = kittymux_modal.origin_pane_id(wins, window_id)
    if origin is None:
        print(f"kirx {kind}: no pane in this tab to open from", file=sys.stderr)
        return 1
    kit = os.path.join(HOME_DIR, "python", "modal-kit.py")
    return subprocess.run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{origin}", kit, kind, *args], stdin=subprocess.DEVNULL, check=False).returncode


def modal_cmd(argv: list[str]) -> int:
    """`kirx modal KIND` — one overlay per tab, hosted on the largest pane; `palette` is what ctrl+alt+shift+space opens."""
    if argv == ["features"]:
        argv = ["settings"]
    if len(argv) != 1 or argv[0] not in kittymux_modal.PAGES:
        print("usage: kirx modal " + "|".join(kittymux_modal.PAGES), file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if sock is None:
        return _no_socket("modal")
    win = _pane_to_cover(sock)
    if not win.isdigit():
        print("kirx modal: no focused pane in this kitty", file=sys.stderr)
        return 1
    return _modal_launch(sock, argv[0], int(win))


def palette_cmd(argv: list[str]) -> int:
    """`kirx palette` — the command palette over this pane (what ctrl+alt+shift+space opens): type to find a tab, an agent that needs you, a conversation to
    reopen, a new agent or a fixed action; ⏎ does it. It acts on the kitty it was started inside."""
    if argv in (["--help"], ["-h"], ["help"]):
        print("usage: kirx palette   (ctrl+alt+shift+space)\nSearch tabs, agents, sessions and actions. Choose Settings to change switches.")
        return 0
    if argv:
        print("usage: kirx palette", file=sys.stderr)
        return 2
    return modal_cmd(["palette"])


def find_cmd(argv: list[str]) -> int:
    if argv:
        print("usage: kirx find", file=sys.stderr)
        return 2
    sock = _own_kitty_socket()
    if not sock:
        return _no_socket("find")
    wid = _pane_to_cover(sock)
    if not wid.isdigit():
        return 1
    kit = os.path.join(HOME_DIR, "python", "find-kit.py")
    return _run(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{wid}", kit], 4)[0]
