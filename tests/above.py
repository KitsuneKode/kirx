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
    signal.signal(signal.SIGWINCH, lambda *_: (home / "resized").touch())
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
        time.sleep(1.1 if label == page else .42)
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
    assert not resized.exists(), "a pane received SIGWINCH"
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
x("key", "Up")
time.sleep(.25)
assert snap("keyboard").crop(area).tobytes() != hover.crop(area).tobytes()
x("mousemove", 160, round(114*scale), "click", 1)
time.sleep(.6)
assert active() == origin, "menu click did not return to the tab"
print("PASS: frames, live graphics, keys, hover, menu, outside click, reload, grids and focus")
