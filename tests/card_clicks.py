"""Drive only the Xvfb and private socket created by look.sh."""

import json
import os
from pathlib import Path
import subprocess
import sys
import time

from PIL import Image


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def kitty(*args):
    return run("kitty", "@", "--to", sock, *args)


def pointer(*args):
    run("xdotool", *args)
    time.sleep(0.35)


def state():
    return json.loads(kitty("ls"))


def geometry():
    return json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py")))[0]


def until(label, check):
    deadline = time.monotonic() + 6
    while not check():
        assert time.monotonic() < deadline, label
        time.sleep(.06)


def question(wid):
    """The card that asks, under the close button it came from."""
    assert str(wid) in geometry()["cards"], "working agent closed without asking"
    card = json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py"), "close-state"))
    if card is None:
        return False
    _l, _t, right, bottom = dict(geometry()["cards"][str(wid)][2])["close"]
    (x, y), (w, _h) = card["place"], card["size"]
    assert card["said"] == ["Close Claude Code?", "Claude Code is working.\nEnds after 30 seconds unless undone."], card
    assert x + w == right and 0 < y - bottom <= 8, (card, right, bottom)
    return True


def point(wid, name="header"):
    _, drag, buttons = geometry()["cards"][str(wid)]
    l, t, r, b = drag if name == "header" else dict(buttons)[name]
    return (l + r) // 2, (t + b) // 2


def click(wid, name="header", count=1):
    pointer("mousemove", *point(wid, name), "click", "--repeat", count, "--delay", 90, 1)


def active():
    return next(w["id"] for t in state()[0]["tabs"] if t["is_active"] for w in t["windows"] if w["is_active"])


def capture(label):
    path = out / f"{theme}-{label}.png"
    run("import", "-window", "root", path)
    return Image.open(path).convert("RGB")


sock, destination, theme, tmp = sys.argv[1:]
out = Path(destination)
kitty("goto-layout", "splits")
time.sleep(0.5)
one = active()
left, top = geometry()["cells"][str(one)][:2]
pointer("mousemove", left + 1, top + 4, "mousedown", 1)
pointer("mousemove", left + 185, top + 4, "mouseup", 1)
assert kitty("get-text", "--extent=selection") == "Review changes", "text selection"
print("ok  native selection in row one")
x, y = point(one, "right")
idle = capture("idle")
buttons = dict(geometry()["cards"][str(one)][2])
assert len(buttons) == 5, buttons
for name in buttons:        # the button under the pointer answers, and only that one
    pointer("mousemove", *point(one, name))
    now = capture(f"hover-{name}")
    changed = [n for n, box in buttons.items() if now.crop(box).tobytes() != idle.crop(box).tobytes()]
    assert changed == [name], f"pointer on {name}: {changed} changed"
print("ok  each of the five buttons shows the pointer")
pointer("mousemove", x, y)
hover = capture("hover")
pointer("mousedown", 1)
press = capture("press")
assert len(geometry()["cards"]) == 1, "split happened on press"
pointer("mousemove", x, y + 80, "mouseup", 1)
pointer("mousemove", x, y, "mousedown", 1, "mousemove", 30, 320, "mouseup", 1)
assert len(geometry()["cards"]) == 1, "slide-off split the pane"
if os.environ.get("SMOKE_CARD_CLICKS_CONTROL"):
    y += 50
