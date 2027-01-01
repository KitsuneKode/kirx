"""Read a private kitty's horizontal tab geometry and time the installed update path."""
import json
from statistics import median
import time

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import viewport_for_window
    tm = boss.active_tab_manager
    bar = tm.tab_bar
    strip = getattr(bar, "_kirx_strip", None)
    if strip is None:
        return "null"
    if "remember" in args:
        bar._probe_frame = strip
    info = strip._asdict()
    info.update(active=tm.active_tab.id, same_frame=strip is getattr(bar, "_probe_frame", None), order=[t.id for t in tm],
                grid=viewport_for_window(tm.os_window_id)[0],
                rename=bool(getattr(tm.active_tab, "renaming_in_window", 0)))
    info["panes"] = [len(list(t)) for t in tm]
    header = getattr(tm.active_tab.active_window, "_title_bar_screen", None)
    if header:
        g = header.geometry
        info["pane"] = ((g.left + g.right) // 2, (g.top + g.bottom) // 2)
    if "bench" in args:
        for name in ("cached", "publish"):
            samples = []
            for _ in range(21):
                if name == "publish":
                    bar._kirx_signature = None
                before = bar._kirx_strip
                start, cpu = time.perf_counter_ns(), time.thread_time_ns()
                tm.update_tab_bar_data()
                samples.append(((time.perf_counter_ns() - start) / 1e6, (time.thread_time_ns() - cpu) / 1e6))
                assert (bar._kirx_strip is before) == (name == "cached")
                assert strip == bar._kirx_strip
            info[name] = [round(median(t), 3) for t in zip(*samples)]
    return json.dumps(info)
