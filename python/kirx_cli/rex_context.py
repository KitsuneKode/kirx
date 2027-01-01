import json
import os

import kittymux_rexclient

from .sockets import _run


def _rex_pane_ctx(sock: str, pane: str = "") -> dict[str, str]:
    pane = pane or os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not pane.isascii() or not pane.isdecimal():
        return {"session_id": "", "window_id": "", "block_id": "", "server": ""}
    rc, raw = _run(["kitty", "@", "--to", sock, "ls"], 4)
    if rc != 0 or not raw:
        return {"session_id": "", "window_id": "", "block_id": "", "server": ""}
    try:
        return kittymux_rexclient.current_pane_rex_context(json.loads(raw), int(pane))
    except ValueError:
        return {"session_id": "", "window_id": "", "block_id": "", "server": ""}