pointer("mousemove", x, y, "click", 1)
assert len(geometry()["cards"]) == 2, "split right did not fire on release"
assert len({im.crop((x - 10, y - 10, x + 10, y + 10)).tobytes() for im in (idle, hover, press)}) == 3, (
    "feedback"
)
two = active()
cells = geometry()["cells"]
assert one != two and cells[str(two)][0] > cells[str(one)][2]
print("ok  hover, press, slide-off and split right")
click(two, "down")
three = active()
cells = geometry()["cells"]
assert len(cells) == 3 and cells[str(three)][1] > cells[str(two)][3]
print("ok  split down")
click(one)
assert active() == one
click(three)
assert active() == three
click(three, "zoom")
capture("zoom")
zoomed = geometry()["cells"][str(three)]
assert zoomed[0] < cells[str(three)][0] and zoomed[1] < cells[str(three)][1], zoomed
click(three, count=2)
assert geometry()["cells"] == cells, "double-click did not restore"
print("ok  focus, zoom and double-click restore")
click(three, "close")
until("ordinary close", lambda: set(geometry()["cards"]) == {str(one), str(two)})
for attempt in range(int(os.environ.get("CARD_CLOSE_REPEATS", "1"))):
    if attempt:
        one = int(kitty("launch", "--location=vsplit", Path(tmp) / "agent",
                        "claude", "working", "Review changes", "Running checks"))
        until("agent header missing", lambda: str(one) in geometry()["cards"])
    click(one)
    until("agent did not gain focus", lambda: active() == one)
    # Check the fixture independently of the scanner. The product must
    # also ask if an OSC working report just arrived between two scans.
    def working():
        w = next(w for t in state()[0]["tabs"] for w in t["windows"] if w["id"] == one)
        return any(r.get("state") == "working" for r in w["program_status"])

    until("fixture did not report working", working)
    click(one, "close")
    until("no busy-agent question", lambda: question(one))
    subprocess.run(["import", "-window", "root", Path(out) / "ask-pane.png"], check=True)
    pointer("key", "Escape")
    until("Escape did not put the pane back", lambda: active() == one)
    click(one, "close")
    until("no second question", lambda: question(one))
    pointer("key", "Right", "Return")
    until("confirmed close failed", lambda: list(geometry()["cards"]) == [str(two)])
    print("ok  close and busy-agent confirmation", flush=True)

# A real raw pty with SGR mouse tracking. A click in the last header pixel
# used to be clamped into row one. Compare an ordinary text click byte for byte.
log = Path(tmp) / "mouse"
reader = """import os,sys,tty
tty.setraw(0)
os.write(1,b'\\033[?1000h\\033[?1006h')
with open(sys.argv[1],'wb',buffering=0) as f:
    while True: f.write(os.read(0,1024))
"""
tracked = int(kitty("launch", "--location=vsplit", "python3", "-c", reader, log))
time.sleep(0.6)
g = geometry()
l, t, r, b = g["cards"][str(tracked)][1]
pointer("mousemove", l + 30, b - 1, "click", 1)
x, y = point(tracked, "close")
pointer("mousemove", x, y, "mousedown", 1, "mousemove", l + 60, b + 50, "mouseup", 1)
assert log.read_bytes() == b"", "header sent bytes to the pty"
l, t = g["cells"][str(tracked)][:2]
pointer("mousemove", l + 2, t + 2, "click", 1)
assert log.read_bytes() == b"\033[<0;1;1M\033[<0;1;1m", log.read_bytes()
pointer("click", 4)
assert log.read_bytes().endswith(b"\033[<64;1;1M"), log.read_bytes()
print("ok  header silent, SGR text click and wheel intact")
click(tracked, "float")
time.sleep(0.6)
assert any(
    o["wm_class"] == "kittymux-float" and any(w["id"] == tracked for t in o["tabs"] for w in t["windows"])
    for o in state()
)
kitty("close-window", "--match", f"id:{tracked}")
time.sleep(0.5)
print("ok  float kept the pane identity")
click(two, "right")
wid = active()
n = len(state()[0]["tabs"])
x, y = point(wid)
pointer("mousemove", x, y, "mousedown", 1)
for i in range(1, 9):
    pointer("mousemove", x + (90 - x) * i // 8, y + (520 - y) * i // 8)
pointer("mouseup", 1)
time.sleep(0.7)
tabs = state()[0]["tabs"]
assert len(tabs) == n + 1 and any([w["id"] for w in t["windows"]] == [wid] for t in tabs)
print("PASS: native pane drag to a new tab")
