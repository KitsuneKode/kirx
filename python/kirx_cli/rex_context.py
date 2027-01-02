import json
import os

import kittymux_rexclient

from .sockets import _run


class PaneUnknown(OSError):
    """kitty did not say what this pane is. Guessing "not a Rex pane" would act on this computer instead."""
    def __init__(self):
        super().__init__("could not read this pane from kitty. Try again.")


def _rex_pane_ctx(sock: str, pane: str = "") -> dict[str, str]:
    pane = pane or os.environ.get("KITTY_WINDOW_ID", "")
    if not sock or not pane.isascii() or not pane.isdecimal():
        return {"session_id": "", "window_id": "", "block_id": "", "server": ""}
    rc, raw = _run(["kitty", "@", "--to", sock, "ls"], 4)
    if rc != 0 or not raw:
        raise PaneUnknown
    try:
        return kittymux_rexclient.current_pane_rex_context(json.loads(raw), int(pane))
    except ValueError:
        raise PaneUnknown from None
