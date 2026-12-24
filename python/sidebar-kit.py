# The sidebar overlay is gone; a key map from before still names this kitten. It opens the activity page, which shows what the overlay did.
import os

from kittens.tui.handler import result_handler


def main(args):
    return ""


def _here() -> str:
    return os.path.dirname(os.path.realpath(_here.__code__.co_filename))      # kitty runs a kitten without __file__


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    boss.run_kitten_with_metadata(os.path.join(_here(), "modal-kit.py"), args=("activity",), window=boss.window_id_map.get(target_window_id))
