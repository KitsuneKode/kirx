"""Driven only inside look.sh's isolated rail-8 scene."""
import json
import math
import os
from pathlib import Path
import statistics
import subprocess
import sys
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from kittymux_atlas import margin  # noqa: E402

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


def disk(row):
    return min(width / 2 + scale * 12, width - margin(width, scale) - scale * 8), row[1] + scale * 9


def cross(row):
    return tuple(map(round, disk(row)))


def whole(row):
    """Is the close button a whole disk? Its two halves mirror each other, and it is not the bar that does."""
    cx, cy = disk(row)
    r = 7 * scale
    left, top = math.ceil(cx - r), math.ceil(cy - r)
    button = screen().convert("RGB").crop((left, top, math.floor(cx + r), math.floor(cy + r)))
    diff = ImageChops.difference(button, button.transpose(Image.Transpose.FLIP_LEFT_RIGHT)).load()
    round_ = [(i, j) for i in range(button.width) for j in range(button.height)
              if (left + i + .5 - cx) ** 2 + (top + j + .5 - cy) ** 2 < (r - scale) ** 2]
    return max(max(diff[at]) for at in round_) < 40 and len({button.getpixel(at) for at in round_}) > 2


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


def report(tab, state, message, kind=""):
    """An agent's own report (OSC 7501), written to its terminal as the agent would."""
    import base64
    pane = next(w for t in json.loads(kitty("ls"))[0]["tabs"] if t["id"] == tab for w in t["windows"])
    said = base64.b64encode(message.encode()).decode().rstrip("=")
    name = os.path.basename(pane["foreground_processes"][0]["cmdline"][0])
    with open(f"/proc/{pane['pid']}/fd/1", "w") as tty:
        tty.write(f"\033]7501;state={state}:app={name}{kind and ':kind=' + kind}:msg={said}\033\\")


# The card stays over another tab's news, and follows its own tab's.
pointer("mousemove", x, y)
until("preview did not return", changed)
time.sleep(.2)
card, drawn = screen().crop(box), probe()["ms"]
report(rest[0][3], "error", "Tests failed")
start, gone = time.monotonic(), 0
while probe()["ms"] == drawn or time.monotonic() - start < 2:
    assert time.monotonic() - start < 8, "the other tab's report never reached the bar"
    gone += not changed()
assert not gone and not ImageChops.difference(card, screen().crop(box)).getbbox(), f"another tab's news closed or changed the card ({gone})"
report(second[3], "blocked", "Delete the old region too?", "permission")
until("the card kept its tab's old words", lambda: changed() and ImageChops.difference(card, screen().crop(box)).getbbox(), 8)
screen().save(out / f"{theme}-peek-new.png")
pointer("mousemove", width + 80, y)
until("preview did not close", lambda: not changed())
# A pane behind the first one gets another name: no row in the bar says so, the open card does.
pointer("mousemove", x, center(first))
until("preview did not return", changed)
time.sleep(.2)
card = screen().crop(box)
behind = next(t for t in json.loads(kitty("ls"))[0]["tabs"] if t["id"] == first[3])["windows"][1]
with open(f"/proc/{behind['pid']}/fd/1", "w") as tty:
    tty.write("\033]2;Write the docs\033\\")
until("the card kept a pane's old name", lambda: changed() and ImageChops.difference(card, screen().crop(box)).getbbox(), 8)
pointer("mousemove", width + 80, y)
until("preview did not close", lambda: not changed())
print("PASS: the card stays over another tab's news and follows its own", flush=True)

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
for font in ("14", "24.1", "10.5"):          # the second leaves two cells, the narrowest rail
    kitty("set-font-size", font)
    time.sleep(.6)
    cw = geometry()["cell"][0]
    actual = probe()["right"]
    assert actual % cw == 0 and actual <= 56 * scale and actual + cw > 48 * scale, (cw, actual)
    x, width = actual // 2, actual
    row = rows()[1]
    pointer("mousemove", x, center(row))
    until(f"the close button is cut off in a rail of {actual} px", lambda: whole(row))
    pointer("mousemove", width + 80, y)
print("PASS: font changes refit the viewport, and the close button is whole in each", flush=True)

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
# And a program in a split hears of each width once: the cards fitted its pane to the window's old edge first, then again.
sizes = out / "sizes"
kitty("launch", "--location=vsplit", "--keep-focus", sys.executable, "-c", """import os, signal, sys
def say(*_):
    with open(sys.argv[1], "a") as f: print(*os.get_terminal_size(), file=f)
signal.signal(signal.SIGWINCH, say)
say()
while True: signal.pause()""", str(sizes))


def quiet(seconds=.3, timeout=5):
    """What the program has heard, once it has heard nothing new for a moment."""
    start = last = time.monotonic()
    said = None
    while time.monotonic() - last < seconds:
        assert time.monotonic() - start < timeout, "the program is resized again and again"
        if (now := sizes.read_text().splitlines()) != said:
            said, last = now, time.monotonic()
        time.sleep(.02)
    return said


until("the split never started", lambda: sizes.exists() and sizes.read_text())
for wide in (1000, 1074, 1111, 1148, 1222):
    heard = len(quiet())
    pointer("windowsize", window, wide, base.height, "mousemove", width + 300, y, "sleep", ".3")
    until(f"{wide} px: the program never heard of it", lambda: len(sizes.read_text().splitlines()) > heard)
    row = rows()[0]
    corner = (*[round(v - 6 * scale) for v in cross(row)], *[round(v + 6 * scale) for v in cross(row)])
    rest = screen().crop(corner)
    pointer("mousemove", x, center(row))
    until(f"no cross under the pointer, {wide} px", lambda: ImageChops.difference(rest, screen().crop(corner)).getbbox(), 2)
    heard = quiet()[heard:]
    assert len(heard) == 1, f"{wide} px: a program in a split was resized {len(heard)} times: {heard}"
print("PASS: the cross shows at every window width, and each width resizes a program once", flush=True)
(out / "compact.ok").touch()
