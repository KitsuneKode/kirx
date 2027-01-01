"""Private Xvfb only, inherits look.sh's socket isolation and tripwire."""
import json
import os
from pathlib import Path
from statistics import median
import subprocess
import sys
import time

sock, dest, theme, tmp, xid, pid = sys.argv[1:]
repo = Path(__file__).resolve().parents[1]
root = Path(tmp)
assert sock == f"unix:{root}/run/mykitty-{pid}" and (root/"home/code/web").is_dir()
kit = repo/"python/float-kit.py"


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True, timeout=8).strip()


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def views():
    return [v for v in json.loads(rc("kitten", repo/"tests/probe_card_geometry.py")) if not v["hidden_drawer"]]


def main():
    return views()[0]


def wait(label, check):
    end = time.monotonic()+4
    while not (value := check()):
        assert time.monotonic() < end, label
        time.sleep(.04)
    return value


def x(*args):
    run("xdotool", *args)
    time.sleep(.12)


def snap(label, window=xid):
    run("import", "-window", window, Path(dest)/f"{theme}-{label}.png")


def center(rect):
    l, t, r, b = rect
    return (l+r)//2, (t+b)//2


def minimise(wid):
    g = wait("card", lambda: next((v for v in views() if wid in v["cards"]), None))
    window = xid if len(views()) == 1 else run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
    x("windowfocus", window, "mousemove", "--window", window,
      *center(dict(g["cards"][wid][2])["minimise"]), "click", 1)
    wait("no pill", lambda: wid in main()["pills"])


def restore(wid):
    xy = center(main()["pills"][wid])
    if os.environ.get("KMX_PILL_CONTROL"):
        xy = (xy[0], xy[1] - 65)
    x("windowfocus", xid, "mousemove", "--window", xid, *xy, "click", 1)
    wait("pill did not restore", lambda: wid not in main()["pills"])


def windows():
    return {str(w["id"]): w for o in json.loads(rc("ls")) for t in o["tabs"] for w in t["windows"]}


def drawer(origin, which="right"):
    rc("kitten", "--match", "id:"+origin, kit, "drawer", which)


def float_xid():
    return run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float")


def hidden():
    return subprocess.run(["xdotool", "search", "--onlyvisible", "--class", "kittymux-float"],
                          stdout=subprocess.DEVNULL, timeout=2).returncode == 1


def rss():
    return int(next(s.split()[1] for s in Path(f"/proc/{pid}/status").read_text().splitlines() if s.startswith("VmRSS:")))


a, b = sorted(main()["cards"])
rc("goto-layout", "splits")
time.sleep(.3)
minimise(b)
g = main()
assert g["cells"][a][3] <= g["pills"][b][1] and b in g["restored"]
snap("one-pill")
restore(b)
wait("no grid", lambda: b in main()["cards"])
assert main()["cells"][b][3] > g["cells"][a][3]
minimise(b)
rc("load-config")
wait("pill missing after reload", lambda: b in main()["pills"])
x("windowfocus", xid)
before = windows()
timing = repo/"tests/probe_drawer_timing.py"
start = time.monotonic()
rc("kitten", "--match", "id:"+a, timing, "open")
returned = time.monotonic()
wait("float missing", lambda: len(state := views()) == 2 and state[1]["cards"])
print("cold command / observed card ms", round((returned-start)*1000),
      round((time.monotonic()-start)*1000), flush=True)
marks = json.loads(rc("kitten", timing, "read"))
print("cold inside kitty ms", {name: round(ms, 1) for name, ms in marks.items()}, flush=True)
c, = windows().keys() - before.keys()
mapped = float_xid()
child = windows()[c]["pid"]
minimise(c)
wait("drawer still visible", hidden)
g = main()
assert g["pills"][b][2] < g["pills"][c][0]
snap("pills")
restore(c)
wait("missing restored float", lambda: len(views()) == 2 and c in views()[1]["cards"])
assert windows()[c]["pid"] == child and float_xid() == mapped
drawer(c)
wait("drawer not parked", lambda: c in main()["pills"])
rc("load-config")
time.sleep(.45)
wait("drawer lost on reload", lambda: c in main()["pills"] and hidden())
x("windowfocus", xid, "key", "ctrl+alt+v")
wait("palette", lambda: main()["menu_ready"])
x("type", "--delay", 42, "bottom drawer")
x("key", "Return")
wait("shell replaced", lambda: len(views()) == 2 and windows()[c]["pid"] == child)
drawer(c, "bottom")
wait("drawer did not hide", lambda: c in main()["pills"] and hidden())
print("ok  split, float, restore, reload and one shell for both edges", flush=True)

