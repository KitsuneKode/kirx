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


def until(label, good, picture=None, *, wait=8):
    """Look until `good` holds, with a deadline: a fixed delay is too short on a busy machine."""
    deadline = time.monotonic() + wait
    while True:
        seen = snap(picture) if picture else None
        if good(seen) if picture else good():
            return seen
        assert time.monotonic() < deadline, label
        time.sleep(.1)


def steady(name, box=None, unlike=None):
    """The picture once two in a row agree inside `box` and differ there from `unlike`."""
    last = None

    def good(p):
        nonlocal last
        ok = last is not None and p.size == last.size and not differs(p, last, box) and (unlike is None or differs(p, unlike, box))
        last = p
        return ok
    return until(f"{name}: no steady picture" + (" that differs from the one before" if unlike else ""), good, name)


def differs(a, b, box=None):
    """Where two pictures differ by more than one level of 255. An open card moves the header text to a second copy,
    and software graphics may round one pixel of it the other way (87 to 88 on GitHub's machine)."""
    if box:
        a, b = a.crop(box), b.crop(box)
    d = ImageChops.difference(a, b).point(lambda v: 255 if v > 1 else 0)
    return d.getbbox(alpha_only=False)


def capture():
    with frames.open("rb") as f:
        while header := f.read(16):
            stamp, h, w = struct.unpack("dii", header)
            yield stamp, Image.frombytes("RGBA", (w, h), f.read(w*h*4), "raw", "RGBA", 0, -1)


def children():
    """kitty's children and the cards the waiting program made, without that program."""
    def of(p):
        try:
            return set(Path(f"/proc/{p}/task/{p}/children").read_text().split())
        except OSError:
            return set()

    def waits(p):
        try:
            return b"kittymux_warm.serve" in Path(f"/proc/{p}/cmdline").read_bytes()
        except OSError:
            return False
    parents = {c for c in of(pid) if waits(c)}
    return of(pid) - parents | {card for p in parents for card in of(p)}


