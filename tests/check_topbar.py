"""Real events against the narrow window from look.sh."""
import json
from pathlib import Path
import subprocess
import sys
import time

sock, out, edge = sys.argv[1:]


def kitty(*args):
    return subprocess.check_output(["kitty", "@", "--to", sock, *args], text=True)


def probe(*args):
    return json.loads(kitty("kitten", str(Path(__file__).with_name("probe_topbar.py")), *args))


def mouse(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def click(x, y, button=1):
    mouse("mousemove", int(x), int(y), "sleep", ".10", "click", button)


def wait(check, label):
    for _ in range(50):
        info = probe()
        if check(info):
            print("  ok", label, flush=True)
            return info
        time.sleep(.1)
    raise AssertionError((label, info))


def screenshot(name):
    path = Path(out) / f"{edge}-{name}.png"
    subprocess.run(["import", "-window", "root", path], check=True)
    from PIL import Image
    return Image.open(path).convert("RGB")


def modal(kind):
    for _ in range(70):
        if f'kittymux_modal_kind": "{kind}"' in kitty("ls"):
            break
        time.sleep(.1)
    else:
        raise AssertionError(kind)
    time.sleep(.8)
    screenshot(kind)
    mouse("key", "Escape")
    for _ in range(50):
        if "kittymux_modal_kind" not in kitty("ls"):
            return
        time.sleep(.1)
    raise AssertionError("Escape")


def drag(x0, y0, x1, y1):
    mouse("mousemove", x0, y0, "mousedown", 1)
    time.sleep(.3)
    for i in range(1, 9):
        mouse("mousemove", round(x0 + (x1 - x0) * i / 8), round(y0 + (y1 - y0) * i / 8))
        time.sleep(.12)
    time.sleep(.35)
    mouse("mouseup", 1)
    time.sleep(.6)


first = probe("remember")
assert first, "no drawn horizontal strip"
s, y, height, width = (first[k] for k in ("scale", "y", "height", "width"))
assert 35 <= height / s <= 41, first
assert (edge == "top") == (y == 0)
cy = y + height // 2
spans = first["spans"]
assert 3 <= len(spans) < first["total"]
tid, l, r = spans[1]
x = round(l + (r - l) * .3)
mouse("mousemove", 100, 150, "sleep", ".3")
before = screenshot("rest")
mouse("mousemove", x - 2, cy, "sleep", ".15", "mousemove", x, cy)
time.sleep(.4)
after = screenshot("hover")
box = (r - round(17*s), cy - round(5*s), r - round(7*s), cy + round(5*s))
assert before.crop(box).tobytes() != after.crop(box).tobytes(), "no hover"
assert probe()["same_frame"], "hover published another PNG"
# A collapsed title is shown in the pane margin on hover without covering its tile.
assert r - l < 44 * s
ty = y - round(36*s) if y else height
tip = (0, ty, width, ty + round(36*s))
assert before.crop(tip).tobytes() != after.crop(tip).tobytes(), "no full name on hover"
click(x, y + 2)
second = wait(lambda p: p["active"] == tid, "outer margin")
assert second["grid"] == first["grid"]
screenshot("selected")
click(second["spans"][0][1] + 10*s, y + height - 2)
wait(lambda p: p["active"] == first["active"], "inner margin")
click(width - 106*s, cy)
wait(lambda p: p["spans"] != spans, "next page")
click(spans[0][1] - 10*s, cy)
wait(lambda p: p["spans"] == spans, "previous page")
kitty("focus-tab", "--match", "id:" + str(first["order"][-1]))
wait(lambda p: p["spans"][-1][0] == p["active"] == first["order"][-1], "follow active")
kitty("focus-tab", "--match", "id:" + str(first["active"]))
wait(lambda p: p["spans"] == spans, "follow back")
click(x, cy, 3)
modal("tab")
click(width - 51*s, cy)
modal("activity")
click(width - 81*s, cy)
modal("palette")
mouse("mousemove", x, cy, "click", "--repeat", 2, "--delay", 90, 1)
wait(lambda p: p["active"] == tid and p["rename"], "double-click rename on inactive tab")
time.sleep(.8)
mouse("key", "Return")
wait(lambda p: p["panes"][1] == 1, "rename closed")
kitty("focus-tab", "--match", "id:" + str(first["active"]))
drag(x, cy, spans[2][2] - 5, cy)
order = first["order"].copy()
order.insert(2, order.pop(1))
wait(lambda p: p["order"] == order, "native tab drag")
click(width - 21*s, cy)
new = wait(lambda p: p["total"] == first["total"] + 1, "new tab")
item = next(t for t in new["spans"] if t[0] == new["active"])
click(item[1] + 9*s, cy, 2)
wait(lambda p: p["total"] == first["total"], "middle click")
kitty("focus-tab", "--match", "id:" + str(order[-1]))
last = wait(lambda p: p["active"] == order[-1], "last tab")
cross_x = last["spans"][-1][2] - 12*s
click(cross_x, cy)
# Busy/running tab must ask before closing: kitty 0.51.1 opens the floating ask card;
# kitty 0.49.1 opens its native confirm overlay or arms the inline close-guard.
asked = None
for _ in range(50):
    p = probe()
    if p["total"] != first["total"]:
        raise AssertionError("close cross closed running tab without asking")
    if 'kittymux_modal_kind": "ask"' in kitty("ls") or p["panes"][-1] > 1:
        asked = "confirm"
        break
    if p.get("ask"):
        asked = "inline"
        break
    time.sleep(.1)
if asked == "confirm":
    mouse("key", "y")
elif asked == "inline":
    click(cross_x, cy)
else:
    raise AssertionError(("close cross did not ask on busy tab", probe()))
wait(lambda p: p["total"] == first["total"] - 1, "close cross")
kitty("focus-tab", "--match", "id:" + str(order[0]))
kitty("launch", "--type=window", "sh")
time.sleep(.6)
if "pane" not in probe():
    kitty("action", "toggle_window_title_bars")
split = wait(lambda p: p["panes"][0] == 2 and "pane" in p, "split pane")
destination = split["spans"][1]
drag(*split["pane"], (destination[1] + destination[2]) // 2, cy)
wait(lambda p: p["panes"][:2] == [1, 2], "drop pane onto a tab")
click(21*s, cy)
wait(lambda p: p is None, "sidebar")
