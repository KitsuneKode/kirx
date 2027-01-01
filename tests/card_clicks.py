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


def views():
    return json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py")))


def geometry():
    return views()[0]


def until(label, check):
    deadline = time.monotonic() + 6
    while not check():
        assert time.monotonic() < deadline, label
        time.sleep(.06)


def question(wid):
    result = json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py"), "close-state"))
    assert str(wid) in result, "working agent closed without asking"
    asking, text = result[str(wid)]
    return asking and "working" in text and str(wid) in geometry()["cards"]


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
assert len(buttons) == 6, buttons
for name in buttons:        # the button under the pointer answers, and only that one
    pointer("mousemove", *point(one, name))
    now = capture(f"hover-{name}")
    changed = [n for n, box in buttons.items() if now.crop(box).tobytes() != idle.crop(box).tobytes()]
    assert changed == [name], f"pointer on {name}: {changed} changed"
print("ok  each of the six buttons shows the pointer")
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
assert "restore" in dict(geometry()["cards"][str(three)][2]), "zoom did not change icon"
click(three, count=2)
assert geometry()["cells"] == cells, "double-click did not restore"
print("ok  focus, zoom and double-click restore")
click(one)
before = capture("inactive")
pointer("mousemove", *((15, 15) if os.environ.get("SMOKE_CARD_HOVER_CONTROL") else point(three, "close")))
hovered = capture("inactive-hover")
assert active() == one
for name, box in geometry()["cards"][str(three)][2]:
    assert hovered.crop(box).tobytes() != before.crop(box).tobytes(), f"inactive {name} missing"
pointer("click", 1)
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
    click(one, "close")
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
def drag_to(wid, dest):
    x, y = point(wid)
    pointer("mousemove", x, y, "mousedown", 1, "mousemove", x + 24, y)
    pointer("mousemove", *dest)


