"""A tab kept in Rex beside a plain one, in one kitty, in turns: opening, key to screen, a large `cat`, memory, idle processor time.
Needs Rex and a screen of its own (tests/xvfb.sh). Times are taken from the pixels: kirX's own clock would not see what a person waits for.

    flock -o /tmp/kirx-rigs.lock timeout 120 python3 tests/bench_kept.py"""
import ctypes as c
import json
import os
from pathlib import Path
import statistics
import sys
import time

from kept_lab import ROOT, Lab, missing, until

MARK, OTHER = (254, 0, 253), (3, 251, 4)
PAINTER = r'''
import os, subprocess, sys, termios, tty
tty.setraw(0)
rows = os.get_terminal_size().lines
n = 0
def paint(c):
    os.write(1, b"".join(b"\x1b[%d;1H\x1b[48;2;%d;%d;%dm\x1b[K" % (r, *c) for r in range(rows // 2, rows // 2 + 2)) + b"\x1b[m")
paint((3, 251, 4))
while True:
    k = os.read(0, 64)
    if k == b"q": break
    if k == b"c":
        subprocess.run(["cat", sys.argv[1]])
        os.write(1, b"\x1b[2J")
    n += 1
    paint((254, 0, 253) if n % 2 else (3, 251, 4))
'''


class Screen:
    """Keys in and pixels out, without a helper process for each."""
    def __init__(self, display):
        self.x, self.t = c.CDLL("libX11.so.6"), c.CDLL("libXtst.so.6")
        for name, result, *args in (("XOpenDisplay", c.c_void_p, c.c_char_p), ("XDefaultRootWindow", c.c_ulong, c.c_void_p),
                                    ("XGetImage", c.c_void_p, c.c_void_p, c.c_ulong, *[c.c_int] * 2, *[c.c_uint] * 2, c.c_ulong, c.c_int),
                                    ("XDestroyImage", c.c_int, c.c_void_p), ("XFlush", c.c_int, c.c_void_p),
                                    ("XStringToKeysym", c.c_ulong, c.c_char_p), ("XKeysymToKeycode", c.c_ubyte, c.c_void_p, c.c_ulong)):
            f = getattr(self.x, name)
            f.restype, f.argtypes = result, args
        self.t.XTestFakeKeyEvent.argtypes = [c.c_void_p, c.c_uint, c.c_int, c.c_ulong]
        self.d = self.x.XOpenDisplay(display.encode())
        self.root = self.x.XDefaultRootWindow(self.d)

    def key(self, name):
        code = self.x.XKeysymToKeycode(self.d, self.x.XStringToKeysym(name.encode()))
        for down in (1, 0):
            self.t.XTestFakeKeyEvent(self.d, code, down, 0)
        self.x.XFlush(self.d)

    def shows(self, colour, box):
        image = self.x.XGetImage(self.d, self.root, *box, 0xffffffff, 2)
        # width, height, xoffset, format, then the pixels
        data = c.cast(image + 16, c.POINTER(c.c_void_p))[0]
        raw = c.string_at(data, box[2] * box[3] * 4)
        self.x.XDestroyImage(image)
        return bytes(colour[::-1]) in raw

    def wait(self, colour, box, since, limit=30):
        while not self.shows(colour, box):
            assert time.perf_counter() - since < limit, f"{colour} never came"
            time.sleep(.0002)
        return (time.perf_counter() - since) * 1000


def pss(pid):
    try:
        return int(next(x for x in Path(f"/proc/{pid}/smaps_rollup").read_text().splitlines() if x.startswith("Pss:")).split()[1]) / 1024
    except (OSError, StopIteration):
        return 0


def tree(pid):
    found = [pid]
    for p in found:
        for t in Path(f"/proc/{p}/task").glob("*/children"):
            found += map(int, t.read_text().split())
    return found


def ticks(pids):
    got = []
    for p in pids:
        try:
            got.append(Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split())
        except OSError:                                     # a helper that is done
            pass
    return sum(int(f[11]) + int(f[12]) for f in got) / os.sysconf("SC_CLK_TCK")


def spread(values):
    values = sorted(values)
    return {"median": round(statistics.median(values), 2), "p95": round(values[int(len(values) * .95)], 2), "n": len(values)}


