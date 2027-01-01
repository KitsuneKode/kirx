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
    import kittymux_board_send as delivery
    import kittymux_layout
    import kittymux_place
    root = args[2]
    if args[1] == "find":
        for w in boss.window_id_map.values():
            if board.is_board(w.child.argv) and board.project(w.child.cwd) == root:
                return str(w.id)
        return ""
    if args[1] == "targets":
        owner = boss.window_id_map.get(target_window_id)
        if owner and board.is_board(owner.child.argv):
            delivery.follow_colors(owner)
        pairs = []
        for w in list(boss.window_id_map.values()):
            if dest := board.target(w, root):
                delivery.observe(w)
                tab = w.tabref()
                title = getattr(tab, "effective_title", "") or w.title
                pairs.append((dest, kittymux_place.clean(w.title if title == "Ideas" else title)))
        return json.dumps(pairs)
    if args[1] == "send":
        dest = board.Target(*json.loads(args[3]))
        try:
            snapshot = board.read(board.location(kittymux_layout.state_dir(), root))
            if snapshot.revision() != args[4]:
                return "List changed. Refresh with r"
            return board.deliver(boss.window_id_map.get(dest.window), root, dest, board.paste(snapshot, int(args[5])),
                                 boss, target_window_id)
        except (OSError, ValueError):
            return "Cannot verify board or agent"
    return "Unknown board action"
