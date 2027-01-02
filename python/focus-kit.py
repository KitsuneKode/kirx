# kittymux Back / Forward / Reopen Closed Pane (Rex's navigation history). A no-UI kitten: it runs inside kitty, beside the history it walks.
#   map ctrl+alt+shift+comma  kitten focus-kit.py back
#   map ctrl+alt+shift+period kitten focus-kit.py forward
#   map ctrl+alt+shift+o      kitten focus-kit.py reopen
# `undo [ID]` brings back only what is still running out of sight (kittymux_undo), the newest or that one. `kept` and `end PANE PID` are for
# `kirx worktree put-away`: what runs out of sight, and the end of one of them.
# The history and the closed panes are kept by kittymux_focushist (installed by the scanner on every config load).
import json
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


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    what = args[1] if len(args) > 1 else ""
    if what not in ("back", "forward", "reopen", "undo", "kept", "end"):
        return
    _paths()
    if what == "kept":
        import kittymux_undo
        return json.dumps(kittymux_undo.panes())
    if what == "end":
        import kittymux_undo
        return args[2] if kittymux_undo.end(boss, int(args[2]), int(args[3])) else ""
    if what == "undo":
        import kittymux_undo
        if args[2:] and (not args[2].isdigit() or int(args[2]) <= 0):
            return ""
        number = int(args[2]) if args[2:] else 0
        return str(number) if kittymux_undo.undo(boss, number) else ""
    import kittymux_focushist as F
    F.install()                                  # a kitty whose scanner has not run yet still gets the watchers
    if what == "reopen":
        F.reopen(boss)
    else:
        F.step(boss, -1 if what == "back" else 1)
