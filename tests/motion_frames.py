"""Every swap, in order. Reuse look.sh's isolated socket and GLX audit shim."""
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time

if sys.argv[1:] == ["writer"]:
    print("\033[?25l", end="", flush=True)
    time.sleep(240)
    sys.exit()

from PIL import Image, ImageChops

sock, folder, theme, root, scene, xid, pid = sys.argv[1:]
out = Path(folder)
frames = Path(os.environ["KMX_ABOVE_FRAMES"])
record = out / "record-frames"
probe = Path(__file__).with_name("motion_probe.py")
baseline = os.environ.get("KMX_BASELINE")


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def geometry():
    return json.loads(rc("kitten", probe.with_name("probe_card_geometry.py")))[0]


def x(*args):
    run("xdotool", *args)


def capture():
    with frames.open("rb") as f:
        while header := f.read(16):
            stamp, h, w = struct.unpack("dii", header)
            yield stamp, Image.frombytes("RGBA", (w, h), f.read(w*h*4), "raw", "RGBA", 0, -1)


def strip(name, shots, box=None):
    images = [im.crop(box) if box else im.copy() for _, im in shots]
    for im in images:
        im.thumbnail((300, 190))
    w, h = images[0].size
    n = min(5, len(images))
    result = Image.new("RGB", (n*(w+2), ((len(images)+n-1)//n)*(h+2)))
    for i, im in enumerate(images):
        result.paste(im, ((i%n)*(w+2), (i//n)*(h+2)))
    result.save(out / f"{theme}-{name}.png")


def idle():
    frames.write_bytes(b"")
    record.touch()
    time.sleep(2)
    record.unlink()
    count = sum(1 for _ in capture())
    print("idle swaps / 2s", count, flush=True)
    if count:
        failures.append("idle")


def cadence():
    """Swap completions on the private display, not physical scan-out."""
    log = Path(os.environ["KMX_PRESENT_LOG"])
    hz = int(os.environ["KMX_HZ"])
    period = 1000 / hz
    samples = []
    for wid in (dest, source, dest, source):
        l, t, r, b = base["cards"][wid][0]
        x("mousemove", (l+r)//2, (t+b)//2)
        time.sleep(.15)
        log.write_text("")
        record.touch()
        start = time.monotonic()
        x("mousedown", 1, "mouseup", 1)
        time.sleep(.45)
        record.unlink()
        stamps = [(float(line)-start)*1000 for line in log.read_text().splitlines()]
        assert len(stamps) >= 3, (hz, stamps)
        intervals = [b-a for a, b in zip(stamps, stamps[1:])]
        missed = sum(max(0, round(gap/period)-1) for gap in intervals)
        samples.append(dict(swaps_ms=stamps, intervals_ms=intervals, missed=missed))
        print(hz, "Hz budget, intervals ms", [round(v, 2) for v in intervals], "missed", missed, flush=True)
    log.write_text("")
    record.touch()
    time.sleep(2)
    record.unlink()
    assert not log.read_text(), "idle swaps after focus"
    (out / f"{hz}-present.json").write_text(json.dumps(samples, indent=2))


def soak():
    """Five batches of real focus reversals after a warm-up. Count accepted
    focus events, not attempted clicks, and measure private pages at rest."""
    base = geometry()
    points = [((l+r)//2, (t+b)//2) for wid, ((l, t, r, b), *_) in base["cards"].items()]
    x("mousemove", *points[0], "click", 1)
    time.sleep(.25)
    count = int(rc("kitten", probe, "count"))
    samples = []
    for batch in range(6):
        sequence = []
        for i in range(100):
            sequence.extend(("mousemove", *points[1-i%2], "mousedown", 1, "mouseup", 1, "sleep", ".036"))
        x(*sequence)
        time.sleep(.4)
        seen = int(rc("kitten", probe, "count")) - count
        assert seen == 100*(batch+1), seen
        pages = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        # File-backed pages change from private to shared when a second
        # process uses the same libraries. Track heap growth independently.
        counters = {line.split(":")[0]: int(line.split()[1]) for line in pages if line.startswith(
            ("Private_Clean:", "Private_Dirty:", "Anonymous:", "Rss:"))}
        samples.append(counters["Anonymous"])
        print("warmup +", batch*100, "KiB", counters, flush=True)
    assert max(samples) - min(samples) < 4096, samples
    idle()


def measure(name, act, duration=.54, box=None):
    frames.write_bytes(b"")
    record.touch()
    rc("kitten", probe, *(("arm",) if not baseline else ()))
    time.sleep(.14)
    start = time.monotonic()
    act()
    if name in ("keyboard-card", "menu", "search"):
        # Keep recording through startup. On a busy software renderer the
        # reader may still be loading at the first comparison deadline.
        deadline = start + 8
        while not geometry()["menu_ready"]:
            assert time.monotonic() < deadline, name+" never opened"
            time.sleep(.08)
    time.sleep(duration)
    end = time.monotonic()
    events = json.loads(rc("kitten", probe, "static"))
    time.sleep(.2)
    record.unlink()
    shots = list(capture())
    assert shots[0][0] < start and shots[-1][0] > end, name
    static = shots[-1][1]
    if shots[-2][1].tobytes() != static.tobytes():
        failures.append(name+" did not settle")
    distinct = []
    for stamp, im in shots:
        if not distinct or ImageChops.difference(im, distinct[-1][1]).getbbox(alpha_only=False):
            distinct.append((stamp, im))
    # Classify every swap, including repetitions of the previous picture.
    # The two deliberately requested repaints bracket the actual action.
    before = shots[0][1].tobytes()
    final = static.tobytes()
    rows = []
    for stamp, im in shots:
        if start <= stamp < end:
            pixels = im.tobytes()
            state = "final" if pixels == final else "old" if pixels == before else "intermediate"
            rows.append((round((stamp-start)*1000), state))
    marks = [(kind, round((stamp-start)*1000)) for kind, stamp in events]
    report[name] = dict(swaps=rows, events=marks)
    if name in ("key", "tab", "toggle", "close", "close-tab", "dismiss", "keyboard-card"):
        if any(tag != "cancel" for tag, _ in events) or len(distinct) != 2:
            failures.append(name+" unexpected animation or stale frame")
    # The layout can precede PTY content. Motion must not insert a
    # second intermediate picture or fire a transition on either launch.
    if name in ("new", "split") and not baseline and (events or len(distinct) > 3):
        failures.append(name+" extra startup frame")
    if name in ("menu", "search") and not baseline:
        if any(kind == "open" and ms > 105 for kind, ms in marks):
            failures.append(name+" animated after startup budget")
        if not any(kind == "open" for kind, _ in marks) and any(state == "intermediate" for _, state in rows):
            failures.append(name+" extra frame while opening")
    if name == "eight" and sum(kind == "row" for kind, _ in events) != 1:
        failures.append("expected one pulse for eight changes")
    if name == "focus" and os.environ.get("SMOKE_MOTION_CONTROL"):
        distinct = [distinct[0], distinct[-1]]
    if name in ("focus", "drag", "retarget", "sidebar", "land", "minimise", "restore", "waiting", "done", "error", "eight") and not baseline:
        # Count actual visual states in the affected region. The firing of
        # a shader event alone says nothing about the pixels it produced.
        if not events:
            failures.append(name+" missing shader event")
        if name == "focus":
            # The outline and solid text marker should both increase in
            # contrast on the right, and lose it on the left.
            for px, py in ((l, y), (base["cells"][dest][0]+3, base["cells"][dest][1]+3),
                           (base["cards"][source][0][2]-1, y)):
                levels = [im.getpixel((px, py))[0] for _, im in distinct]
                if len(set(levels)) < 3 or levels != sorted(levels, reverse=levels[-1] < levels[0]):
                    failures.append(f"focus {px, py} jumped {levels}")
        seen = {im.crop(box).tobytes() for _, im in distinct}
        if len(seen) < 3:
            failures.append(name+" missing middle frame")
    print(name, "swaps", len(rows), marks, "changes (ms)", [round((t-start)*1000) for t, _ in distinct[1:]], flush=True)
    strip(name, distinct, box)
    if box:
        strip(name+"-full", distinct)
    if failures and os.environ.get("SMOKE_MOTION_CONTROL"):
        raise AssertionError(failures)
    return distinct


failures = []
report = {}
rc("goto-layout", "splits")
time.sleep(.55)
base = geometry()
assert len(base["cards"]) == 2 and not base["errors"], base
source, dest = sorted(base["cards"], key=lambda key: base["cards"][key][0][0])
l, t, r, b = base["cards"][dest][0]
y = (t+b)//2
x("mousemove", l+40, y)
time.sleep(.4)
if os.environ.get("KMX_PRESENT_LOG"):
    cadence()
    sys.exit()
idle()
measure("focus", lambda: x("mousedown", 1, "mouseup", 1), box=(l-36, t, l+120, t+92))
measure("key", lambda: x("key", "ctrl+alt+1"))
measure("tab", lambda: x("key", "alt+2"))
x("key", "alt+1")
time.sleep(.45)
measure("new", lambda: rc("launch", "--cwd", str(Path(root)/"home/code/api"), "--type=tab", "sh", "-c", "printf 'New tab'; exec sleep 120"))
measure("close-tab", lambda: rc("close-tab"))
split = measure("split", lambda: rc("launch", "--location=vsplit", "sh", "-c", "printf 'New pane'; exec sleep 120"))
closed = measure("close", lambda: rc("close-window"))
# A transient shell may require kitty's slow process fallback. Its cached
# icon must be gone in the very first picture of the surviving pane.
tab = next(h for h in base["bands"] if h[0] == "tab")
tile = (16, tab[2]+6, 36, tab[2]+26)
if not baseline:
    assert split[0][1].crop(tile).tobytes() == closed[-1][1].crop(tile).tobytes(), "stale program after close"
del split, closed
measure("toggle", lambda: x("key", "ctrl+alt+backslash"))
x("mousemove", 36, 22, "click", 1)
time.sleep(.45)
x("mousemove", 100, 92)
time.sleep(.3)
measure("menu", lambda: x("click", 3), 1.1)
measure("dismiss", lambda: x("key", "Escape"))
# Keep the keyboard baseline clear of the menu row. Hiding the pointer
# over its close button is a distinct sidebar change before the card opens.
x("mousemove", l+40, y)
time.sleep(.3)
measure("keyboard-card", lambda: x("key", "ctrl+alt+v"), 1.1)
x("key", "Escape")
time.sleep(.5)
sx, sy = rc("kitten", probe, "search").split()
x("mousemove", sx, sy)
time.sleep(.2)
measure("search", lambda: x("click", 1), 1.2)
x("key", "Escape")
# Park over unadorned text. Kitty hiding the pointer on a toolbar
# otherwise removes its hover during the independent static repaint.
x("mousemove", l+40, y)
time.sleep(.5)
if baseline:
    (out / f"{theme}-frames.json").write_text(json.dumps(report, indent=2))
    print("baseline", failures)
    sys.exit(bool(failures))

base = geometry()
left = base["left"]
source, dest = sorted(base["cards"], key=lambda key: base["cards"][key][0][0])
l, t, r, b = base["cards"][dest][0]
y = (t+b)//2
band = next(h for h in base["bands"] if h[0] == "tab" and h[1] != 1)

buttons = dict(base["cards"][dest][2])
a, c, d, e = buttons["minimise"]
x("mousemove", (a+d)//2, (c+e)//2)
time.sleep(.2)
minimised = measure("minimise", lambda: x("click", 1), box=(0, 44, left, 220))
rest = next(h for h in geometry()["bands"] if h[0] == "restore")
x("mousemove", 55, (rest[2]+rest[3])//2)
time.sleep(.2)
restored = measure("restore", lambda: x("click", 1), box=(0, 44, left, 220))


def contrast(name, shots, row):
    # Exclude icons and the fade at the ends. Measure the most opaque
    # glyph pixel against the adjacent surface on every changed frame.
    import kittymux_theme as theme_colors

    def ratio(im):
        area = im.crop((55, row[2]+4, left-48, row[3]-4)).convert("RGB")
        colors = [theme_colors.luminance(r*65536 + g*256 + b) for _, (r, g, b) in area.getcolors(65536)]
        return (max(colors)+.05)/(min(colors)+.05)
    levels = [ratio(im) for _, im in shots[1:]]
    report[name]["contrast"] = [round(v, 3) for v in levels]
    if name in ("minimise", "restore"):
        rim = [im.getpixel((left//2, row[2]))[:3] for _, im in shots[1:]]
        delta = max(abs(c - d) for rgb in rim for c, d in zip(rgb, rim[-1]))
        report[name]["peak_lift"] = delta
        if delta > 30:
            failures.append(f"{name} lift too bright: {delta} levels")
    if min(levels) < levels[-1] - .01 or min(levels) < 4.5:
        failures.append(f"{name} contrast fell to {min(levels):.2f} from {levels[-1]:.2f}")


sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
base = geometry()
contrast("minimise", minimised, rest)
contrast("restore", restored, next(h for h in base["bands"] if h[0] == "tab"))
a, c, d, e = base["cards"][source][1]
sx, sy = (a+d)//2, (c+e)//2
x("mousemove", sx, sy, "mousedown", 1, "mousemove", sx+35, sy)
time.sleep(.33)
measure("drag", lambda: x("mousemove", r-25, y), box=(l, y-32, r, y+32))
measure("retarget", lambda: x("mousemove", l+25, y), box=(l, y-32, r, y+32))
measure("sidebar", lambda: x("mousemove", 34, (band[2]+band[3])//2), box=(0, band[2], left, band[3]))
x("mousemove", r-25, y)
time.sleep(.24)
measure("land", lambda: x("mouseup", 1), box=(l, t, r, t+96))
idle()
x("mousemove", l+40, y)
for _ in range(7):
    rc("launch", "--type=tab", "--keep-focus", "sleep", "120")
time.sleep(.4)


def fixture(mode):
    rc("kitten", probe, "rows", mode)


fixture("idle")
time.sleep(.25)
bands = [h for h in geometry()["bands"] if h[0] == "tab"]
assert len(bands) == 9, bands
row = bands[1]
for mode in ("waiting", "done", "error", "eight"):
    if mode == "eight":
        fixture("working")
        time.sleep(.3)
    shots = measure(mode, lambda: fixture(mode), box=(0, row[2], left, bands[-1][3] if mode == "eight" else row[3]))
    contrast(mode, shots, row)

fixture("title")
time.sleep(.3)


def hover():
    x("mousemove", 90, (row[2]+row[3])//2)
    time.sleep(1.85)
    x("mousemove", l+40, y)


title = measure("title", hover, .4, box=(0, row[2], left, row[3]))
if len(title) < 6 or title[-1][1].tobytes() != title[0][1].tobytes():
    failures.append("title did not slide and reset")
else:
    moving = [im for _, im in title[1:-1]]
    mark = left-32, row[2], left, row[3]
    if len({im.crop(mark).tobytes() for im in moving}) != 1:
        failures.append("title moved the end mark")
    delay = title[2][0]-title[1][0]
    if not .48 <= delay <= .9:
        failures.append(f"title dwell {delay:.3f}")
    # Compare central ink one second apart. Neither edge fade enters this crop.
    initial, later = moving[0], moving[-1]
    crop = 85, row[2]+4, 145, row[3]-4
    def error(dx):
        shifted = (crop[0]+dx, crop[1], crop[2]+dx, crop[3])
        return sum(ImageChops.difference(initial.crop(shifted), later.crop(crop)).convert("L").tobytes())
    distance = min(range(70), key=error)
    speed = distance/(title[-2][0]-title[1][0]-.6)
    report["title"].update(dwell=round(delay, 3), speed=round(speed, 1))
    if not 31 <= speed <= 49:
        failures.append(f"title speed {speed:.1f}")
    strip("title", [title[0], *title[1:-1:max(1, len(title)//8)], title[-2], title[-1]], (0, row[2], left, row[3]))
idle()
(out / f"{theme}-frames.json").write_text(json.dumps(report, indent=2))
if os.environ.get("MOTION_SOAK"):
    soak()
assert not failures, failures
