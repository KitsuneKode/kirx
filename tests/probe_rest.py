"""Read only synthetic panes in bench_rest's isolated kitty."""
import ctypes
import json
import os
import sys
import time
from pathlib import Path

from kittens.tui.handler import result_handler


def tick(timer_id):
    pass


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    action = args[1]
    if action == "card":
        return "shown" if any(getattr(getattr(cb, "__self__", None), "place", None)
                              for w in boss.all_windows for cb in w.actions_on_removal) else "no"
    if action == "control":
        import kittymux_timers
        boss.rest_control = (bytearray(96 << 20), kittymux_timers.add(__name__, "tick", .04))
        return "ok"
    if action == "trim":
        libc = ctypes.CDLL(None)
        # Recreate 20 MiB of dirty holes for each measurement in the isolated test process.
        # Keep one small allocation between blocks so they cannot all fall off the heap top.
        import threading
        assert max(w.screen.historybuf.count for w in boss.all_windows) >= 49000
        samples = []

        def exercise():
            for _ in range(20):
                blocks = [(bytearray(65536), bytearray(4096)) for _ in range(320)]
                pins = [pair[1] for pair in blocks]
                del blocks
                start = time.perf_counter_ns()
                libc.malloc_trim(0)
                samples.append(round((time.perf_counter_ns() - start) / 1e6, 3))
                del pins
        worker = threading.Thread(target=exercise)
        worker.start()
        worker.join()
        return json.dumps(samples)
    import kittymux_pxbar as px
    import kittymux_scan as scan
    if action == "watch":
        publish = px.publish
        log = Path(os.environ["KITTYMUX_STATE"]) / "images"

        def record(*a, **kw):
            changed = publish(*a, **kw)
            if changed:
                sig = next(iter(px._S.windows.values()))["sig"]
                with log.open("a") as stream:
                    print(json.dumps([time.monotonic_ns(), [r.state for g in sig[0] for r in g.rows],
                                      [p[3] for p in sig[-1][2]] if sig[-1] else []]), file=stream)
            return changed
        px.publish = record
        return "ok"
    rt = sys.modules.get("_kittymux_rest_rt")
    gl = ctypes.CDLL("libGL.so.1")
    gl.glGetString.restype = ctypes.c_char_p
    return json.dumps(dict(gpu=(gl.glGetString(0x1F01) or b"?").decode(), interval=scan._RT.interval, pictures=len(px._S.windows),
                           cards=any(w.get("cards") for w in px._S.windows.values()),
                           supported=getattr(rt, "supported", None), io=bool(getattr(rt, "io", None)), trims=getattr(rt, "count", 0), cpu_ms=getattr(rt, "cpu_ms", 0)))
