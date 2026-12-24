#!/usr/bin/env python3
"""Print every kirX key and what it does. The searchable list is the palette's Keys page (ctrl+alt+/); an older kittymux-keys.conf
still opens this file in an overlay, so it waits for a key there."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(os.path.realpath(__file__)), "..", "python"))
import kittymux_keysheet as S  # noqa: E402


def main() -> int:
    cfg = os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.join(os.environ.get("XDG_CONFIG_HOME", os.path.expanduser("~/.config")), "kitty")
    for head, rows in S.sections_for(cfg, S.load_yours(cfg)):
        print(f"\n{head}")
        for chord, desc in rows:
            print(f"  {chord:<28} {desc}")
    if sys.stdin.isatty() and sys.stdout.isatty():
        import termios
        import tty
        sys.stdout.flush()
        old = termios.tcgetattr(0)
        try:
            tty.setcbreak(0)
            os.read(0, 1)
        finally:
            termios.tcsetattr(0, termios.TCSADRAIN, old)
    return 0


if __name__ == "__main__":
    sys.exit(main())
