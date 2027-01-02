"""Profile only the measured sweep inside look.sh's private kitty."""
import json
import sys
from time import thread_time_ns
from types import SimpleNamespace

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    import kittymux_barpx as bar
    import kittymux_pxbar as px
    name = "_kirx_sweep_probe"
    if args[1] == "stop":
        session = sys.modules.pop(name)
        for mod, key, original in session.originals:
            setattr(mod, key, original)
        return json.dumps(session.data)

    session = sys.modules[name] = SimpleNamespace(originals=[], data={})

    def measure(mod, key):
        original = getattr(mod, key)
        session.originals.append((mod, key, original))
        values = session.data[key] = [0, 0]

        def counted(*args, **kwargs):
            start = thread_time_ns()
            try:
                return original(*args, **kwargs)
            finally:
                values[0] += 1
                values[1] += thread_time_ns() - start
        setattr(mod, key, counted)

    measure(px, "publish")
    measure(bar, "render")
    measure(boss, "set_background_image")
    if peek := sys.modules.get("kittymux_peek"):
        measure(peek, "event")
        measure(peek, "show")
        measure(peek, "pane_info")
    return "armed"