def main():
    if gone := missing():
        print("SKIP: needs " + gone)
        return
    lab = Lab()
    try:
        lab.start_server()
        (lab.home / "home/.bashrc").write_text(r'PS1="\[\e[48;2;%d;%d;%dm\]  \[\e[m\] "' % MARK + "\n")
        big = lab.home / "big"
        big.write_text("".join(f"\x1b[3{i % 8}m{i:07d}\x1b[m the quick brown fox jumps over the lazy dog, again and again\n" for i in range(400_000)))
        (lab.home / "painter.py").write_text(PAINTER)
        k = lab.kitty("-o", "remember_window_size=no", "-o", "initial_window_width=1100", "-o", "initial_window_height=720", "sleep", "1000")
        screen = Screen(lab.display)
        time.sleep(2)
        out = {"load": os.getloadavg()[0]}
        kinds = {"plain": ["--env=KIRX_KEPT_WAS=no"], "kept": []}
        keep = {"plain": [], "kept": [str(ROOT / "native/target/release/kirx-rex-attach"), str(ROOT / "bin/kittymux"), "rex", "keep", "--"]}
        top, middle = (0, 0, 1100, 90), (700, 300, 8, 150)

        def launch(how, *command):
            return int(k.rc("launch", "--type=tab", *kinds[how], *(keep[how] if command else []), *command))

        opened = {h: [] for h in kinds}
        for i in range(22):
            how = ("plain", "kept")[i % 2]
            t = time.perf_counter()
            wid = launch(how)
            took = screen.wait(MARK, top, t)
            if i > 1:
                opened[how].append(took)
            k.rc("send-text", "--match", f"id:{wid}", "exit\r")
            until("the tab stayed", lambda: wid not in k.panes())
            until("the closed tab is still on the screen", lambda: not screen.shows(MARK, top), step=.01)
            time.sleep(.1)
        out["open_ms"] = {h: spread(v) for h, v in opened.items()}

        tabs, keys, cats = {}, {h: [] for h in kinds}, {h: [] for h in kinds}
        for how in kinds:
            t = time.perf_counter()
            tabs[how] = launch(how, "python3", str(lab.home / "painter.py"), str(big))
            screen.wait(OTHER, middle, t)
            time.sleep(.5)
        state = dict.fromkeys(kinds, 0)

        def press(how, key):
            colour = (MARK, OTHER)[state[how] % 2]
            state[how] += 1
            t = time.perf_counter()
            screen.key(key)
            return screen.wait(colour, middle, t)

        for turn in range(8):
            for how in kinds:
                k.rc("focus-window", "--match", f"id:{tabs[how]}")
                time.sleep(.4)
                for i in range(21):
                    took = press(how, "a")
                    if i:
                        keys[how].append(took)
                    time.sleep(.013 + i % 7 * .003)
                if turn % 3 == 0:
                    cats[how].append(big.stat().st_size / 1e6 / press(how, "c") * 1000)
                    time.sleep(.3)
        out["key_ms"] = {h: spread(v) for h, v in keys.items()}
        out["cat_mb_s"] = {h: [round(x, 1) for x in v] for h, v in cats.items()}
        for wid in tabs.values():
            k.rc("send-text", "--match", f"id:{wid}", "q")
        time.sleep(.5)

        many, memory, idle = 10, {}, {}
        programs = lambda: tree(k.proc.pid) + tree(lab.server.pid)
        weigh = lambda: sum(map(pss, set(programs()) - {k.proc.pid}))      # kitty itself needs the same for both
        for turn, how in enumerate(("plain", "plain", "kept")):  # the first round warms things up, and counts for nobody
            time.sleep(1)
            before = weigh()
            wids = [launch(how) for _ in range(many)]
            time.sleep(13 if turn else 1)                        # the layout is saved once, and then nothing more may happen
            memory[how] = round((weigh() - before) / many, 1)
            pids = programs()
            a = {p: ticks([p]) for p in pids}
            time.sleep(8 if turn else 0)
            idle[how] = round(sum(max(0, ticks([p]) - a[p]) for p in pids) / 8 * 100, 2)
            if "-v" in sys.argv:
                print(how, {Path(f"/proc/{p}/comm").read_text().strip() + str(p): round(ticks([p]) - a[p], 2) for p in pids if ticks([p]) - a[p] > .005})
            for wid in wids:
                k.rc("close-window", "--match", f"id:{wid}")
        out["mb_per_tab"], out["idle_cpu_percent_10_tabs"] = memory, idle
        print(json.dumps(out, indent=1))
    finally:
        lab.close()


if __name__ == "__main__":
    sys.exit(main())
