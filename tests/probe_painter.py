# A test kitten (tests/smoke_painter.sh, tests/look.sh): which painter drew the sidebar of this kitty, through which copy of its library, and
# which titles are in the picture and in the text, as JSON.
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
    screen = boss.active_tab_manager.tab_bar.screen
    titles = [r.title for w in windows.values() for g in w["sig"][0] for r in g.rows if r]
    maps = open("/proc/self/maps", encoding="utf-8").read().lower()
    forbidden = [k for k in ("_cairo", "pycairo", "libpango", "librsvg", "libgirepository", "_gi.cpython") if k in maps]
    with open(args[1], "w") as f:
        json.dump({"painter": getattr(paint, "PAINTER", ""), "library": getattr(lib, "_handle", 0), "cairo": "gi.repository.Pango" in sys.modules,
                   "forbidden_maps": forbidden, "rust_mapped": "libkirx_paint" in maps,
                   "bands": sum(len(w["hits"]) for w in windows.values()), "picture": [w.get("path", "") and True for w in windows.values()],
                   "titles": titles, "text": "\n".join(str(screen.line(y)) for y in range(screen.lines))}, f)
