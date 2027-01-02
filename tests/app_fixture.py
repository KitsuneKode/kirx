"""Headless rig target. Slash then Tab crashes, shrinking leaves old cells."""
import os
import select
import signal
import sys
import tty

tty.setraw(0)
faults = set(sys.argv[1:])
if "picture" in faults:
    print("Ready\033[3;5H\033_Ga=T,f=24,s=1,v=1,c=5,r=1,i=7,C=1,q=2;/wAA\033\\\033[1;1H", end="", flush=True)
    os.read(0, 1)
    print("\033_Ga=d,d=I,i=7,q=2\033\\\033[3;5H━━━━━\033[1;1H", end="", flush=True)
    os.read(0, 1)
    sys.exit(0)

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
    # Arrow keys start with ESC. Only a lone Escape requests a quit.
    quit_key = key in (b"q", b"\x03") or (key == b"\033" and not select.select([0], [], [], .01)[0])
    if quit_key and faults.intersection({"clean", "dirty"}):
        if "clean" in faults:
            os.write(1, b"\033[?1000l\033[?1006l\033[?2004l\033[?1049l")
        os._exit(0)
    if "crash" in faults and last == b"/" and key == b"\t":
        os._exit(17)
    last = key
    value = (value + 1) % 10
    draw()
