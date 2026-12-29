"""Report counts only, never the text of a terminal or a search."""
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    win = boss.window_id_map[int(args[1])]
    return f"{win.screen.scrolled_by} {len(win.screen.marked_cells())} {int(win is boss.active_window)}"