# Two real raw PTYs. Place their OS windows on top of each other without a
# window manager. Both clients request SGR mouse reporting, only one gets it.
probe = root/"mouse.py"
probe.write_text(r"""
import os, sys, tty
tty.setraw(0)
with open(sys.argv[1], 'wb', buffering=0) as log:
    os.write(1, b'\033[2J\033[HSelect these words\033[?1000h\033[?1006h')
    while True:
        data = os.read(0, 1024)
        log.write(data)
        if b'!' in data:
            os.write(1, b'\033[?1000l\033[?1006l')
""")
rear, front = root/"rear", root/"front"
src = root/"home/code/web/src"
back = rc("launch", "--type=tab", f"--cwd={src}", "python3", probe, rear)
top = rc("launch", "--location=vsplit", f"--cwd={src}", "python3", probe, front)
wait("mouse clients", lambda: rear.exists() and front.exists())
rc("kitten", "--match", "id:"+top, kit, "toggle")
wait("mouse float", lambda: len(views()) == 2 and top in views()[1]["cards"])
client_pid = windows()[top]["pid"]
fw = run("xdotool", "search", "--onlyvisible", "--class", "kittymux-float").splitlines()[-1]
x("windowmove", fw, 360, 110, "windowsize", fw, 620, 420, "windowraise", fw, "windowfocus", fw)
time.sleep(.35)
g = views()[1]
l, t, _, _ = g["cells"][top]
cw, ch = g["cell"]
x("mousemove", "--window", fw, l+3*cw+1, t+ch//2, "click", 1, "click", 4)
x("type", "check!")
data = front.read_bytes()
assert b'\x1b[<0;4;1M' in data and b'\x1b[<64;4;1M' in data and b"check!" in data, data
x("mousemove", "--window", fw, l+1, t+ch//2, "mousedown", 1)
x("mousemove", "--window", fw, l+18*cw, t+ch//2, "mouseup", 1)
assert rc("get-text", "--match", "id:"+top, "--extent=selection") == "Select these words"
assert not rear.read_bytes(), "input reached the rear client"
snap("float", "root")
minimise(top)
restore(top)
wait("restored mouse float", lambda: len(views()) == 2 and top in views()[1]["cards"])
assert windows()[top]["pid"] == client_pid
rc("close-window", "--match", "id:"+top)
wait("closed mouse float", lambda: len(views()) == 1)
print("ok  real click, scroll, keyboard, selection and pill restore", flush=True)

# The disposable lazygit fixture records the launch folder and stays alive.
seen = windows()
drawer(back, "lazygit")
tool, = windows().keys() - seen.keys()
record = root/"home/tool-root"
wait("tool root", lambda: record.exists() and record.read_text().strip() == str(src.parent))
tool_pid = windows()[tool]["pid"]
drawer(tool, "lazygit")
wait("tool did not hide", lambda: tool in main()["pills"])
drawer(back, "lazygit")
wait("tool not restored", lambda: len(views()) == 2 and windows()[tool]["pid"] == tool_pid)
rc("close-window", "--match", "id:"+tool)
wait("tool did not close", lambda: len(views()) == 1)
print("ok  lazygit fixture launched at checkout root and resumed", flush=True)

# Warm up the actual drawer, then sample at the same point (hidden) each
# time. Do not collect Python garbage or trim the allocator for the gate.
rc("focus-window", "--match", "id:"+a)
times = [[], []]
cycles = int(os.environ.get("KMX_DRAWER_BENCH", "50"))
for i in range(-5, cycles):
    for samples, origin in zip(times, (a, c)):
        start = time.monotonic()
        drawer(origin, "bottom")
        if i >= 0:
            samples.append((time.monotonic()-start)*1000)
    if i == -1 or i+1 in (50, 100, cycles):
        wait("drawer not hidden", lambda: c in main()["pills"] and hidden())
        assert windows()[c]["pid"] == child
        time.sleep(.3)
        current = rss()
        if i == -1:
            baseline = current
        print(i+1, "cycles, kitty RSS KiB", current, flush=True)
        assert current - baseline <= 16 * 1024, "drawer grew by more than 16 MiB"
drawer(a, "bottom")
assert float_xid() == mapped
drawer(c, "bottom")
wait("parked drawer", lambda: hidden() and c in main()["pills"])
rc("focus-window", "--match", "id:"+c)
wait("direct drawer focus", lambda: not hidden() and c not in main()["pills"])
drawer(c, "bottom")
rc("close-window", "--match", "id:"+c)
wait("drawer left a dead pill", lambda: c not in main()["pills"] and c not in windows())
print("median command ms (restore, minimise)", [round(median(t), 1) for t in times], flush=True)
print("PASS: reused drawer, no input through the float, bounded memory")
