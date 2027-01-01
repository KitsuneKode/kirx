"""Headless rig target. Slash then Tab crashes, shrinking leaves old cells."""
import os
import signal
import sys
import tty

tty.setraw(0)
faults = set(sys.argv[1:])
old = None
value = 0


def draw(*_):
    global old
    cols, rows = os.get_terminal_size()
    stale = "stale" in faults and old and old > 40 >= cols
    old = cols
    line = f"\033[7mSave\033[0m {value}"[:cols + 8]
    print("\033[H" + ("" if stale else "\033[2J") + line +
          ("\033[2;1Hwide menu" if cols > 40 else ""), end="", flush=True)


signal.signal(signal.SIGWINCH, draw)
print("\033[?1049h\033[?1000h\033[?1006h\033[?2004h", end="")
draw()
last = b""
while True:
    key = os.read(0, 1)
    if "crash" in faults and last == b"/" and key == b"\t":
        os._exit(17)
    last = key
    value = (value + 1) % 10
    draw()
