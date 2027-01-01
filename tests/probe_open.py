"""Where a tab's row and its close cross are, for tests/open_times.py."""
import json
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    px = sys.modules["_kittymux_pxbar_rt"]
    tm = boss.active_tab_manager
    state = px.windows[tm.os_window_id]
    scale = state["sig"][4]
    tabs = [dict(id=h.tab_id, bottom=h.y1, row=[round(min(60 * scale, state["right"] / 2)), round(h.y0 + 14 * scale)], cross=[round(state["right"] - 17 * scale), round(h.y0 + 16 * scale)])
            for h in state["hits"] if h.kind == "tab"]
    return json.dumps(dict(scale=scale, right=state["right"], tabs=tabs))
