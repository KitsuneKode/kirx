"""Private look.sh fixture and every-swap check. No real shell or agent."""
import base64
import hashlib
import json
import os
from pathlib import Path
import signal
import struct
import subprocess
import sys
import time


def writer():
    # A graphics placement, then changing text, both outside the card.
    home = Path.home()
    def resized(*_):
        with (home / "resized").open("a") as f:
            print(os.environ.get("KITTY_WINDOW_ID"), os.get_terminal_size(), file=f)
    signal.signal(signal.SIGWINCH, resized)
    data = base64.b64encode(bytes([41, 147, 211]) * 14 * 14).decode()
    print(f"\x1b[?25l\x1b_Ga=T,f=24,s=14,v=14,q=2;{data}\x1b\\", flush=True)
    # Keep the changing digit in the first column even when a wide page
    # covers the rest of this narrow pane. Leave the image on its own line.
    print("\n", flush=True)
    while True:
        value = int(time.monotonic()*10) % 10 if (home / "printing").exists() else 0
        print(f"\r{value}", end="", flush=True)
        time.sleep(.12)


if sys.argv[1:] == ["writer"]:
    writer()

from PIL import Image, ImageChops

sock, dest, theme, root, scene, xid, pid = sys.argv[1:]
out, root = Path(dest), Path(root)
frames = Path(os.environ["KMX_ABOVE_FRAMES"])
record = out / "record-frames"
control = bool(os.environ.get("SMOKE_ABOVE_CONTROL"))
prefix = f"{theme}-{scene}"


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def kitty(*args):
    return run("kitty", "@", "--to", sock, *args)


def x(*args):
    run("xdotool", *args)


def panes():
    return next(t for t in json.loads(kitty("ls"))[0]["tabs"] if t["is_active"])["windows"]


def active():
    return next(w["id"] for w in panes() if w["is_active"])


def snap(label):
    path = out / f"{prefix}-{label}.png"
    run("import", "-window", xid, path)
    return Image.open(path).convert("RGB")


def capture():
    with frames.open("rb") as f:
        while header := f.read(16):
            stamp, h, w = struct.unpack("dii", header)
            yield stamp, Image.frombytes("RGBA", (w, h), f.read(w*h*4), "raw", "RGBA", 0, -1)


def children():
    return set(Path(f"/proc/{pid}/task/{pid}/children").read_text().split())


