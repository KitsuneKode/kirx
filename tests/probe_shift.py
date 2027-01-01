"""A kitten for shift.py: where everything the user can click is, and bytes for a pane as if its program had printed them.

where                 rows, headers and cells of the active OS window, as JSON
say WINDOW HEX        print HEX in that pane, as its program would
toggle                the sidebar's width button
paint                 draw the window again, unchanged
"""
import json
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    if args[1] == "say":
        child = boss.window_id_map[int(args[2])].child
        fd = os.open(f"/proc/{child.pid}/fd/0", os.O_WRONLY | os.O_NOCTTY)
        os.write(fd, bytes.fromhex(args[3]))
        os.close(fd)
        return None
    tm = boss.active_tab_manager
    if args[1] == "toggle":
        import kittymux_barsize

        return kittymux_barsize._toggle_collapsed(tm)
    if args[1] == "paint":
        from kitty.fast_data_types import mark_os_window_dirty

        return mark_os_window_dirty(tm.os_window_id)
    w = sys.modules["_kittymux_pxbar_rt"].windows.get(tm.os_window_id) or {"hits": (), "cards": {}, "right": 0}
    rows = {(f"tab {h.tab_id}" if h.kind == "tab" else f"{h.kind} {h.project}".strip()): (h.x0, h.y0, h.x1, h.y1) for h in w["hits"]}
    cells = {f"pane {p.id}": (p.geometry.left, p.geometry.top, p.geometry.right, p.geometry.bottom) for p in tm.active_tab or ()}
    headers = {f"header {k}": v for k, v in (w.get("cards") or {}).items()}
    return json.dumps({"right": w["right"], "rows": rows, "cells": cells, "headers": headers})
