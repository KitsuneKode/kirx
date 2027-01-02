"""Every picture kitty shows while something moves, from the private kitty of look.sh (cards_capture.c writes one at each buffer swap).

A movement is a click or an agent's news. It needs its start, something in between and its end, and after that no picture at all. What a
key does needs exactly two, and a letter typed in the middle ends what moves. The films (dark and light) are for a person to read: OUT/THEME-NAME.png, in order, the last is the end.
MOTION_ONLY="focus menu" takes a part, MOTION_SOAK=1 clicks back and forth 500 times and reads the memory instead."""
import base64
import json
import os
from pathlib import Path
import struct
import subprocess
import sys
import time



def says(what, agent):
    """An agent's own report: OSC 7501, or nothing when it has nothing to say."""
    return f"\033]7501;state={what}:app={agent}:msg={base64.b64encode(b'Run the tests?').decode().rstrip('=')}\033\\"


if sys.argv[1:] == ["writer"]:
    words = "checking the import order of every module before the next build starts on the new machine".split()
    print("\033[?25l", end="")
    for i in range(60):
        print("\033[%dm%s\033[0m" % ((0, 34, 0, 32, 0, 0, 31)[i % 7], " ".join(words[i % 9:i % 9 + 3 + i % 6])), flush=i == 59)
    agent, _, title, *_ = os.environ["KMX_PANE"].splitlines() + [""] * 4
    if agent in ("bash", "sh"):
        time.sleep(600)
        sys.exit()
    # An agent reports under its own name, as real ones do: what came before it started would be a dead one's.
    os.execvp("bash", [agent, "-c", 'printf %s "$1"; exec -a "$0" sleep 600', agent, ""])

from PIL import Image, ImageChops, ImageDraw

sock, folder, theme, root, scene, xid, pid = sys.argv[1:]
out, here = Path(folder), Path(__file__).parent
frames, record = Path(os.environ["KMX_ABOVE_FRAMES"]), out / "record-frames"
only = os.environ.get("MOTION_ONLY", "").split()
failures, report = [], {}


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True).strip()


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def probe(*args):
    return rc("kitten", here / "motion_probe.py", *args)


def state():
    return json.loads(probe("state"))


def cards():
    got = json.loads(rc("kitten", here / "probe_card_geometry.py"))[0]
    return [(int(wid), c[0], c[1], dict(c[2])) for wid, c in sorted(got["cards"].items(), key=lambda kv: kv[1][0])]


def x(*args):
    run("xdotool", *args)


def middle(box):
    return (box[0] + box[2]) // 2, (box[1] + box[3]) // 2


def check(ok, text):
    print("  ok  " if ok else "  FAIL", text, flush=True)
    if not ok:
        failures.append(text)


def shots():
    with frames.open("rb") as f:
        while len(head := f.read(16)) == 16:
            stamp, h, w = struct.unpack("dii", head)
            if len(pixels := f.read(w * h * 4)) == w * h * 4:
                yield stamp, Image.frombytes("RGBA", (w, h), pixels, "raw", "RGBA", 0, -1).convert("RGB")


def wait(test, what, most=8):
    end = time.monotonic() + most
    while not test():
        if time.monotonic() > end:
            raise SystemExit(f"FAIL: {what} never happened: {state()}")
        time.sleep(.05)


