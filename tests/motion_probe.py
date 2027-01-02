"""Inside the private kitty of smoke_motion.sh: a repaint nobody asked for, an agent's news, and what motion holds."""
import json
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import mark_os_window_dirty, wakeup_main_loop
    import kittymux_motion as motion
    import kittymux_pxbar as px
    tm = boss.active_tab.tab_manager_ref()
    osw, what = tm.os_window_id, args[1]
    if what == "repaint":
        mark_os_window_dirty(osw)
        wakeup_main_loop()
    elif what == "news":                            # news KIND TAB PANE: through the scanner, as an agent's own report
        from kittymux_scan import _announce
        window = tm.tabs[int(args[3])].windows.all_windows[int(args[4])]
        return _announce(window, args[2], "codex", "agent", f"{args[2]} {args[5]}", tag="psp")
    elif what == "act":
        band = next(h for h in px._S.windows[osw]["hits"] if h.project == args[2])
        return f"{(band.x0 + band.x1) // 2} {(band.y0 + band.y1) // 2}"
    elif what == "state":
        hits = px._S.windows[osw]["hits"]
        state = motion._RT.windows.get(osw)
        return json.dumps(dict(
            rows=[[h.tab_id, h.y0, h.y1] for h in hits if h.kind == "tab"], right=px._S.windows[osw]["right"],
            active=boss.active_window.id,
            timer=motion._RT.timer, moving=bool(state and state.track), ready=bool(getattr(boss.active_window, "_kirx_layer", None) and
                                                                                 getattr(boss.active_window._kirx_layer, "complete", False)),
            spaces=list(boss.active_window.geometry.spaces), layout=tm.active_tab.current_layout.name,
            errors=getattr(sys.modules.get("kitty.shaders.slang"), "load_shader_programs").custom_shader_errors))
