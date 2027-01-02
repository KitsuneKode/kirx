"""For tests/undo_rig.py, inside kitty: `seconds N` makes the 30 second choice shorter, `state` says what is kept and how the tabs lie."""
import json
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import faulthandler
    faulthandler.enable()
    import kittymux_undo as U
    if args[1] == "saved":
        from kitty.session import default_save_as_session_opts
        opts = default_save_as_session_opts()
        opts.match = ""
        return json.dumps(any("undo-fixture" in line for line in boss.serialize_state_as_session(ser_opts=opts)))
    if args[1] == "seconds":
        U.SECONDS["30s"] = float(args[2])
        return ""
    import kittymux_pxbar as PX
    if args[1] == "anchor":
        return json.dumps(PX.row_box(1, int(args[2])))
    if args[1] == "ask":
        import kittymux_ask
        kittymux_ask.ask_close(boss, [int(args[2])], always=True)
    elif args[1] == "menu":
        import kittymux_tabmenu
        tm = boss.active_tab_manager
        kittymux_tabmenu.open_tab(boss, tm, tm.active_tab.id, 40, 90)
    elif args[1] == "compact":
        import kittymux_barsize
        kittymux_barsize._toggle_collapsed(boss.active_tab_manager)
    elif args[1] == "expire":
        for entry in U.kept():
            entry.until = 0
        U.expire(U._RT.timer)
    row = [[h.x1 // 2, (h.y0 + h.y1) // 2] for w in PX._S.windows.values() for h in w["hits"] if h.project == "undo"]
    keys = vars(boss.mappings).get("dispatch_possible_special_key")
    grabs = [layer.overlay.id for fn in (keys, boss.mouse_handler)
             if (layer := getattr(fn, "__self__", None)) and hasattr(layer, "overlay")]
    peek = sys.modules.get("_kittymux_peek_rt")
    return json.dumps({
        "peek": sum(s.layer is not None for s in peek.windows.values()) if peek else 0,
        "grabs": grabs, "ids": sorted(boss.window_id_map), "held": [w.id for e in U._RT.kept for w in e.windows],
        "cards": any(w.get("cards") for w in PX._S.windows.values()),
        "row": row, "drawn": bool(PX._S.windows),
        "kept": [[e.number, e.what, e.name, [w.id for w in e.windows]] for e in U.kept()], "ending": sum(e.ending for e in U._RT.kept), "timer": U._RT.timer is not None,
        "active": boss.active_window.id if boss.active_window else 0,
        "focused": [w.id for w in boss.window_id_map.values() if w.is_focused],
        "tabs": [[[w.id, *tuple(w.geometry)[:4]] for w in tab] for tm in boss.os_window_map.values() for tab in tm]})
