"""Request an independent repaint of a private window, without changing input."""
import json
import time

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import mark_os_window_dirty, wakeup_main_loop
    tm = boss.active_tab.tab_manager_ref()
    if args[1:] in ([], ["arm"], ["static"]):
        mark_os_window_dirty(tm.os_window_id)
        wakeup_main_loop()
    if args[1:] == ["arm"]:
        import kittymux_motion as motion
        tm.motion_events = []
        if not getattr(motion.fire, "instrumented", False):
            fire = motion.fire

            def record(manager, kind):
                started = fire(manager, kind)
                if started and manager is tm and len(tm.motion_events) < 32:
                    tm.motion_events.append((kind, time.monotonic()))
                return started

            record.instrumented = True
            motion.fire = record
    if args[1:] == ["static"]:
        return json.dumps(getattr(tm, "motion_events", []))
    if args[1:] == ["agent"]:
        import kittymux_scan
        tab = next(t for t in tm if t is not tm.active_tab)
        kittymux_scan._announce(tab.active_window, "question", "codex", "screen", "Continue?")
    if args[1:] == ["search"]:
        import kittymux_pxbar
        band = next(h for h in kittymux_pxbar._S.windows[tm.os_window_id]["hits"] if h.project == "search")
        return f"{(band.x0+band.x1)//2} {(band.y0+band.y1)//2}"
    if args[1:] == ["count"]:
        import kittymux_motion as motion
        if not hasattr(tm, "motion_count"):
            previous = motion.fire
            tm.motion_count = 0

            def counted(manager, kind):
                ok = previous(manager, kind)
                if ok and kind == "focus":
                    manager.motion_count += 1
                return ok

            motion.fire = counted
        return str(tm.motion_count)
