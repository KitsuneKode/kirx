"""Capture the published map and kitty's live cells independently."""

import json
import sys
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import viewport_for_window
    from kitty.shaders.slang import load_shader_programs

    if args[1:] == ["preview-active"]:
        tm = boss.active_tab_manager
        tm._kirx_drop = ("pane", tm.active_window.id, 5, None)
        tm.mark_tab_bar_dirty()
        return ""
    if args[1:2] == ["minimise"]:
        import kittymux_float
        return kittymux_float.minimise(boss, boss.window_id_map[int(args[2])])
    if args[1:] == ["fail-shader"]:
        from kitty.fast_data_types import get_options

        get_options().custom_shaders = ("kirx-nonexistent-test-pipeline",)
        load_shader_programs.recompile_if_needed()
    if args[1:] == ["close-state"]:
        import kittymux_closeguard as guard
        return json.dumps({w.id: [guard.asking(w.id), guard.text() if guard.asking(w.id) else ""]
                           for w in boss.active_tab})
    if args[1:2] == ["file-drop"]:
        x, y = map(int, args[2:4])
        boss.on_drop(boss.active_tab.os_window_id, {"text/uri-list": b"file:///tmp/one%20two.txt"}, False, x, y)
        return ""
    rt = sys.modules["_kittymux_pxbar_rt"]
    data = []
    for osw, tm in boss.os_window_map.items():
        state = rt.windows.get(osw, {})
        cards = state.get("cards", {})
        cells = {g.windows[0].id: list(g.geometry[:4]) for g in tm.active_tab.windows.iter_visible_groups()}
        data.append(
            dict(
                pills=dict(state.get("pills", ())),
                hidden_drawer=bool(getattr(tm.active_window, "_kirx_parked", None)),
                cards=cards, active=tm.active_window.id, drop=getattr(tm, "_kirx_drop", None),
                restored={row.restore: row.state for group in state.get("sig", ((),))[0]
                          for row in group.rows if row.restore},
                text_hits=getattr(tm, "_kirx_text_hits", {}),
                bar_top=getattr(getattr(tm.tab_bar, "window_geometry", None), "top", 0),
                row_height=getattr(tm.tab_bar, "cell_height", 0),
                internal_focus={w.id: w.is_focused for w in tm.active_tab},
                menu_ready=bool(getattr(getattr(boss.mouse_handler, "__self__", None), "place", None)),
                notice=getattr(tm.active_window, "_kirx_notice", ""),
                bands=[(h.kind, h.tab_id, h.y0, h.y1) for h in state.get("hits", ())],
                left=viewport_for_window(osw)[0].left,
                shown=state.get("shown"), total=state.get("total"),
                cells=cells,
                size=viewport_for_window(osw)[2:4],
                cell=viewport_for_window(osw)[4:6],
                errors=load_shader_programs.custom_shader_errors,
                ms=rt.last_ms,
            )
        )
    return json.dumps(data)
