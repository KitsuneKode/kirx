"""For smoke_frames.sh: how many frames the private kitty of look.sh draws for a key going down, for its letter and for the key going up.
key_frames.py SOCKET WINDOW COUNTER_FILE. Counts only, one JSON line: a slow machine cannot change them, it only takes longer.
The letters are echoed by the terminal itself (the pane runs `sleep`), so nothing but the key can cause a frame."""
import ctypes
import json
import mmap
import struct
import subprocess
import sys
import time

socket, window, counter = sys.argv[1:4]
REST = 0.35         # seconds without a frame before the count is taken


def x(*args):
    subprocess.run(["xdotool", *args], check=True)


with open(counter, "rb") as f:
    shared = mmap.mmap(f.fileno(), 8, prot=mmap.PROT_READ)


def frames():
    return struct.unpack_from("Q", shared)[0]


def settle():
    last, since = frames(), time.monotonic()
    while time.monotonic() - since < REST:
        time.sleep(0.02)
        if frames() != last:
            last, since = frames(), time.monotonic()
    return last


# A key is held until no frame has come for REST. One frame more (the ages in the sidebar, every 20 s), and it is held long enough for the
# X server to repeat it: each repeat draws a frame, and the key is never let go. 3828 frames were counted for one letter that way.
x11 = ctypes.CDLL("libX11.so.6")
x11.XOpenDisplay.restype = ctypes.c_void_p
display = ctypes.c_void_p(x11.XOpenDisplay(None))
x11.XAutoRepeatOff(display)
x11.XFlush(display)
x("windowfocus", window)
settle()
x("key", "space")               # the pointer hides and the cursor wakes up with the first key
time.sleep(1)
down, up = [], []
for key in "abcdefghij":
    at = settle()
    x("keydown", key)
    then = settle()
    x("keyup", key)
    down.append(then - at)
    up.append(settle() - then)
text = subprocess.run(["kitty", "@", "--to", socket, "get-text", "--match", "state:focused"], capture_output=True, text=True).stdout
print(json.dumps({"down": down, "up": up, "echoed": "abcdefghij" in text}))
if "abcdefghij" not in text:
    print(text[:400], file=sys.stderr)
