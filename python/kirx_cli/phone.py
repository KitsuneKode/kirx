import os
import shutil
import subprocess
import sys

import kittymux_layout
import kittymux_switches


def phone_cmd(argv: list[str]) -> int:
    """Pair a phone with this computer's Rex server, or list and remove the paired ones. Rex does the pairing; this says what the phone will see."""
    if argv and not (argv == ["list"] or (len(argv) == 2 and argv[0] == "remove" and not argv[1].startswith("-"))):
        print("usage: kirx phone [list | remove ID]", file=sys.stderr)
        return 2
    rex = shutil.which("rex")
    if not rex:
        print("kirx phone needs Rex on this computer: https://www.superlogical.com/rex/docs/linux/installation", file=sys.stderr)
        return 1
    try:
        known = subprocess.run([rex, "pair", "--help"], capture_output=True, text=True, timeout=5, env=dict(os.environ, REX_AUTOSTART="0"))
    except (OSError, subprocess.SubprocessError):
        known = None
    if known is None or known.returncode or "QR code" not in known.stdout:
        print("kirx phone: this version of Rex cannot pair a phone. Update Rex and try again.", file=sys.stderr)
        return 1
    if not argv:
        if not (sys.stdin.isatty() and sys.stdout.isatty()):
            print("kirx phone: run this in a terminal, to compare the code and accept the phone", file=sys.stderr)
            return 1
        print("On the phone, scan the code with the Camera app (Rex 1.0.4 or later).\n"
              "Accept only when both screens show the same number: a paired phone can type in these terminals.\n")
        if not kittymux_switches.resolve("rex-persist", kittymux_layout.state_dir())[0]:
            print("The phone sees tabs that run on the Rex server, not ordinary kitty tabs.\n"
                  "  one workspace:  kirx rex workspace --new\n  every new tab:  kirx rex mode on\n")
        sys.stdout.flush()
    return subprocess.call([rex, "pair", *argv])
