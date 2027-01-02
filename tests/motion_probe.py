"""Inside the private kitty of smoke_motion.sh: a repaint nobody asked for, a button's place, and what motion holds."""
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
    elif what == "act":
        band = next(h for h in px._S.windows[osw]["hits"] if h.project == args[2])
        return f"{(band.x0 + band.x1) // 2} {(band.y0 + band.y1) // 2}"
    elif what == "state":
        hits = px._S.windows[osw]["hits"]
        state = motion._RT.windows.get(osw)
        return json.dumps(dict(
            rows=[[h.tab_id, h.y0, h.y1, px._S.windows[osw]["rows"][h.tab_id].state] for h in hits if h.kind == "tab"], right=px._S.windows[osw]["right"],
            active=boss.active_window.id,
            timer=motion._RT.timer, moving=bool(state and state.track), ready=bool(getattr(boss.active_window, "_kirx_layer", None) and
                                                                                 getattr(boss.active_window._kirx_layer, "complete", False)),
            spaces=list(boss.active_window.geometry.spaces), layout=tm.active_tab.current_layout.name,
            errors=getattr(sys.modules.get("kitty.shaders.slang"), "load_shader_programs").custom_shader_errors))
