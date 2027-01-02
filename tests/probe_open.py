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
    rail = state["right"] < 130 * scale
    dx, dy = (state["right"] / 2 + 12 * scale, 9 * scale) if rail else (state["right"] - 17 * scale, 16 * scale)      # the middle of the cross
    tabs = [dict(id=h.tab_id, bottom=h.y1, row=[round(min(60 * scale, state["right"] / 2)), round(h.y0 + 14 * scale)], cross=[round(dx), round(h.y0 + dy)])
            for h in state["hits"] if h.kind == "tab"]
    menu = getattr(boss.active_window, "_kirx_small", None)
    info = {}
    if menu and menu.place:
        info = dict(labels=getattr(menu, "labels", ()), index=getattr(menu, "index", None), said=getattr(menu, "said", ()),
                    place=menu.place, hits=menu.hits, size=menu.size)
    headings = [round((h.y0 + h.y1)/2) for h in state["hits"] if h.kind == "group"]
    return json.dumps(dict(scale=scale, right=state["right"], tabs=tabs, headings=headings, menu=info,
                           cards=state.get("cards", {}), active=boss.active_window.id))
