"""Read a private kitty's horizontal tab geometry and time the installed update path."""
import json
import sys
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
    if "start" in args:
        update, publish = bar.update, boss.set_background_image
        counts = {"updates": 0, "pictures": 0, "sources": {}}

        def counted_update(*a, **kw):
            counts["updates"] += 1
            # Only function names and the scanner's age flag. Never log arguments.
            caller = sys._getframe(1)
            source = caller.f_code.co_name
            while caller:
                if caller.f_code.co_name == "scan_all":
                    source = "scan_age" if caller.f_locals.get("age_due") else "scan"
                    break
                caller = caller.f_back
            sources = counts["sources"]
            sources[source] = sources.get(source, 0) + 1
            return update(*a, **kw)

        def counted_publish(*a, **kw):
            counts["pictures"] += 1
            return publish(*a, **kw)

        bar.update, boss.set_background_image = counted_update, counted_publish
        bar._sample = counts, time.monotonic(), time.process_time(), time.thread_time()
        return
    if "stop" in args:
        counts, t, cpu, main = bar._sample
        elapsed = time.monotonic() - t
        counts.update(seconds=round(elapsed, 2), cpu=round(100 * (time.process_time() - cpu) / elapsed, 2),
                      main_cpu=round(100 * (time.thread_time() - main) / elapsed, 2),
                      drawn=bool(getattr(bar, "_kirx_strip", None)))
        del bar.update, boss.set_background_image, bar._sample
        return json.dumps(counts)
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
    sig = getattr(bar, "_kirx_signature", None)
    info["ask"] = bool(sig and any(r.ask for r in sig[0]))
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
