"""How long a question or a card takes: from a real key or click to the first finished frame, and from the answer to the last trace
of it. Runs through tests/profile_open.sh in a private Xvfb; every buffer swap is recorded (tests/cards_capture.c).

`first` is the first swap that equals the settled picture, so an empty or half-drawn card does not count. `gone` is the first swap
after Escape that equals the picture from before."""
import ctypes
import json
import os
from pathlib import Path
import statistics
import struct
import subprocess
import sys
import time

HERE = Path(__file__).resolve().parent
if sys.argv[1:] == ["writer"]:              # the program in the panes: a few words, then silence, so "kitty stopped drawing" can be seen
    print("\x1b[?25l\x1b[36mready\x1b[m  a pane with a little text", flush=True)
    while True:
        time.sleep(3600)

from PIL import Image, ImageChops

sock, dest, theme, root, scene, xid, pid = sys.argv[1:]
out, root = Path(dest), Path(root)
frames, record = Path(os.environ["KMX_ABOVE_FRAMES"]), out / "record-frames"
REPS = int(os.environ.get("BENCH_REPS", 10))
ROUTES = os.environ.get("BENCH_ROUTES", "chord cross middle menu-close kitty-tab kitty-pane menu settings palette").split()


class Input:
    """XTest from one connection: a process per key would be part of the number."""

    def __init__(self):
        self.x, self.t = ctypes.CDLL("libX11.so.6"), ctypes.CDLL("libXtst.so.6")
        self.x.XOpenDisplay.restype = ctypes.c_void_p
        self.x.XStringToKeysym.restype = ctypes.c_ulong
        self.d = ctypes.c_void_p(self.x.XOpenDisplay(None))

    def _code(self, name):
        return self.x.XKeysymToKeycode(self.d, ctypes.c_ulong(self.x.XStringToKeysym(name.encode())))

    def key(self, chord):
        names = [{"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L"}.get(k, k) for k in chord.split("+")]
        codes = [self._code(n) for n in names]
        for c in codes[:-1]:
            self.t.XTestFakeKeyEvent(self.d, c, 1, 0)
        at = time.monotonic()
        self.t.XTestFakeKeyEvent(self.d, codes[-1], 1, 0)
        for c in reversed(codes):
            self.t.XTestFakeKeyEvent(self.d, c, 0, 0)
        self.x.XSync(self.d, 0)
        return at

    def hold(self, chord, seconds):
        """Lean on it: X repeats the last key as it does for a real one."""
        codes = [self._code({"ctrl": "Control_L", "shift": "Shift_L", "alt": "Alt_L"}.get(k, k)) for k in chord.split("+")]
        for c in codes:
            self.t.XTestFakeKeyEvent(self.d, c, 1, 0)
        self.x.XSync(self.d, 0)
        time.sleep(seconds)
        for c in reversed(codes):
            self.t.XTestFakeKeyEvent(self.d, c, 0, 0)
        self.x.XSync(self.d, 0)

    def move(self, x, y):
        self.t.XTestFakeMotionEvent(self.d, -1, int(x), int(y), 0)
        self.x.XSync(self.d, 0)

    def click(self, button=1):
        at = time.monotonic()
        self.t.XTestFakeButtonEvent(self.d, button, 1, 0)
        self.t.XTestFakeButtonEvent(self.d, button, 0, 0)
        self.x.XSync(self.d, 0)
        return at


def kitty(*args):
    return subprocess.check_output(["kitty", "@", "--to", sock, *map(str, args)], text=True).strip()


def spots():
    return json.loads(kitty("kitten", HERE / "probe_open.py"))


def swaps():
    """Every frame recorded since `frames` was made. Start over with a new file, never by emptying this one: kitty may be halfway through a frame,
    and the rest of it would be read as a size."""
    with frames.open("rb") as f:
        while len(header := f.read(16)) == 16:
            at, h, w = struct.unpack("dii", header)
            data = f.read(w * h * 4)
            if len(data) < w * h * 4:
                return                                # kitty is still writing this one: what comes next is the rest of it, not a header
            yield at, Image.frombytes("RGBA", (w, h), data, "raw", "RGBA", 0, -1)