origin = active()
start = snap("before")
W, H = start.size
scale = int(os.environ.get("KMX_DPI", 96)) / 96
grid = [(w["id"], w["columns"], w["lines"]) for w in panes()]
initial = children()
resized = root / "home/resized"
resized.unlink(missing_ok=True)
strip = (W//2-148, H//2-140, W//2+148, H//2+140)
bad = 0
ui_scale = round(scale * 8) / 8
opening_top = None
# While measuring, each PTY writes the SAME text. Compare all pixels including
# alpha, pane headers, pictures and the sidebar. Enable a live counter below.
for page, key in (("menu", None), ("palette", "ctrl+alt+v"), ("activity", "ctrl+alt+g"),
                  ("settings", "F6"), ("keys", "ctrl+alt+slash"), ("projects", "F7")):
    x("mousemove", *((100, round(92*scale)) if not key else (W-20, H-20)))
    time.sleep(.25)
    frames.write_bytes(b"")
    record.touch()
    time.sleep(.35)
    events = []
    actions = [(page, key)]
    if page == "palette":
        actions.extend([("typed", "a"), ("moved", "Down"), ("page", "Next"), ("short", "z")])
    actions.append((page+"-close", "Escape"))
    for label, chord in actions:
        events.append((label, time.monotonic()))
        if chord:
            x("key", chord)
        else:
            x("click", 3)
        time.sleep(.85 if label == page else .42)
        shot = snap(label)
        if label == page:
            # Software rendering under load can take seconds. Keep recording
            # across every poll, including a settle interval after first paint.
            for _ in range(16):
                if ImageChops.difference(shot, start).getbbox() and active() != origin:
                    break
                time.sleep(.16)
                shot = snap(label)
            time.sleep(.35)
            shot = snap(label)
        if label.endswith("-close"):
            continue
        # Independent of the reader's geometry report. A single leaked
        # header pixel outside the box changes this rectangle.
        bounds = ImageChops.difference(shot, start).getbbox()
        assert bounds, f"{label} never appeared"
        left, top, right, bottom = bounds
        if label == "menu":
            assert (left, top) == (100, round(92*scale)), bounds
            assert right - left == round(208 * ui_scale) and bottom - top == round(156 * ui_scale), bounds
        else:
            assert abs(left + right - W) <= 1, (label, bounds)
            if label == page:
                opening_top = top
                assert abs((top + bottom) / 2 - H * .45) <= 1, (label, bounds)
            assert top == opening_top and bottom <= H - round(16 * ui_scale), (label, bounds)

    record.unlink()
    time.sleep(.1)
    assert active() == origin and grid == [(w["id"], w["columns"], w["lines"]) for w in panes()]
    assert not resized.exists(), f"{page} sent SIGWINCH: {resized.read_text()}"
    batches = [[] for _ in range(len(events)+1)]
    images = {}
    for stamp, image in capture():
        digest = hashlib.sha256(image.tobytes()).digest()
        images.setdefault(digest, image)
        batches[sum(stamp >= t for _, t in events)].append((stamp, digest))
    assert all(batches), [len(b) for b in batches]
    if control and page == "palette":
        batches[2].insert(1, batches[0][-1])  # flash of uncovered panes
    for ((name, t), old, new) in zip(events, batches, batches[1:]):
        previous, current = old[-1][1], new[-1][1]
        changed = next(stamp for stamp, data in new if data == current)
        wrong = [data for stamp, data in new if data not in (previous, current) or (stamp > changed and data != current)]
        bad += len(wrong)
        print(f"{name}: {(changed-t)*1000:.1f} ms, {len(wrong)}/{len(new)} wrong", flush=True)
        for n, data in enumerate(dict.fromkeys(wrong)):
            images[data].save(out / f"{prefix}-{name}-wrong-{n}.png")
            print("  diff", *(ImageChops.difference(images[data], images[d]).convert("RGB").getbbox() for d in (previous, current)))
        assert current != previous, f"{name}: no change"
    if key:
        assert batches[-1][-1][1] == batches[0][-1][1], "panes changed after Esc"
assert bad == 0, "a swap showed an intermediate or stale frame"
assert not children() - initial, "a child remained after Esc"
(root / "home/printing").touch()
x("key", "ctrl+alt+v")
time.sleep(1.2)
opened = snap("live")
first = kitty("get-text", "--match", f"id:{origin}")
time.sleep(.3)
assert kitty("get-text", "--match", f"id:{origin}") != first
# Verify the picture and the printed line in the host, independently of its PTY.
l, t = json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py")))[0]["cells"][str(origin)][:2]
region = (l, t, l+100, t+round(108*scale))
assert ImageChops.difference(opened.crop(region), snap("printing").crop(region)).getbbox()
assert max(n for n, rgb in opened.crop(region).getcolors(20000) if rgb[2]-rgb[0] > 90) > 80
kitty("load-config")
time.sleep(.65)
assert snap("reload").crop(strip).tobytes() == opened.crop(strip).tobytes()
x("mousemove", W-20, H-20, "click", 1)
time.sleep(.4)
assert active() == origin, "outside click moved focus"
x("mousemove", 100, round(92*scale), "click", 3)
time.sleep(.7)
menu = snap("menu")
assert active() != origin, "right-click did not open the menu"
x("mousemove", 160, round(166*scale))
time.sleep(.3)
hover = snap("hover")
area = (110, round(100*scale), 230, round(226*scale))
assert menu.crop(area).tobytes() != hover.crop(area).tobytes(), "menu did not hover"
x("mousedown", 1)
time.sleep(.25)
pressed = snap("pressed")
assert pressed.crop(area).tobytes() != hover.crop(area).tobytes(), "missing pressed fill"
x("mousemove", W-20, H-20, "mouseup", 1)
time.sleep(.2)
assert active() != origin, "sliding off picked the row"
x("key", "Up")
time.sleep(.25)
assert snap("keyboard").crop(area).tobytes() != hover.crop(area).tobytes()
x("mousemove", 160, round(114*scale), "click", 1)
time.sleep(.6)
assert active() == origin, "menu click did not return to the tab"
(root / "home/printing").unlink()
x("mousemove", W-20, H-20)
time.sleep(.35)
# Switch pages using the actual shortcuts. The same top and reader survive.
x("key", "ctrl+alt+v")
time.sleep(1.3)
reader = active()
box = ImageChops.difference(snap("reopened"), start).getbbox()
x("key", "ctrl+alt+slash")
time.sleep(.6)
assert active() == reader != origin, "switched readers"
assert ImageChops.difference(snap("switched"), start).getbbox()[1] == box[1], "page jump"
x("windowsize", xid, W-140, H-70)
time.sleep(.9)
narrow = snap("narrow")
assert active() == reader and narrow.size == (W-140, H-70)
x("key", "Escape")
time.sleep(.5)
resize_box = ImageChops.difference(narrow, snap("narrow-closed")).getbbox()
assert resize_box and abs(resize_box[0]+resize_box[2]-narrow.width) <= 1, resize_box
assert active() == origin
x("windowsize", xid, W, H)
time.sleep(.7)
x("key", "--delay", 12, "ctrl+alt+v", "ctrl+alt+v", "ctrl+alt+v")
time.sleep(1.4)
assert len(panes()) == len(grid)+1 and active() != origin, "rapid toggle stacked or lost a reader"
snap("rapid")
x("key", "Escape")
time.sleep(.5)
assert active() == origin and len(panes()) == len(grid)

# A lower pane's native title padding can put a second focus line in
# the pane above. Opening the reader must change only its own rectangle.
if len(grid) == 4:
    last = grid[-1][0]
    kitty("focus-window", "--match", f"id:{last}")
    time.sleep(.45)
    baseline = snap("last-pane")
    x("key", "ctrl+alt+v")
    time.sleep(1.4)
    bounds = ImageChops.difference(baseline, snap("last-pane-palette")).getbbox()
    assert bounds and abs(bounds[0] + bounds[2] - W) <= 1, bounds
    assert abs(bounds[1] + bounds[3] - .9 * H) <= 2, bounds
    x("key", "Escape")
    time.sleep(.4)
    assert active() == last and baseline.tobytes() == snap("last-pane-back").tobytes()
    kitty("focus-window", "--match", f"id:{origin}")
    time.sleep(.35)

# The three icon buttons are shader-only, no CPU hover or polling.
bar_right = json.loads((out / f"{prefix}.json").read_text())[0]["cards"]["1"][0][0] - round(8 * scale)
buttons = (round(23 * ui_scale), bar_right - round(55 * ui_scale), bar_right - round(23 * ui_scale))
cy = round(22 * ui_scale)
x("mousemove", W-20, H-20)
time.sleep(.2)
rest = snap("rest")
for n, cx in enumerate(buttons):
    x("mousemove", cx, cy)
    time.sleep(.2)
    over = snap(f"button-{n}")
    box = (cx-10, cy-10, cx+10, cy+10)
    assert rest.crop(box).tobytes() != over.crop(box).tobytes(), ("missing button hover", n)
    x("mousedown", 1)
    time.sleep(.2)
    down = snap(f"button-{n}-pressed")
    assert over.crop(box).tobytes() != down.crop(box).tobytes(), ("missing button press", n)
    x("mousemove", 70, H-20, "mouseup", 1)
    time.sleep(.25)
    assert active() == origin, "sliding off opened a page"

# At the right-hand corners there is no tab to right-click. Exercise the same
# placement entry point with synthetic coordinates and no header atlas.
if os.environ.get("ABOVE_CORNERS"):
    (root / "world/state/cards-on").unlink()
    kitty("load-config")
    # Wait for the cards to go, then for two equal pictures: a fixed delay is too short on a busy machine.
    baseline = rest
    for _ in range(40):
        time.sleep(.25)
        previous, baseline = baseline, snap("no-cards")
        if ImageChops.difference(baseline.crop(strip), rest.crop(strip)).getbbox() and baseline.tobytes() == previous.tobytes():
            break
    else:
        raise AssertionError("pane cards never went away")
    for name, px, py in (("tl", 1, 1), ("tr", W-1, 1), ("bl", 1, H-1), ("br", W-1, H-1)):
        kitty("kitten", Path(__file__).resolve().parents[1] / "python/modal-kit.py",
              "tab", 1, "--pointer", px, py)
        time.sleep(.8)
        bounds = ImageChops.difference(baseline, snap("corner-"+name)).getbbox()
        assert bounds and bounds[2]-bounds[0] == round(208 * ui_scale) and bounds[3]-bounds[1] == round(156 * ui_scale), bounds
        assert abs(bounds[0 if px == 1 else 2] - px) <= 9 and abs(bounds[1 if py == 1 else 3] - py) <= 9, bounds
        x("key", "Escape")
        time.sleep(.35)
        assert active() == origin
print("PASS: frames, live graphics, keys, hover, menu, outside click, reload, resize, rapid toggle, grids and focus")
