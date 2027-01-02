# A test kitten (tests/smoke_painter.sh): which painter drew the sidebar of this kitty, through which copy of its library, as JSON.
#   kitty @ --to SOCK kitten tests/probe_painter.py OUT.json
import json
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    paint, bar = sys.modules.get("kittymux_paint"), sys.modules.get("_kittymux_pxbar_rt")
    windows = getattr(bar, "windows", None) or {}
    lib = getattr(getattr(paint, "_back", None), "_lib", None)
    with open(args[1], "w") as f:
        json.dump({"painter": getattr(paint, "PAINTER", ""), "library": getattr(lib, "_handle", 0), "cairo": "gi.repository.Pango" in sys.modules,
                   "bands": sum(len(w["hits"]) for w in windows.values()), "picture": [w.get("path", "") and True for w in windows.values()]}, f)
