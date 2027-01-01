"""Wait for the deferred focus watcher, not just kitty's synchronous focus."""
import sys
import time

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    mod = sys.modules.get("kittymux_focushist")
    window = boss.active_window
    if not mod or not window or not window.is_focused:
        return ""
    hist = mod.history()
    if hist.current() != window.id or hist.walking is not None:
        return ""
    if hist.last_t is not None and time.monotonic() - hist.last_t < mod.DWELL_S:
        return ""
    return window.title