def restore(wid):
    bands = geometry()["bands"]
    i = next(i for i, b in enumerate(bands) if b[:2] == ["restore", wid])
    assert bands[i-1][0] == "tab"
    pointer("mousemove", 40, (bands[i][2]+bands[i][3])//2, "click", 1)


def float_point(wid, action):
    f = views()[1]
    assert f["left"] == 0 and not f["bands"], f
    _, _, buttons = f["cards"][str(wid)]
    assert list(dict(buttons)) == ["back", "minimise", "zoom", "close"]
    l, t, r, b = dict(buttons)[action]
    return (l+r)//2, (t+b)//2


original = geometry()["cells"]
drag_to(tracked, point(two))
assert geometry()["drop"] == ["pane", two, 5, None], "whole-card swap preview"
capture("swap")
data = log.read_bytes()
pointer("key", "Escape")
assert not geometry()["drop"] and data == log.read_bytes(), "Escape reached pty or left preview"
pointer("mouseup", 1)
assert geometry()["cells"] == original
print("ok  Escape cancels swap and stays out of the pty")
for dest in (point(tracked), (l+20, t+20)):
    data = log.read_bytes()
    kitty("kitten", Path(__file__).with_name("probe_card_geometry.py"), "file-drop", *dest)
    until("unquoted path or wrong target", lambda: log.read_bytes() == data + b"'/tmp/one two.txt'")
print("ok  dropped path quoted on header and cells")
drag_to(tracked, point(two))
pointer("mouseup", 1)
swapped = geometry()["cells"]
assert swapped[str(tracked)][0] < swapped[str(two)][0], "title swap did not land"
click(tracked, "minimise")
until("minimised split not shown", lambda: any(b[0] == "restore" for b in geometry()["bands"]))
capture("minimised")
assert set(geometry()["cards"]) == {str(two)}
restore(tracked)
until("split did not return to its place", lambda: geometry()["cells"] == swapped)
click(tracked, "float")
time.sleep(0.6)
assert any(
    o["wm_class"] == "kittymux-float" and any(w["id"] == tracked for t in o["tabs"] for w in t["windows"])
    for o in state()
)
float_xid = run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
pointer("windowmove", float_xid, 0, 0, "windowraise", float_xid)
capture("float")
pointer("mousemove", *float_point(tracked, "minimise"), "click", 1)
until("float not parked", lambda: str(tracked) in geometry()["restored"])
kitty("action", "next_window")
assert str(tracked) in geometry()["restored"], "cycle turned a float into a split"
restore(tracked)
until("restore lost float status", lambda: len(state()) == 2)
float_xid = run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
pointer("windowmove", float_xid, 0, 0)
pointer("windowraise", float_xid, "windowfocus", float_xid)
pointer("mousemove", *float_point(tracked, "minimise"), "click", 1)
until("float not minimised again", lambda: len(state()) == 1 and str(tracked) in geometry()["restored"])
kitty("focus-window", "--match", f"id:{tracked}")
until("explicit focus demoted the float", lambda: len(state()) == 2 and state()[1]["wm_class"] == "kittymux-float")
float_xid = run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
pointer("windowmove", float_xid, 0, 0, "windowraise", float_xid, "windowfocus", float_xid)
pointer("mousemove", *float_point(tracked, "back"), "click", 1)
until("float did not return", lambda: len(state()) == 1 and geometry()["cells"] == swapped)
# A newly added split can be maximised while another is minimised.
# The raw reader must have a real grid before accepting keyboard input.
click(tracked, "minimise")
extra = int(kitty("launch", "--location=vsplit", "sleep", "600"))
until("new split missing", lambda: str(extra) in geometry()["cards"])
click(extra, "zoom")
until("zoom missing", lambda: len(geometry()["cards"]) == 1)
restore(tracked)
until("restored input pane has no card", lambda: len(geometry()["cards"]) == 3 and active() == tracked)
l, t, r, b = geometry()["cells"][str(tracked)]
assert r - l > 50 and b - t > 50, "restored input pane collapsed"
capture("restore-from-zoom")
pointer("windowfocus", run("xdotool", "search", "--onlyvisible", "--class", "kl-look").splitlines()[-1], "type", "probe")
until("restored pane missed input", lambda: log.read_bytes().endswith(b"probe"))
kitty("close-window", "--match", f"id:{extra}")
kitty("close-window", "--match", f"id:{tracked}")
time.sleep(0.5)
print("ok  float kept the pane identity")
agent = int(kitty("launch", "--location=vsplit", Path(tmp) / "agent",
                  "claude", "blocked", "Review edits", "Approve changes?", "permission"))
until("agent pane missing", lambda: str(agent) in geometry()["cards"])
pointer("mousemove", *point(agent), "click", 3)
until("no header menu", lambda: active() != agent and geometry()["menu_ready"])
capture("pane-menu")
pointer("key", "Down", "Down", "Down", "Down", "Return")
until("menu did not minimise the selected pane", lambda: str(agent) in geometry()["restored"])
until("hidden request lost", lambda: geometry()["restored"].get(str(agent)) == "waiting")
capture("waiting")
# Bare Xvfb has no window manager to return keyboard focus after hiding a float.
main_xid = run("xdotool", "search", "--onlyvisible", "--class", "kl-look").splitlines()[-1]
pointer("windowfocus", "--sync", main_xid)
def check_tab_question(label):
    until("no question before closing tab", lambda: active() != two)
    time.sleep(.4)
    assert geometry()["restored"].get(str(agent)) == "waiting", "close stopped the hidden agent"
    capture(label)
    pointer("windowfocus", main_xid, "key", "n")
    until("tab was closed", lambda: active() == two)


assert any(w["is_focused"] and w["id"] == two for t in state()[0]["tabs"] for w in t["windows"]), "hidden pane stole focus"
pointer("key", "--clearmodifiers", "ctrl+shift+q")
check_tab_question("key-question")
row = next(h for h in geometry()["bands"] if h[0] == "tab")
pointer("mousemove", geometry()["left"] - 26, (row[2] + row[3]) // 2, "click", 1)
check_tab_question("close-question")
restore(agent)
until("agent did not return", lambda: str(agent) in geometry()["cards"])
kitty("close-window", "--match", f"id:{agent}")
until("agent fixture remained", lambda: len(geometry()["cards"]) == 1)
print("ok  right-click, waiting while minimised and close confirmation")
click(two, "right")
wid = active()
n = len(state()[0]["tabs"])
bands = geometry()["bands"]
x, y = point(wid)
pointer("mousemove", x, y, "mousedown", 1)
for i in range(1, 9):
    pointer("mousemove", x + (90 - x) * i // 8, y + (520 - y) * i // 8)
assert geometry()["bands"] == bands, "sidebar rows moved during drag"
assert geometry()["drop"] == ["before", 0]
capture("new-tab")
pointer("mouseup", 1)
time.sleep(0.7)
tabs = state()[0]["tabs"]
assert len(tabs) == n + 1 and any([w["id"] for w in t["windows"]] == [wid] for t in tabs)
print("ok  pane drag to a new tab")
click(wid, "float")
until("sole pane did not float", lambda: len(state()) == 2)
home = active()
float_xid = run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
pointer("windowmove", float_xid, 0, 0, "windowraise", float_xid)
pointer("mousemove", *float_point(wid, "back"), "click", 1)
until("missing home created an extra tab", lambda: len(state()) == 1 and len(state()[0]["tabs"]) == n
      and set(geometry()["cells"]) == {str(home), str(wid)})
print("ok  missing home returns beside the active pane")
for tab in state()[0]["tabs"]:
    if not tab["is_active"]:
        kitty("close-tab", "--match", f"id:{tab['id']}")
kitty("close-window", "--match", f"id:{home}")
until("last pane fixture", lambda: len(state()[0]["tabs"]) == 1 and list(geometry()["cards"]) == [str(wid)])
click(wid, "float")
assert len(state()) == 1 and geometry()["notice"] == "Open another pane or tab first"
capture("last-pane")
print("ok  last pane stays in place with an explanation")
spare = int(kitty("launch", "--type=tab", "sleep", "600"))
kitty("goto-layout", "splits")
sleeping = int(kitty("launch", "--location=vsplit", "sleep", "600"))
until("second pane missing", lambda: str(sleeping) in geometry()["cards"])
click(sleeping, "minimise")
kitty("load-config", "--override", "confirm_os_window_close=1")
until("reload lost the hidden row", lambda: str(sleeping) in geometry()["restored"])
pointer("windowfocus", main_xid, "key", "ctrl+shift+q")
until("no close prompt", lambda: active() != spare)
time.sleep(.6)
pointer("key", "y")
until("one yes must close the tab", lambda: len(state()[0]["tabs"]) == 1 and active() == wid)
print("PASS: one confirmation with kitty's own threshold enabled")
