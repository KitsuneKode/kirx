"""Driven only inside look.sh's isolated rail-8 scene."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

sock, directory, theme, pid = sys.argv[1:]
out = Path(directory)


def kitty(*cmd):
    return subprocess.check_output(["kitty", "@", "--to", sock, *cmd])


def pointer(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def probe():
    kitty("kitten", str(Path(__file__).with_name("probe_pxbar.py")), str(out / "rail.json"))
    data = json.loads((out / "rail.json").read_text())
    return data["windows"][str(data["os_window_id"])]


def profile(action):
    return kitty("kitten", str(Path(__file__).with_name("probe_rail_sweep.py")), action)


def cpu():
    return sum(map(int, Path(f"/proc/{pid}/stat").read_text().split()[13:15])) / os.sysconf("SC_CLK_TCK")


def bench():
    frames = out / "resize.frames"
    frames.unlink(missing_ok=True)
    record = out / "record-frames"
    start, tick = time.monotonic(), cpu()
    time.sleep(10)
    print("idle CPU %", round(100 * (cpu() - tick) / (time.monotonic() - start), 2), flush=True)
    assert profile("start").strip() == b"armed"
    record.touch()
    start, tick = time.monotonic(), cpu()
    pointer(*[v for i in range(300) for v in ("mousemove", 18, 60 + (i * 9) % 300, "sleep", ".016")])
    elapsed, used = time.monotonic() - start, cpu() - tick
    record.unlink()
    calls = json.loads(profile("stop"))
    print("calls and thread CPU ms", {k: (n, round(ns / 1e6, 3)) for k, (n, ns) in calls.items()})
    (out / "sweep.json").write_text(json.dumps(calls))
    stamps = list(map(float, frames.read_text().splitlines()))
    gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])]
    print("sweep CPU %", round(used * 100 / elapsed, 2), "swaps", len(stamps),
          "interval ms median/p95", statistics.median(gaps), statistics.quantiles(gaps, n=20)[-1])


if os.environ.get("KMX_RAIL_BENCH"):
    bench()
    sys.exit()

from PIL import Image, ImageChops, ImageGrab, features  # noqa: E402


def screen():
    if features.check("xcb"):
        return ImageGrab.grab(xdisplay=os.environ["DISPLAY"])
    import io
    return Image.open(io.BytesIO(subprocess.check_output(["import", "-window", "root", "png:-"]))).convert("RGB")


def until(label, predicate, timeout=5):
    start = time.monotonic()
    while not predicate():
        assert time.monotonic() - start < timeout, label
        time.sleep(.03)


def geometry():
    return json.loads(kitty("kitten", str(Path(__file__).with_name("probe_card_geometry.py"))))[0]


def tabs():
    return {t["id"]: [w["id"] for w in t["windows"]] for t in json.loads(kitty("ls"))[0]["tabs"]}


def menu():
    return json.loads(kitty("kitten", str(Path(__file__).with_name("probe_open.py"))))["menu"]


def active():
    return next(w["id"] for t in json.loads(kitty("ls"))[0]["tabs"] if t["is_active"]
                for w in t["windows"] if w["is_active"])


def rows():
    return [h for h in probe()["hits"] if h[0] == "tab"]


def center(row):
    return (row[1] + row[2]) // 2


def cross(row):
    return x + round(scale * 12), row[1] + round(scale * 9)


state = probe()
scale, width = state["scale"], state["right"]
first, second, shell, unknown, *rest = rows()
assert len(rest) == 4
x, y = width // 2, center(second)
original, before, focused = geometry(), tabs(), active()
assert not original["errors"], original["errors"]
base = screen()
box = width, 0, *base.size


def changed():
    return ImageChops.difference(base.crop(box), screen().crop(box)).getbbox()


def changed_rail(row):
    # Kitty composites the whole window. Only the hovered row may differ
    # from its resting pixels, even after switching to another tab.
    bar = (0, 0, width, base.height)
    diff = ImageChops.difference(screen().crop(bar), base.crop(bar)).getbbox()
    assert diff and diff[1] >= row[1] and diff[3] <= row[2], (diff, row)


pointer("mousemove", x, y)
time.sleep(.14)
assert not changed(), "opened before dwell"
until("no preview on the second row", changed)
changed_rail(second)
screen().save(out / f"{theme}-peek.png")
assert 47 <= width / scale <= 56, (width, scale)
assert all(37 <= (r[2] - r[1]) / scale <= 41 for r in rows())
assert active() == focused and tabs() == before
assert geometry()["cells"] == original["cells"]
assert probe()["ms"] == state["ms"], "hover published the bar again"
pointer("mousemove", x, center(first))
until("new dwell on adjacent row", lambda: (diff := changed()) and diff[1] < y - 25 * scale, .33)
changed_rail(first)
screen().save(out / f"{theme}-stack.png")
pointer("key", "Shift_L")
until("key did not dismiss", lambda: not changed())
for offset, action in enumerate((("click", 4), ("mousemove", width + 80, y))):
    pointer("mousemove", x + offset, y)
    until("preview did not return", changed)
    pointer(*action)
    until("preview did not close", lambda: not changed())
assert active() == focused and tabs() == before
print("PASS: dwell, immediate switch, no focus, motion, key and wheel dismissal", flush=True)

# A gap opens the sidebar's own menu, never kitty's empty-space action.
pointer("mousemove", x, (first[2] + second[1]) // 2, "click", 3)
until("no sidebar menu over the gap", lambda: "Compact" in menu().get("labels", ()))
pointer("key", "Escape")
until("the sidebar menu stayed", lambda: not menu() and tabs() == before)
# One rule for the cross and the middle button: a program that still runs is asked about first.
for row, at, button in ((unknown, cross(unknown), 1), (shell, (x, center(shell)), 2)):
    pointer("mousemove", *at, "click", button)
    until("no question before a program ends", lambda: "running" in str(menu().get("said")))
    assert tabs().keys() == before.keys()
    pointer("key", "y")
    del before[row[3]]
    until("the row under the pointer did not close", lambda: tabs() == before)
print("PASS: gap, close cross and middle click", flush=True)

# Drag one actual pane by its native title to the centre of a different tab.
wid = before[first[3]][-1]
l, t, r, b = geometry()["cards"][str(wid)][1]
sx, sy = (l + r) // 2, (t + b) // 2
pointer("mousemove", sx, sy, "sleep", ".35", "mousedown", 1, "sleep", ".35")
for i in range(1, 10):
    pointer("mousemove", sx + (x - sx) * i // 9, sy + (y - sy) * i // 9, "sleep", ".16")
pointer("sleep", ".45", "mouseup", 1)
time.sleep(.65)
until("drop missed its row", lambda: wid in tabs().get(second[3], []))
assert len(tabs()) == len(before)
print("PASS: drag onto the drawn second row", flush=True)
for font in ("14", "10.5"):
    kitty("set-font-size", font)
    time.sleep(.6)
    cw = geometry()["cell"][0]
    actual = probe()["right"]
    assert actual % cw == 0 and actual <= 56 * scale and actual + cw > 48 * scale, (cw, actual)
print("PASS: font changes refit the viewport", flush=True)

# A busy agent: the question, and its Cancel keeps every pane.
busy = next(h for h in rows() if h[3] == first[3])
before = tabs()
pointer("mousemove", *cross(busy), "click", 1)
until("busy close did not ask", lambda: "working" in str(menu().get("said")))
screen().save(out / f"{theme}-question.png")
pointer("key", "Escape")
until("Cancel lost a pane", lambda: not menu() and tabs() == before)
print("PASS: question and cancel", flush=True)
# The row under the pointer lights up and shows its cross at every window width. At 2 of 5 light ones it did not, and a click still closed.
window = subprocess.check_output(["xdotool", "getwindowfocus"], text=True).strip()
for wide in (1000, 1074, 1111, 1148, 1222):
    pointer("windowsize", window, wide, base.height, "mousemove", width + 300, y, "sleep", ".3")
    row = rows()[0]
    corner = (*[round(v - 6 * scale) for v in cross(row)], *[round(v + 6 * scale) for v in cross(row)])
    rest = screen().crop(corner)
    pointer("mousemove", x, center(row))
    until(f"no cross under the pointer, {wide} px", lambda: ImageChops.difference(rest, screen().crop(corner)).getbbox(), 2)
print("PASS: the cross shows at every window width", flush=True)
(out / "compact.ok").touch()
