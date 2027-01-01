import os
import sys


USE_COLOR = sys.stdout.isatty()


def c(code: str, text: str) -> str:
    return f"\033[{code}m{text}\033[0m" if USE_COLOR else text


OK, WARN, BAD = c("32", "✓"), c("33", "!"), c("31", "✗")
CFG = os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.join(
    os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "kitty")
STATE = os.environ.get("KITTYMUX_STATE") or os.path.join(
    os.environ.get("XDG_STATE_HOME", os.path.expanduser("~/.local/state")), "kittymux")