origin = active()
start = snap("before")
W, H = start.size
scale = int(os.environ.get("KMX_DPI", 96)) / 96
bar_right = json.loads((out / f"{prefix}.json").read_text())[0]["cards"]["1"][0][0] - round(8 * scale)
cx = (bar_right + W) // 2
grid = [(w["id"], w["columns"], w["lines"]) for w in panes()]
initial = children()
resized = root / "home/resized"
resized.unlink(missing_ok=True)
strip = (cx-148, H//2-140, cx+148, H//2+140)
bad = 0
ui_scale = round(scale * 36) / 36
opening_top = None
# The pointer rests on a sidebar row, which stays lit until the menu is drawn: a lit row is not yet a menu. Look below it.
row = (8, round(77*scale), 90, round(107*scale))
menu_rows = (110, round(112*scale), 230, round(226*scale))
# While measuring, each PTY writes the SAME text. Compare all pixels including
# alpha, pane headers, pictures and the sidebar. Enable a live counter below.
for page, key in (("menu", None), ("palette", "ctrl+alt+v"), ("activity", "ctrl+alt+g"),
                  ("settings", "F6"), ("keys", "ctrl+alt+slash"), ("projects", "ctrl+alt+shift+p")):
    pointer = (W-20, H-20) if key else (100, round(92*scale))
    x("mousemove", *pointer)
    time.sleep(.25)
    if key:
        shot = until("the sidebar row stayed lit", lambda p: not differs(p, start), "rest")
    else:
        shot = steady("row-lit", row, start)
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    time.sleep(.35)
    # A window at rest is not drawn again. The first batch needs a picture to compare the first key with, so move the pointer there and back.
    def drawn():
        x("mousemove", pointer[0] - 1, pointer[1], "mousemove", *pointer)
        return frames.stat().st_size > 0
    until("no picture before the first key", drawn)
    time.sleep(.2)
    events = []
    actions = [(page, key)]
    if page == "palette":
        actions.extend([("typed", "a"), ("moved", "Down"), ("page", "Next"), ("short", "z")])
    actions.append((page+"-close", "Escape"))
    for label, chord in actions:
        last = shot
        events.append((label, time.monotonic()))
        if chord == "Escape":
            # A hand still on the mouse. The card's terminal gets these moves until the window is gone and must not print them.
            x("key", chord, *(w for n in range(100) for w in ("mousemove", pointer[0] - n % 2, pointer[1], "sleep", .002)))
        elif chord:
            x("key", chord)
        else:
            x("click", 3)
        time.sleep(.85 if label == page else .42)
        # On a busy machine a drawing can take seconds. Keep recording until it is here, so the next key cannot overtake it.
        if label.endswith("-close"):
            until(f"{label}: the panes did not come back", lambda: active() == origin)
            shot = steady(label, None, last)
            continue
        if label == page:
            until(f"{label} never appeared", lambda p: differs(p, start, None if key else menu_rows) and active() != origin, label)
            time.sleep(.35)
        shot = steady(label, None, last)
        # Independent of the reader's geometry report. A single leaked
        # header pixel outside the box changes this rectangle.
        bounds = differs(shot, start)
        assert bounds, f"{label} never appeared"
        left, top, right, bottom = bounds
        if label == "menu":
            assert (left, top) == (100, round(92*scale)), bounds
            assert round(160 * ui_scale) <= right - left <= round(330 * ui_scale) and bottom - top in {round((34 + n * 28) * ui_scale) for n in (7, 8, 9)}, bounds
        else:
            assert abs(left + right - (bar_right + W)) <= 1, (label, bounds)
            assert left >= bar_right, (label, bounds, bar_right)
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
        if digest not in images:
            digest = next((d for d, seen in images.items() if not differs(seen, image)), digest)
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
            print("  diff", *(differs(images[data], images[d]) for d in (previous, current)))
        assert current != previous, f"{name}: no change"
    if key:
        assert batches[-1][-1][1] == batches[0][-1][1], "panes changed after Esc"
assert bad == 0, "a swap showed an intermediate or stale frame"
assert not children() - initial, "a child remained after Esc"
(root / "home/printing").touch()
# The middle of the card, which is centred in the central area at 45% of the height.
middle = (cx-148, round(H*.45)-140, cx+148, round(H*.45)+140)
x("key", "ctrl+alt+v")
opened = steady("live", middle, start)
first = kitty("get-text", "--match", f"id:{origin}")
until("the pane stopped printing", lambda: kitty("get-text", "--match", f"id:{origin}") != first)
# Verify the picture and the printed line in the host, independently of its PTY.
l, t = json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py")))[0]["cells"][str(origin)][:2]
region = (l, t, l+100, t+round(108*scale))
until("new output did not reach the screen", lambda p: differs(p, opened, region), "printing")
assert max(n for n, rgb in opened.crop(region).getcolors(20000) if rgb[2]-rgb[0] > 90) > 80
def reload_card():
    # load-config can return while X still shows the *previous* frame.
    # Require a new live digit, then the unchanged card pixels throughout
    # the original observation interval, all within the same deadline.
    before = snap("pre-reload")
    at = time.monotonic()
    kitty("load-config")
    restored = None

    def repainted(p):
        nonlocal restored
        if differs(p, opened, middle):
            restored = None
        elif restored is None and differs(p, before, region):
            restored = time.monotonic()
        return restored is not None and time.monotonic() - restored >= .65

    until("the card did not settle after reload", repainted, "reload")
    assert not differs(snap("reload"), opened, middle), "the card changed again after a reload"
    return 1000*(restored-at)


for n in range(int(os.environ.get("ABOVE_RELOADS", 2))):
    print(f"reload {n}: card unchanged {reload_card():.0f} ms after it")
x("mousemove", W-20, H-20, "click", 1)
until("outside click moved focus", lambda: active() == origin and len(panes()) == len(grid))
area = menu_rows
bare = steady("no-menu", area)
x("mousemove", 100, round(92*scale), "click", 3)
until("right-click did not open the menu", lambda: active() != origin)
menu = steady("menu", area, bare)
x("mousemove", 160, round(166*scale))
hover = steady("hover", area, menu)
x("mousedown", 1)
pressed = steady("pressed", area, hover)
x("mousemove", W-20, H-20, "mouseup", 1)
time.sleep(.2)
assert active() != origin, "sliding off picked the row"
x("key", "Up")
until("the arrow key did not move the row", lambda p: differs(p, hover, area), "keyboard")
x("key", "Escape")
until("menu click did not return to the tab", lambda: active() == origin and len(panes()) == len(grid))
(root / "home/printing").unlink()
x("mousemove", W-20, H-20)
# The stand-in program of the menu ends a moment after the menu is gone.
until("tab action did not finish", lambda: not children() - initial and active() == origin)
until("menu or live counter remained", lambda p: not differs(p, start, area), "after-menu")
# Switch pages using the actual shortcuts. The same top and reader survive.
x("key", "ctrl+alt+v")
until("the palette did not open", lambda: active() != origin)
reader = active()
first = steady("reopened", middle, start)
box = differs(first, start)
x("key", "ctrl+alt+slash")
switched = steady("switched", middle, first)
assert active() == reader != origin, "switched readers"
assert differs(switched, start)[1] == box[1], "page jump"
x("windowsize", xid, W-140, H-70)
until("the window did not resize", lambda p: p.size == (W-140, H-70), "narrow")
time.sleep(.5)
narrow = steady("narrow")
assert active() == reader and narrow.size == (W-140, H-70)
x("key", "Escape")
until("Esc did not return to the pane", lambda: active() == origin and len(panes()) == len(grid))
resize_box = differs(narrow, steady("narrow-closed"))
assert resize_box and abs(resize_box[0]+resize_box[2]-(bar_right+narrow.width)) <= 1, resize_box
x("windowsize", xid, W, H)
until("the window did not resize back", lambda p: p.size == (W, H), "wide")
steady("wide")
x("key", "--delay", 4, "ctrl+alt+v", "ctrl+alt+v", "ctrl+alt+v")
until("rapid toggle lost the reader", lambda: len(panes()) == len(grid)+1 and active() != origin)
steady("rapid", middle, start)
assert len(panes()) == len(grid)+1 and active() != origin, "rapid toggle stacked or lost a reader"
x("key", "Escape")
until("Esc did not return to the pane", lambda: active() == origin and len(panes()) == len(grid))

# Keys pressed while the reader still starts are not printed: the card's clear corner looks as it always does.
x("key", "--delay", 4, "ctrl+alt+v", "Down", "Down")
until("the palette did not open", lambda: active() != origin)
corner = (box[0], box[1], box[0] + 10, box[1] + 10)
assert not differs(steady("early", middle, start), first, corner), "keys pressed early show in the card's corner"
x("key", "Escape")
until("Esc did not return to the pane", lambda: active() == origin and len(panes()) == len(grid))

# The same page asked for twice, faster than the reader can answer, is a toggle.
x("key", "ctrl+alt+v")
until("the palette did not open", lambda: active() != origin)
steady("before-twice", middle, start)
x("key", "--delay", 4, "ctrl+alt+slash", "ctrl+alt+slash")
until("the same page twice did not close the card", lambda: active() == origin and len(panes()) == len(grid))

# A page shortcut pressed in another pane brings the open card back into focus.
if len(grid) > 1:
    x("key", "ctrl+alt+v")
    until("the palette did not open", lambda: active() != origin)
    reader, other = active(), next(w for w, _c, _l in grid if w != origin)
    steady("before-away", middle, start)
    kitty("focus-window", "--match", f"id:{other}")
    until("the other pane did not get focus", lambda: active() == other)
    x("key", "ctrl+alt+slash")
    until("the card did not get focus back", lambda: active() == reader)
    x("key", "Escape")
    until("Esc did not return to the pane", lambda: active() == origin and len(panes()) == len(grid))

# A lower pane's native title padding can put a second focus line in
# the pane above. Opening the reader must change only its own rectangle.
if len(grid) == 4:
    last = grid[-1][0]
    kitty("focus-window", "--match", f"id:{last}")
    until("the last pane did not get focus", lambda: active() == last)
    baseline = steady("last-pane")
    x("key", "ctrl+alt+v")
    bounds = differs(baseline, steady("last-pane-palette", middle, baseline))
    assert bounds and abs(bounds[0] + bounds[2] - (bar_right + W)) <= 1, bounds
    assert abs(bounds[1] + bounds[3] - .9 * H) <= 2, bounds
    x("key", "Escape")
    until("the lower pane did not come back unchanged", lambda p: active() == last and not differs(p, baseline), "last-pane-back")
    kitty("focus-window", "--match", f"id:{origin}")
    until("the first pane did not get focus", lambda: active() == origin)

# The three icon buttons are shader-only, no CPU hover or polling.
buttons = (round(23 * ui_scale), bar_right - round(55 * ui_scale), bar_right - round(23 * ui_scale))
cy = round(22 * ui_scale)
x("mousemove", W-20, H-20)
rest = steady("rest")
for n, cx in enumerate(buttons):
    x("mousemove", cx, cy)
    box = (cx-10, cy-10, cx+10, cy+10)
    over = steady(f"button-{n}", box, rest)
    x("mousedown", 1)
    steady(f"button-{n}-pressed", box, over)
    x("mousemove", 70, H-20, "mouseup", 1)
    time.sleep(.25)
    assert active() == origin, "sliding off opened a page"

# At the right-hand corners there is no tab to right-click. Exercise the same
# placement entry point with synthetic coordinates and no header atlas.
(root / "world/state/cards-on").unlink()
kitty("load-config")
# Wait for the cards to go, then for two equal pictures: a fixed delay is too short on a busy machine.
baseline = rest
for _ in range(40):
    time.sleep(.25)
    previous, baseline = baseline, snap("no-cards")
    if differs(baseline.crop(strip), rest.crop(strip)) and not differs(baseline, previous):
        break
else:
    raise AssertionError("pane cards never went away")
whole = None
for name, px, py in (("tl", 1, 1), ("tr", W-1, 1), ("bl", 1, H-1), ("br", W-1, H-1)):
    kitty("kitten", Path(__file__).resolve().parents[1] / "python/modal-kit.py",
          "tab", 1, "--pointer", px, py)
    time.sleep(.8)
    bounds = differs(baseline, snap("corner-"+name))
    size = bounds and (bounds[2]-bounds[0], bounds[3]-bounds[1])
    assert size and size == (whole := whole or size), f"{name}: the menu is cut, {size} of {whole}"
    assert max(abs(bounds[0 if px == 1 else 2] - px), abs(bounds[1 if py == 1 else 3] - py)) <= round(8 * ui_scale) + 1, bounds
    x("key", "Escape")
    time.sleep(.35)
    assert active() == origin
# In a narrow window the card covers the sidebar's edge, whose colour the frame around the panes takes.
wide = [w["columns"] for w in panes()]
x("windowsize", xid, 700, H)
until("the window did not resize", lambda p: p.size == (700, H), "frame-small")
until("the panes did not follow", lambda: [w["columns"] for w in panes()] != wide)      # until then it shows the old layout, cut off
bare = steady("frame-bare")
x("key", "ctrl+alt+v")
until("the palette did not open", lambda: active() != origin)
shown = steady("frame-card", unlike=bare)
x("key", "Escape")
until("Esc did not return to the pane", lambda: active() == origin)
# Compared with the picture after it, not before: the window had only just changed its size then.
bare = steady("frame-after", unlike=shown)
edge = differs(shown, bare, (698, 0, 700, H))
assert not edge, f"the card shows again at the window's right edge: {edge}"
# With pane cards off, the 520 pt Activity card must stay clear of the sidebar and centre in the central area.
narrow_central = json.loads(kitty("kitten", Path(__file__).with_name("probe_card_geometry.py")))[0]["central"]
x("key", "ctrl+alt+g")
until("activity did not open without pane cards", lambda: active() != origin)
act_shown = steady("nocards-activity", unlike=bare)
act_box = differs(act_shown, bare)
assert act_box and act_box[0] >= narrow_central[0] and abs(act_box[0] + act_box[2] - (narrow_central[0] + narrow_central[2])) <= 1, (act_box, narrow_central)
x("key", "Escape")
until("Esc did not close activity", lambda: active() == origin)
print("PASS: frames, live graphics, keys, hover, menu, outside click, reload, resize, rapid toggle, grids and focus")
