"""Open Find over this pane. Only the key reader runs outside kitty."""
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    here = os.path.dirname(os.path.realpath(main.__code__.co_filename))
    if here not in sys.path:
        sys.path.insert(0, here)
    import kittymux_findview
    kittymux_findview.start(boss, target_window_id, os.path.join(here, "find-input.py"))
