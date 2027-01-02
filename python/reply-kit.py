# Put words in an agent's empty prompt and show its pane, or (without `text`) cancel the request its menu makes. Never an Enter: kittymux_reply says why.
#   kitty @ kitten reply-kit.py FILE        FILE: a private JSON file {window, agent, id, text, stay}, removed as soon as it is read
# A no-UI kitten: it runs inside kitty, so the check and the paste are one step with no screen update between them.
import json
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    here = os.path.dirname(os.path.realpath(main.__code__.co_filename))   # kitty runs a kitten without __file__
    for d in (os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), here):
        if d and d not in sys.path:
            sys.path.insert(0, d)
    try:
        import kittymux_files
        import kittymux_reply as R
        with kittymux_files.open_state(args[1]) as f:
            os.unlink(args[1])
            ask = json.loads(f.read(65536))
        window = boss.window_id_map.get(ask["window"])
        task, stay = ask["id"] is None, ask.get("stay") or "text" not in ask
        if window is None:
            why = "that pane is gone"
        elif "text" in ask:
            why = R.place(window, ask["agent"], ask["id"], ask["text"], R.TASK_MAX if task else R.TEXT_MAX)
        else:
            why = R.cancel(window, ask["agent"], ask["id"])
        if not why and not task and not stay:
            boss.set_active_window(window, switch_os_window_if_needed=True)
        return json.dumps({"ok": not why, "why": why})
    except Exception:
        return json.dumps({"ok": False, "why": "the pane could not be read"})