def film(name, pictures, start, box=None, most=8):
    """The distinct pictures with their time, at most `most`: the first, the last and those between."""
    keep = pictures if len(pictures) <= most else [pictures[round(i * (len(pictures) - 1) / (most - 1))] for i in range(most)]
    cells = []
    for stamp, im in keep:
        im = im.crop(box) if box else im
        if im.width > 620:
            im = im.resize((620, round(im.height * 620 / im.width)), Image.LANCZOS)
        cell = Image.new("RGB", (im.width, im.height + 14), (90, 90, 90))
        cell.paste(im, (0, 14))
        ImageDraw.Draw(cell).text((3, 1), f"{round(1000 * (stamp - start))} ms" if stamp > start else "before", fill=(255, 255, 255))
        cells.append(cell)
    w, h = cells[0].size
    across = max(1, min(len(cells), 1880 // (w + 4)))
    sheet = Image.new("RGB", (across * (w + 4), -(-len(cells) // across) * (h + 4)), (40, 40, 40))
    for i, cell in enumerate(cells):
        sheet.paste(cell, (i % across * (w + 4), i // across * (h + 4)))
    sheet.save(out / f"{theme}-{name}.png")


def measure(name, act, box=None, moves=True, ready=None, rest=.45, most=None, held=False):
    """Record from before the act until it is long over. `moves`: pictures between the first and the last are wanted, or forbidden."""
    if only and name not in only:
        act()
        if ready:
            wait(ready, name)
        time.sleep(rest)
        return []
    wait(lambda: state()["timer"] is None, "rest before " + name)
    frames.unlink(missing_ok=True), frames.touch()      # never emptied: kitty may be halfway through a frame
    record.touch()
    probe("repaint")
    time.sleep(.12)
    start = time.monotonic()
    act()
    if ready:
        wait(ready, name)
    time.sleep(rest)
    record.unlink()
    got = list(shots())
    after = [s for s in got if s[0] > start]
    distinct = []
    for stamp, im in got:
        if not distinct or ImageChops.difference(im, distinct[-1][1]).getbbox():
            distinct.append((stamp, im))
    first = next((i for i, s in enumerate(distinct) if s[0] > start), len(distinct))
    distinct = distinct[max(0, first - 1):]
    between = len(distinct) - 2
    last = (distinct[-1][0] - distinct[1][0]) * 1000 if len(distinct) > 1 else 0
    report[name] = dict(pictures=len(after), distinct=len(distinct), moved_ms=round(last), at_ms=[round(1000 * (s - start)) for s, _ in distinct[1:]])
    if moves is None:
        pass
    elif moves:
        check(between >= 1, f"{name}: start, {between} between, end; {len(after)} swaps, {round(last)} ms from the first change to the last")
        check(last < (most or 330), f"{name}: over after {round(last)} ms")
    else:
        check(0 <= between <= (most or 0), f"{name}: at once ({len(distinct)} different pictures)")
    now = state()
    check(now["timer"] is None and now["moving"] == held, f"{name}: no timer is left")
    film(name, distinct, start, box)
    return distinct


def idle(seconds=2.0):
    frames.unlink(missing_ok=True), frames.touch()      # never emptied: kitty may be halfway through a frame
    record.touch()
    time.sleep(seconds)
    record.unlink()
    n = sum(1 for _ in shots())
    check(n == 0, f"at rest: {n} swaps in {seconds:g} s")


def steady(name, pictures, spot, rising=None):
    """One pixel goes from its first value to its last without turning back."""
    levels = [sum(im.getpixel(spot)) for _, im in pictures]
    up = levels[-1] > levels[0]
    smooth = all((b >= a - 3) if up else (b <= a + 3) for a, b in zip(levels, levels[1:]))
    check(levels[0] != levels[-1] and smooth, f"{name}: one way only at {spot}: {levels}")


def clicks_and_memory():
    """500 clicks, each in the middle of the movement before it."""
    (_, a, _, _), (_, b, _, _) = cards()[:2]
    places = middle(a), middle(b)
    used = []
    for batch in range(6):
        steps = []
        for i in range(100):
            steps += ["mousemove", *places[i % 2], "mousedown", 1, "mouseup", 1, "sleep", ".03"]
        x(*steps)
        time.sleep(.5)
        rollup = Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines()
        used.append(next(int(line.split()[1]) for line in rollup if line.startswith("Anonymous:")))
        check(state()["timer"] is None, f"{100 * (batch + 1)} clicks: no timer is left, {used[-1]} KiB")
    check(max(used[1:]) - used[0] < 4096, f"500 reversals: {max(used[1:]) - used[0]} KiB more than after the first 100")
    idle()


rc("goto-layout", "grid")
wait(lambda: not state()["moving"], "rest")
assert not state()["errors"], state()["errors"]
panes = cards()
assert len(panes) == 4, panes
mid = [middle(p[1]) for p in panes]
where = {p[0]: i for i, p in enumerate(panes)}
x("mousemove", *mid[0], "click", 1)
time.sleep(.6)
if os.environ.get("MOTION_SOAK"):
    clicks_and_memory()
    sys.exit(bool(failures))
idle()

# the focus
x("mousemove", *mid[2])
time.sleep(.3)
seen = measure("focus", lambda: x("click", 1))
if seen:
    steady("focus", seen, (panes[0][1][0], mid[0][1]))
    steady("focus", seen, (panes[2][1][0], mid[2][1]))


def interrupted():
    x("mousemove", *mid[3], "click", 1, "sleep", ".01", "mousemove", *mid[0], "click", 1, "sleep", ".01", "mousemove", *mid[3], "click", 1)


seen = measure("focus-interrupted", interrupted, most=700)
if seen:
    # In the middle both lines are between dark and lit in one picture. tests/test_motion.py has the exact numbers.
    lines = [[sum(im.getpixel((panes[i][1][0], mid[i][1]))) for _, im in seen] for i in (0, 3)]
    low, high = min(map(min, lines)) + 8, max(map(max, lines)) - 8
    check(any(low < a < high and low < b < high for a, b in zip(*lines)), f"focus-interrupted: the lines cross in the middle: {lines}")


def letter():
    """The picture with the letter is the last one: nothing moves any more behind it."""
    box = tuple(v + d for v, d in zip(panes[2][1], (20, 60, -20, -20)))
    tried = []
    for wait_s in (.02, .04, 0, .03, .01, .05, .02, .04):        # xdotool takes its own time for a key, so the two start side by side
        x("mousemove", *mid[0], "click", 1)
        time.sleep(.5)
        x("mousemove", *mid[2])
        time.sleep(.2)


        def both():
            click = subprocess.Popen(["xdotool", "click", "1"])
            time.sleep(wait_s)
            x("key", "x")
            click.wait()
        seen = measure("letter", both, moves=None)
        if not seen:
            return
        text = [im.crop(box) for _, im in seen]
        at = next(i for i, im in enumerate(text) if not ImageChops.difference(im, text[-1]).getbbox())
        after, took = len(seen) - 1 - at, 1000 * (seen[at][0] - seen[1][0])
        tried.append((at, round(took)))
        if at >= 2 and took < 90 and ImageChops.difference(text[0], text[1]).getbbox():      # the pane was lit, and then came the letter
            return check(after == 0, f"letter: {round(took)} ms into the movement, {after} more pictures after it")
    check(False, f"letter: never in the middle: {tried}")


letter()
measure("focus-key", lambda: x("key", "ctrl+alt+1"), moves=False)

# a card
rows = state()["rows"]
x("mousemove", 90, (rows[1][1] + rows[1][2]) // 2)
time.sleep(.6)
measure("menu", lambda: x("click", 3), ready=lambda: state()["ready"])
x("mousemove", *mid[0])
x("key", "Escape")
time.sleep(.5)
measure("menu-key", lambda: x("key", "ctrl+alt+v"), moves=False, ready=lambda: state()["ready"], most=2)
x("key", "Escape")
time.sleep(.5)

# the sidebar's rows
first, second = [(90, (r[1] + r[2]) // 2) for r in rows[:2]]
side = 0, rows[0][1] - 10, state()["right"] + 10, rows[1][2] + 10
x("mousemove", *mid[0])
time.sleep(.4)
measure("hover", lambda: x("mousemove", *second), box=side, moves=False)
for name, to, left in (("hover-next", first, second), ("hover-leave", mid[0], first)):
    seen = measure(name, lambda t=to: x("mousemove", *t), box=side, most=200)
    if seen:
        steady(name, seen, (150, left[1] + 8))                # the surface of the row it left
    if seen and to is first:
        row = 8, rows[0][1] + 2, side[2] - 12, rows[0][2] - 2
        check(not ImageChops.difference(seen[1][1].crop(row), seen[-1][1].crop(row)).getbbox(), f"{name}: the new row is complete in the first picture")

# an agent: it writes its own report to its terminal, as its hooks do, and kirX has to notice
def reports(tab, pane, what, agent):
    window = json.loads(rc("ls"))[0]["tabs"][tab]["windows"][pane]
    with open(os.readlink(f"/proc/{window['pid']}/fd/0"), "w") as tty:
        tty.write(says(what, agent))


def colour(im, box):
    """The strongest colour in a part of a picture: every mark has one, what is beside it is grey."""
    return max(max(p) - min(p) for _, p in im.crop(box).getcolors(1 << 16))


MARKS = dict(question="waiting", done="done", error="error")
for name, tab, pane, agent, what in (("question", 1, 0, "codex", "blocked:kind=question"), ("done", 0, 1, "codex", "done"), ("error", 0, 2, "gemini", "error")):
    reports(tab, pane, "working", agent)
    wait(lambda: state()["rows"][tab][3] in ("working", "done"), name + ": working")
    time.sleep(.5)
    now = state()
    top, bottom, right = *rows[tab][1:3], now["right"]
    seen = measure(name, lambda t=tab, p=pane, w=what, a=agent: reports(t, p, w, a), ready=lambda t=tab, n=name: state()["rows"][t][3] == MARKS[n], most=420)
    if seen:
        mark = [colour(im, (right - 34, top + 6, right - 8, bottom - 6)) for _, im in seen]
        ground = [im.getpixel((right - 48, (top + bottom) // 2)) for _, im in seen]
        lit = [sum(abs(a - b) for a, b in zip(g, ground[-1])) for g in ground]
        check(mark[0] < 40 and all(m > .7 * mark[-1] for m in mark[1:]), f"{name}: its mark is there from the first picture on: {mark}")
        check(max(lit) > 20 and lit[1] and not lit[-1] and lit[0] == 0, f"{name}: the light starts with the mark and goes: {lit}")
seen = measure("error-again", lambda: reports(0, 2, "error", "gemini"), moves=None)
if seen:
    check(len(seen) < 2, "error-again: told twice, lit once")
for tab, pane, agent in ((1, 0, "codex"), (0, 1, "codex"), (0, 2, "gemini")):       # a mark with an age is drawn again every 20 s
    reports(tab, pane, "idle", agent)
time.sleep(.5)

# a pane that is dragged by its header. X11's own drag: the button stays down between the steps.
rc("goto-layout", "splits")
time.sleep(.6)
panes = cards()
a, b = panes[0], panes[-1]
sx, sy = middle(a[2])
l, t, r, bottom = b[1]
x("mousemove", sx, sy, "mousedown", 1, "mousemove", sx + 40, sy, "sleep", ".1", "mousemove", sx + 60, sy + 5)
time.sleep(.5)
x("mousemove", *mid[0])
time.sleep(.4)
measure("drop", lambda: x("mousemove", r - 25, (t + bottom) // 2), held=True)
measure("drop-next", lambda: x("mousemove", (l + r) // 2, bottom - 20), held=True)
idle(1)
measure("land", lambda: x("mouseup", 1), most=420, rest=.7)
x("mousemove", *mid[0])
time.sleep(.4)

# zoom and back: two clicks on the header
for name in "zoom", "restore":
    now = state()
    x("mousemove", *middle(next(p for p in cards() if p[0] == now["active"])[2]))
    time.sleep(.5)
    measure(name, lambda: x("click", "--repeat", 2, "--delay", 40, 1), most=500)
x("mousemove", *mid[0])
time.sleep(.4)

# the sidebar's width
bx, by = map(int, probe("act", "collapse").split())
x("mousemove", bx, by)
time.sleep(.4)
measure("collapse", lambda: x("click", 1), most=420, rest=.8)
bx, by = map(int, probe("act", "collapse").split())
x("mousemove", bx, by)
time.sleep(.4)
measure("expand", lambda: x("click", 1), most=420, rest=.8)
x("mousemove", *mid[1])
time.sleep(.5)
active = state()["active"]
measure("tab-key", lambda: x("key", "alt+2"), moves=False, ready=lambda: state()["active"] != active)
idle()
(out / f"{theme}-motion.json").write_text(json.dumps(report, indent=1))
print(f"{len(failures)} failed" if failures else "all movements in order")
sys.exit(bool(failures))
