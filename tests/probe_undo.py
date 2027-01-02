"""For tests/undo_rig.py, inside kitty: `seconds N` makes the 30 second choice shorter, `state` says what is kept and how the tabs lie."""
import json

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import kittymux_undo as U
    if args[1] == "seconds":
        U.SECONDS["30s"] = float(args[2])
        return ""
    import kittymux_pxbar as PX
    row = [[h.x1 // 2, (h.y0 + h.y1) // 2] for w in PX._S.windows.values() for h in w["hits"] if h.project == "undo"]
    return json.dumps({
        "row": row, "drawn": bool(PX._S.windows),
        "kept": [[e.number, e.what, e.name, [w.id for w in e.windows]] for e in U.kept()], "ending": sum(e.ending for e in U._RT.kept), "timer": U._RT.timer is not None,
        "active": boss.active_window.id if boss.active_window else 0,
        "focused": [w.id for w in boss.window_id_map.values() if w.is_focused],
        "tabs": [[[w.id, *tuple(w.geometry)[:4]] for w in tab] for tm in boss.os_window_map.values() for tab in tm]})
