"""Use the window as an impatient person would, at random but repeatable, and check it after every step.

KMX_SEED picks the sequence (printed with every failure), KMX_FUZZ_S how many seconds. Run by smoke_fuzz.sh."""
import json
import os
from pathlib import Path
import random
import subprocess
import sys
import time

if sys.argv[1:] == ["writer"]:                                    # what each pane shows: still, and it echoes a key that leaks
    for i in range(12):
        print("line", i, "some text here", flush=True)
    while True:
        time.sleep(60)

sock, dest, theme, _root, scene, xid, pid = sys.argv[1:]
out = Path(dest)
SEED, SECONDS = int(os.environ.get("KMX_SEED", 7)), float(os.environ.get("KMX_FUZZ_S", 35))
CLOSE_S, GROWTH_MB, PIXELS = 1.0, 16, 400                          # CI draws in software on a slow machine; a real pile-up takes seconds
pick, trace = random.Random(SEED), []


def run(*a):
    return subprocess.run([str(v) for v in a], text=True, capture_output=True).stdout.strip()


def x(*a):
    run("xdotool", *a)


def panes():
    tabs = json.loads(run("kitty", "@", "--to", sock, "ls"))[0]["tabs"]
    return len(next(t for t in tabs if t["is_active"])["windows"])


def memory():
    """The highest of a few readings: for some milliseconds after kitty starts a program (the next card's, for one) its memory is shared
    with the copy, and counts 40 MB and more too low."""
    def now():
        rows = (line.split() for line in open(f"/proc/{pid}/smaps_rollup"))
        return sum(int(r[1]) for r in rows if r[0] in ("Private_Clean:", "Private_Dirty:")) / 1024
    return max((time.sleep(.04), now())[1] for _ in range(5))


def until(check, limit):
    start = time.monotonic()
    while time.monotonic() - start < limit:
        if check():
            return time.monotonic() - start
        time.sleep(.03)
    return None


def fail(why):
    run("import", "-window", xid, out / "fuzz-failed.png")
    sys.exit(f"FAIL: {why}\n  again with: KMX_SEED={SEED} KMX_FUZZ_S={SECONDS:g} bash tests/smoke_fuzz.sh\n  steps: {' > '.join(trace)}")


def different(name):
    """Pixels that differ from the first picture."""
    shot = out / f"{name}.png"
    shot.unlink(missing_ok=True)                                   # an old picture must not pass for the window
    subprocess.run(["import", "-window", xid, shot], check=True, capture_output=True)
    p = subprocess.run(["compare", "-metric", "AE", "-fuzz", "3%", out / "fuzz-start.png", shot, "null:"], text=True, capture_output=True)
    try:
        return float(p.stderr.split()[0])
    except (IndexError, ValueError):
        return float("inf")


W, H = map(int, run("identify", "-format", "%w %h", out / f"{theme}-{scene}.png").split())
CARD, BAR, ALL = (W // 2 - 250, H // 5, W // 2 + 250, H * 7 // 10), (20, 60, 200, H - 60), (5, 5, W - 5, H - 5)
HOME = panes()


def sweep(moves, box):
    left, top, right, bottom = box
    steps = []
    for _ in range(moves):
        steps += ["mousemove", pick.randint(left, right), pick.randint(top, bottom), "sleep", ".004"]
    x(*steps)


def rest():
    x("mousemove", W - 20, H - 20)


def escape(name):
    x("key", "Escape")
    took = until(lambda: panes() == HOME, 8)
    if took is None or took > CLOSE_S:
        fail(f"{name} closed {'never' if took is None else f'{took:.2f} s'} after Escape (limit {CLOSE_S} s)")
    slowest[name] = max(slowest.get(name, 0), took)


def card(name, key):
    rest()
    x("key", key)
    if until(lambda: panes() > HOME, 6) is None:
        fail(f"{name} did not open")
    time.sleep(pick.choice((.05, .4, .9)))                        # also while it is still reading
    sweep(pick.choice((0, 20, 120, 250)), CARD)
    if pick.random() < .5:
        x("key", "--delay", 4, *[pick.choice(("Down", "Up")) for _ in range(40)])
    escape(name)


def menu():
    x("mousemove", 100, pick.randint(90, 150), "click", 3)
    if until(lambda: panes() > HOME, 3) is not None:              # a right click beside the rows opens nothing
        sweep(pick.choice((0, 5, 15, 30)), (60, 60, 330, 320))         # few moves: Escape while the menu is still starting
        escape("menu")


def toggle():
    for _ in range(2 * pick.randint(1, 2)):
        x("mousemove", 23, 22, "click", 1)
        time.sleep(pick.choice((.05, .3)))


ACTIONS = {
    "settings": lambda: card("settings", "F6"), "palette": lambda: card("palette", "ctrl+alt+v"),
    "keys": lambda: card("keys", "ctrl+alt+slash"), "menu": menu, "toggle": toggle,
    "sweep-bar": lambda: sweep(150, BAR), "sweep-all": lambda: sweep(250, ALL),
}

slowest = {}
rest()
time.sleep(1)
run("import", "-window", xid, out / "fuzz-start.png")
if different("fuzz-now"):
    fail("the window does not hold still before the first step")
x("key", "F6")
until(lambda: panes() > HOME, 6)
if until(lambda: different("fuzz-now") > PIXELS, 6) is None:
    fail("control: an open card looks the same as no card, so the picture check cannot see")
escape("settings")

order = list(ACTIONS)                                              # everything once, then whatever comes
pick.shuffle(order)
start, base, after = time.monotonic(), None, 0
while base is None or after < 3 or time.monotonic() - start < SECONDS:
    name = order.pop() if order else pick.choice(list(ACTIONS))
    trace.append(name)
    ACTIONS[name]()
    rest()
    if until(lambda: different("fuzz-now") <= PIXELS, 6) is None:
        fail(f"after {name} the window did not return to its first picture ({different('fuzz-now'):g} pixels differ)")
    if panes() != HOME:
        fail(f"after {name} there are {panes()} panes, not {HOME}")
    if base is not None:
        after += 1
    elif not order:
        base, start = memory(), time.monotonic()                   # every card has been drawn once: caches are filled, now it counts
grown = memory() - base
print(f"seed {SEED}: {len(trace)} steps, private memory {base:.0f} MB, {grown:+.1f} MB since every page was seen")
print("slowest close: " + ", ".join(f"{k} {v:.2f} s" for k, v in sorted(slowest.items())))
if grown > GROWTH_MB:
    fail(f"memory grew {grown:.1f} MB (limit {GROWTH_MB})")
print("ok  the window came back unchanged after every step")
