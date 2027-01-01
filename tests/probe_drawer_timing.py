"""One-shot timing in look.sh's private kitty. Never used by installed code."""
import json
import time

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    import kittymux_drawer

    if args[1] == "read":
        return json.dumps(boss._drawer_timings)

    marks = boss._drawer_timings = {}
    start = time.monotonic_ns()
    publish = boss.set_background_image

    def first_frame(path, os_windows, *args, **kwargs):
        result = publish(path, os_windows, *args, **kwargs)
        if any(getattr(boss.os_window_map.get(i), "wm_class", "") == "kittymux-float" for i in os_windows):
            marks["frame"] = (time.monotonic_ns() - start) / 1e6
            del boss.set_background_image
        return result

    def timed(name):
        original = getattr(boss, name)

        def measure(*args, **kwargs):
            before = time.monotonic_ns()
            result = original(*args, **kwargs)
            marks[name] = (time.monotonic_ns() - before) / 1e6
            return result
        setattr(boss, name, measure)

    boss.set_background_image = first_frame
    timed("add_os_window")
    timed("call_remote_control")
    try:
        kittymux_drawer.toggle(boss, boss.window_id_map[target_window_id], "right")
        marks["toggle"] = (time.monotonic_ns() - start) / 1e6
    finally:
        del boss.add_os_window, boss.call_remote_control
