"""Synchronous no-UI board commands inside the owning kitty."""
import json
import sys
from pathlib import Path

from kittens.tui.handler import result_handler


def main(args):
    return ""


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    here = str(Path(main.__code__.co_filename).resolve().parent)
    if here not in sys.path:
        sys.path.insert(0, here)
    import kittymux_board as board
    import kittymux_layout
    root = args[2]
    if args[1] == "targets":
        return json.dumps([t for w in list(boss.window_id_map.values()) if (t := board.target(w, root))])
    if args[1] == "send":
        dest = board.Target(*json.loads(args[3]))
        try:
            snapshot = board.read(board.location(kittymux_layout.state_dir(), root))
            if snapshot.revision() != args[4]:
                return "List changed. Refresh with r"
            return board.deliver(boss.window_id_map.get(dest.window), root, dest, board.paste(snapshot))
        except (OSError, ValueError):
            return "Cannot verify board or agent"
    return "Unknown board action"
