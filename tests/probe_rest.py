"""Read only synthetic panes in bench_rest's isolated kitty."""
import ctypes
import json
import os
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
        import subprocess
        # Put the dirty pages outside kitty. Counting just its own PID must fail this control.
        # Keeping the pipe open owns the process, even if the rig itself is interrupted.
        child = subprocess.Popen(["python3", "-c", "import sys; pages = bytearray(96 << 20); sys.stdin.read()"],
                                 stdin=subprocess.PIPE, start_new_session=True)
        boss.rest_control = (child, kittymux_timers.add(__name__, "tick", .04))
        return "ok"
    if action == "typing":
        # Leave ~192 MiB of dirty holes. A 4 KiB allocation bypasses the small
        # thread cache and needs the arena lock even on the keyboard path.
        from kitty.boss import Boss
        blocks = [(bytearray(8192), bytearray(1024)) for _ in range(24576)]
        boss.rest_pins = [pin for _, pin in blocks]
        del blocks
        libc = ctypes.CDLL(None)
        libc.malloc.restype = ctypes.c_void_p
        libc.free.argtypes = [ctypes.c_void_p]
        original = Boss.dispatch_possible_special_key
        boss.rest_delays = []

        def key(b, event):
            start = time.perf_counter_ns()
            ptr = libc.malloc(4096)
            delay = (time.perf_counter_ns() - start) / 1e6
            libc.free(ptr)
            boss.rest_delays.append(delay)
            return original(b, event)
        Boss.dispatch_possible_special_key = key
        return "ok"
    if action == "delays":
        return json.dumps(boss.rest_delays)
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
    import kittymux_rest as rest
    gl = ctypes.CDLL("libGL.so.1")
    gl.glGetString.restype = ctypes.c_char_p
    return json.dumps(dict(gpu=(gl.glGetString(0x1F01) or b"?").decode(), interval=scan._RT.interval, pictures=len(px._S.windows),
                           cards=any(w.get("cards") for w in px._S.windows.values()),
                           trim_count=getattr(rest._RT, "trim_count", 0),
                           trim_ms=getattr(rest._RT, "last_trim_ms", None),
                           trim_disabled=getattr(rest._RT, "trim_disabled", False)))
