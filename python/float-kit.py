# kittymux floating panes (Rex's). A no-UI kitten: it runs inside kitty, which owns the windows it moves.
#   map ctrl+alt+shift+equal  kitten float-kit.py toggle     float this pane / put a float back in its tab
#   map ctrl+alt+shift+minus  kitten float-kit.py minimize   hide every float (they keep running) / bring them back
#   kitten float-kit.py new                                  a new floating shell in this pane's folder
#   kitten float-kit.py show WINDOW_ID                       bring one float back (the palette's Floating panes rows)
# What a float is and how it is placed: kittymux_float.
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


def _paths() -> None:
    here = os.path.dirname(os.path.realpath(_paths.__code__.co_filename))   # kitty runs a kitten without __file__
    for d in (os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), here):
        if d and d not in sys.path:
            sys.path.insert(0, d)


def _reveal(boss):
    # Called before reload. The in-memory helpers may still be an older
    # release. Leave parked floats in their home tabs and never move focus.
    import kittymux_minimise
    for tm in boss.os_window_map.values():
        for tab in tm:
            parked = [w for w in tab if getattr(w, "_kirx_min", None)]
            if parked:
                kittymux_minimise.unzoom(tab)
                for w in parked:
                    w._kirx_min = w._kirx_saved = None
                tab.relayout()
                tab.mark_tab_bar_dirty()
    return "revealed"


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    if tuple(args[1:]) == ("reveal",):
        _paths()
        return _reveal(boss)
    what = args[1] if len(args) > 1 else ""
    if what == "drawer" and len(args) == 3:
        _paths()
        import kittymux_drawer
        kittymux_drawer.toggle(boss, boss.window_id_map.get(target_window_id), args[2])
        return
    if what not in ("toggle", "new", "minimize", "show"):
        return
    _paths()
    import kittymux_float as F
    window = boss.window_id_map.get(target_window_id) or boss.active_window
    if what == "toggle":
        F.float_window(boss, window)
    elif what == "new":
        F.new_float(boss, window)
    elif what == "minimize":
        F.minimize_toggle(boss)
    elif len(args) > 2 and args[2].isdigit():
        F.show(boss, int(args[2]))
