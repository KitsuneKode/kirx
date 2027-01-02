"""For smoke_windows.sh: two OS windows in the private kitty of look.sh, and the one without the focus.

two_windows.py SOCKET WINDOW COUNTER_FILE OUT AGENT SCREEN_WIDTH SCREEN_HEIGHT (AGENT is look.sh's stand-in, by its path: a name would start the real one). What a window shows must not depend on how it got there: after each step the picture of the
window WITHOUT the focus has to be, pixel for pixel, the one it had at first. kitty decides per window which shaders run, by the focus, the
time and what it drew before; anything kept from one frame to the next shows here. COUNTER_FILE counts frames: at rest there are none."""
import json
import mmap
import struct
import subprocess
import sys
import time

socket, first, counter, out, agent = sys.argv[1:6]
width, height = map(int, sys.argv[6:8])       # xdotool knows another size under Xvfb
bad = []


def run(*args):
    return subprocess.run(args, capture_output=True, check=True).stdout


def x(*args):
    return run("xdotool", *map(str, args)).decode().split()


def k(*args):
    return run("kitty", "@", "--to", socket, *map(str, args)).decode().strip()


def picture(window):
    return run("import", "-window", str(window), "-depth", "8", "rgb:-")


def still(window):
    """Its picture, once it stays the same for a second."""
    last, same = picture(window), 0
    for _ in range(40):
        time.sleep(.25)
        now = picture(window)
        same = same + 1 if now == last else 0
        last = now
        if same == 4:
            return now
    sys.exit("FAIL: a window never came to rest")


def check(ok, text):
    print("  ok  " if ok else "  FAIL", text, flush=True)
    bad.extend([] if ok else [text])


def same(window, before, text):
    now = still(window)
    off = sum(now[i:i + 3] != before[i:i + 3] for i in range(0, min(len(now), len(before)), 3)) + abs(len(now) - len(before))
    check(off == 0, f"{text}: {off} pixels differ")
    if off:
        for name, pixels in (("was", before), ("is", now)):
            with open(f"{out}/{len(bad)}-{name}.rgb", "wb") as f:
                f.write(pixels)


def frames():
    with open(counter, "rb") as f, mmap.mmap(f.fileno(), 8, prot=mmap.PROT_READ) as shared:
        return struct.unpack_from("Q", shared)[0]


def another(left, width, height):
    """One more OS window, two panes, never given the focus. Nothing in it has an age that could change."""
    old = set(x("search", "--class", "kl-look"))
    pane = k("launch", "--type=os-window", "--os-window-class", "kl-look", "--cwd=current", agent, "bash", "idle", "Two", "Ready")
    k("launch", "--match", f"window_id:{pane}", "--type=window", "--cwd=current", agent, "bash", "idle", "Three", "Ready")
    new, = set(x("search", "--class", "kl-look")) - old
    x("windowmove", new, left, 0, "windowsize", new, width, height)
    return new


half = width // 2
x("windowsize", first, half, height - 80)
x("windowfocus", first)
second = another(half, half, height - 80)
x("windowfocus", first)
opened = still(second)
x("windowfocus", second)
still(second)
x("windowfocus", first)
before = still(second)
run("import", "-window", "root", f"{out}/two.png")
same(second, opened, "opened without the focus, and after it had the focus once")
check(len({before[i:i + 3] for i in range(0, len(before), 3)}) > 20, "control: there is something in the picture")
k("load-config")
same(second, before, "the configuration loaded again while another window has the focus")
x("windowsize", first, half, height)                     # no window was as large as this one before
same(second, before, "another window grew past the largest so far")
x("windowsize", first, half, height - 80)
same(second, before, "and became smaller again")
third = another(0, width, height)
x("windowraise", second, "windowfocus", first)
still(second)
k("close-window", "--match", f"id:{max(w['id'] for o in json.loads(k('ls')) for t in o['tabs'] for w in t['windows'])}")
k("close-window", "--match", f"id:{max(w['id'] for o in json.loads(k('ls')) for t in o['tabs'] for w in t['windows'])}")
x("windowfocus", first)
same(second, before, "the largest window was closed")


def as_if_new(text, was):
    """After something moved in the first window its picture must be the one that a fresh start draws."""
    now = still(first)
    check(now != was, f"control: {text} changed the picture")
    k("load-config")
    same(first, now, f"{text}, and then the configuration loaded again")
    return now


now = still(first)
panes = [w["id"] for w in next(t for o in json.loads(k("ls")) if o["is_focused"] or len(o["tabs"]) > 1 for t in o["tabs"])["windows"]]
if len(panes) > 1:
    k("resize-window", "--match", f"id:{panes[0]}", "--axis", "horizontal", "--increment", 6)
    now = as_if_new("a pane border that moved", now)
k("send-text", "--match", f"id:{panes[0]}", "".join(f"line {i}\\n" for i in range(80)))
now = still(first)
k("scroll-window", "--match", f"id:{panes[0]}", "20-")
as_if_new("scrolling back", now)
time.sleep(3)
at = frames()
time.sleep(8)
# Not none: an age in the sidebar moves on. A shader that plays draws 60 in every one of these seconds.
check(frames() - at <= 3, f"frames in 8 s at rest, two windows: {frames() - at}")
sys.exit(bool(bad))