def settle(still=.16, limit=6):
    """Wait until kitty has stopped drawing (the recording stops growing)."""
    end, last, since = time.monotonic() + limit, -1, time.monotonic()
    while time.monotonic() < end:
        size = frames.stat().st_size
        if size != last:
            last, since = size, time.monotonic()
        elif time.monotonic() - since > still:
            return
        time.sleep(.01)


def same(a, b):
    """Equal but for one level of software rounding."""
    return a.size == b.size and max(high for _low, high in ImageChops.difference(a, b).getextrema()) <= 1


def first(seen, wanted, since):
    """The first swap from which the picture is the settled one."""
    return next(at for at, pic in seen if at >= since and same(pic, wanted))


P_ = Input()
W, H = (int(v) for v in subprocess.check_output(["xdotool", "getwindowgeometry", "--shell", xid], text=True).split("WIDTH=")[1].replace("HEIGHT=", "").split()[:2])
REST = (W - 20, H - 20)
for conf in (("confirm_os_window_close=-1", "map f7 close_tab", "map f8 close_window_with_confirmation"),):
    kitty("load-config", *(x for c in conf for x in ("--override", c)))
time.sleep(1.5)
P_.move(*REST)
time.sleep(.3)
at = spots()
print("spots", at, flush=True)
tab = at["tabs"][-1]                    # the tab whose program is not a busy agent: kitty itself would ask there


def opener(route):
    if route == "typed":                # the floor: one letter echoed in the pane, drawn by the same kitty, captured the same way
        return lambda: P_.key("a")
    if route == "chord":
        return lambda: P_.key("ctrl+shift+q")
    if route in ("kitty-tab", "kitty-pane"):
        return lambda: P_.key("F7" if route == "kitty-tab" else "F8")
    if route == "settings":
        return lambda: P_.key("F6")
    if route == "palette":
        return lambda: P_.key("ctrl+alt+v")
    if route in ("cross", "middle", "menu", "menu-close"):
        def point():
            P_.move(*(tab["cross"] if route == "cross" else tab["row"]))
            time.sleep(.25)
            if route == "menu-close":
                P_.click(3)
                time.sleep(1.1)
                menu = spots()["menu"]
                x, y = menu["place"]
                _, top, _, bottom, _ = menu["hits"][-1]
                P_.move(x + 60 * at["scale"], y + (top + bottom) / 2)
                time.sleep(.25)
            return P_.click({"middle": 2, "menu": 3}.get(route, 1))
        return point
    raise SystemExit(f"no route {route}")


def main():
    kitty("focus-tab", "--match", f"id:{tab['id']}")
    time.sleep(.5)
    rows = {}
    for route in ROUTES:
        began = time.monotonic()
        go, opened, gone, blank = opener(route), [], [], 0
        for rep in range(REPS + 1):
            frames.unlink(missing_ok=True), frames.touch()
            record.touch()
            t0 = go()
            settle(.3)
            t1 = P_.key("Escape")
            settle(.16)
            record.unlink(missing_ok=True)
            P_.move(*REST)
            seen = list(swaps())
            during = [s for s in seen if s[0] < t1]
            after = [s for s in seen if s[0] >= t1]
            if len([1 for s in during if s[0] >= t0]) == 0 or not after:
                print(f"{route}: nothing was drawn (rep {rep}: {len(during)} before, {len(after)} after)", flush=True)
                continue
            shown = during[-1][1]
            if rep == 0:                      # the first one fills caches: shown, not counted
                shown.convert("RGB").save(out / f"{theme}-open-{route}.png")
                continue
            opened.append((first(seen, shown, t0) - t0) * 1000)
            gone.append((first(seen, after[-1][1], t1) - t1) * 1000)
            time.sleep(1.2 if route in ("settings", "palette") else .05)        # a person reads a card: the next one is ready by then
        if opened:
            rows[route] = dict(n=len(opened), first=round(statistics.median(opened), 1), worst=round(max(opened), 1), gone=round(statistics.median(gone), 1))
            print(f"{route:11} n={len(opened):2} first {rows[route]['first']:6} ms (worst {rows[route]['worst']:6})   gone {rows[route]['gone']:6} ms   ({time.monotonic() - began:.0f} s)", flush=True)
            (out / "open-times.json").write_text(json.dumps(rows))


if not os.environ.get("BENCH_LIBRARY"):
    main()
