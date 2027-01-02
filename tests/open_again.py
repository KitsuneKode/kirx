"""Opening the same card again and again, and what the waiting program costs in memory. Runs through tests/profile_again.sh in a private Xvfb.

Check (tests/smoke_again.sh): every one of ten cards is a copy made by the one waiting program, a character no font has loaded yet is drawn, a
second kitty uses the same program, no card stays behind, and nothing waits once both kitties have let go.

Times: search is opened ten times in a row, the next key 150 ms after the one before (or as soon as the closed card is off the screen).
`first finished frame` as in open_times.py. Memory: the proportional set size (PSS) of every kitty and of kirX's waiting programs, with one
kitty and then with three of the same session, after they have been quiet for a while."""
import json
import os
from pathlib import Path
import runpy
import statistics
import subprocess
import sys
import time

from PIL import Image

HERE = Path(__file__).resolve().parent
if sys.argv[1:] == ["writer"]:
    runpy.run_path(str(HERE / "open_times.py"))

os.environ["BENCH_LIBRARY"] = "1"
B = runpy.run_path(str(HERE / "open_times.py"))
swaps, settle, same, kitty = (B[n] for n in ("swaps", "settle", "same", "kitty"))
key, frames, record, out, root, pid = B["P_"].key, B["frames"], B["record"], B["out"], B["root"], int(B["pid"])
EVERY, TIMES, ROUNDS = .150, 10, int(os.environ.get("BENCH_ROUNDS", 4))
CHORD = os.environ.get("BENCH_CHORD", "ctrl+alt+v")


class Tail:
    """The recording as it grows."""

    def __init__(self):
        self.at, self.seen = 0, []

    def new(self):
        import struct
        with frames.open("rb") as f:
            f.seek(self.at)
            while len(head := f.read(16)) == 16:
                t, h, w = struct.unpack("dii", head)
                data = f.read(w * h * 4)
                if len(data) < w * h * 4:
                    break
                self.at = f.tell()
                self.seen.append((t, Image.frombytes("RGBA", (w, h), data, "raw", "RGBA", 0, -1)))
        return self.seen

    def until(self, picture, since, wait=4):
        end = time.monotonic() + wait
        done = 0
        while time.monotonic() < end:
            seen = self.new()
            for t, pic in seen[done:]:
                if t >= since and same(pic, picture):
                    return t
            done = len(seen)
            time.sleep(.004)
        raise SystemExit("the picture never came")


def times():
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    time.sleep(3)                                            # whatever waits has loaded
    key(CHORD)
    end = time.monotonic() + 5
    while not frames.stat().st_size and time.monotonic() < end:
        time.sleep(.01)
    settle(.5)
    shown = list(swaps())[-1][1]
    key("Escape")
    settle(.5)
    rest = list(swaps())[-1][1]
    assert not same(shown, rest), "no card came"
    shown.convert("RGB").save(out / "again.png")
    rounds = []
    for _ in range(ROUNDS):
        frames.unlink(missing_ok=True), frames.touch()
        time.sleep(2.5)
        tail, row, at = Tail(), [], 0
        for _n in range(TIMES):
            time.sleep(max(0, at + EVERY - time.monotonic()))
            at = key(CHORD)
            row.append((tail.until(shown, at) - at) * 1000)
            gone = key("Escape")
            tail.until(rest, gone)
        rounds.append(row)
    left = []
    for _ in range(ROUNDS if waiting() else 0):              # what a card costs after the program has left: it is gone, and kitty learns it now
        for p in waiting():
            os.kill(p, 9)
        frames.unlink(missing_ok=True), frames.touch()
        time.sleep(.5)
        tail, at = Tail(), key(CHORD)
        left.append((tail.until(shown, at) - at) * 1000)
        tail.until(rest, key("Escape"))
        time.sleep(3)
    record.unlink()
    nth = [round(statistics.median(r[n] for r in rounds), 1) for n in range(TIMES)]
    worst = [round(max(r[n] for r in rounds), 1) for n in range(TIMES)]
    print("nth opening, ms (median of %d rounds):" % ROUNDS, *(f"{n + 1}:{ms}" for n, ms in enumerate(nth)), flush=True)
    print("worst:                                ", *(f"{n + 1}:{ms}" for n, ms in enumerate(worst)), flush=True)
    if left:
        print(f"first opening after the program has left: {statistics.median(left):.1f} (worst {max(left):.1f})", flush=True)


def pss(p):
    for line in Path(f"/proc/{p}/smaps_rollup").read_text().splitlines():
        if line.startswith("Pss:"):
            return int(line.split()[1]) / 1024


def waiting():
    """kirX's own programs of this session: nothing on screen, and not a pane."""
    found = []
    for p in Path("/proc").iterdir():
        try:
            if p.name.isdigit() and b"kittymux_warm" in (p / "cmdline").read_bytes() and str(root).encode() in (p / "environ").read_bytes():
                found.append(int(p.name))
        except OSError:
            pass
    return found


def children(p):
    return [int(c) for c in Path(f"/proc/{p}/task/{p}/children").read_text().split()]


def until(what, good, wait=10):
    end = time.monotonic() + wait
    while not good():
        assert time.monotonic() < end, what
        time.sleep(.02)


def is_open():
    """Is a card open, as far as kitty knows?"""
    return len(json.loads(kitty("ls"))[0]["tabs"][0]["windows"]) > panes


def check():
    until("nothing waits", waiting)
    time.sleep(2)                                            # it has loaded
    (parent,) = waiting()
    assert len(list(Path(f"/proc/{parent}/task").iterdir())) == 1, "a copy has no second thread, and would wait for it"
    if os.environ.get("KITTYMUX_PAINTER") != "cairo":
        # Asked for auto/rust, neither kitty nor the waiting helper may load Cairo/GI/Pango/rsvg.
        for label, proc_pid in (("kitty", pid), ("waiting helper", parent)):
            maps = Path(f"/proc/{proc_pid}/maps").read_text().lower()
            assert "libkirx_paint" in maps, f"{label} did not map kirX's native painter"
            bad = [k for k in ("_cairo", "pycairo", "libpango", "librsvg", "libgirepository", "_gi.cpython") if k in maps]
            assert not bad, f"{label} loaded Cairo/GI/Pango/rsvg under default Rust painter: {bad}"
    seen = set()
    for n in range(TIMES):
        at = key(CHORD)
        until(f"opening {n + 1} is not a copy of the waiting program", lambda: children(parent), 3)
        seen.update(children(parent))
        time.sleep(max(0, at + EVERY - time.monotonic()))
        key("Escape")
        until(f"card {n + 1} stayed", lambda: not children(parent) and not is_open())
    assert len(seen) == TIMES and waiting() == [parent], (seen, waiting())
    print(f"ok  {TIMES} openings one after the other, each a copy of the same program")
    frames.unlink(missing_ok=True), frames.touch()
    record.touch()
    key(CHORD)
    until("no card", lambda: children(parent))
    for text in ("\u6f22", "\U0001f600"):
        settle(.5)
        size = frames.stat().st_size
        subprocess.run(["xdotool", "type", text], check=True)
        until(f"{text!r} was never drawn", lambda: frames.stat().st_size > size, 5)
    settle(.4)
    list(swaps())[-1][1].convert("RGB").save(out / "again-typed.png")
    record.unlink()
    key("Escape")
    until("the card stayed", lambda: not children(parent) and not is_open())
    print("ok  characters of fonts nobody loaded before are drawn")
    more = another("-o", "background=#f4e9c8", "-o", "foreground=#203a5c", "-o", "font_size=17", "-o", "initial_window_width=700", "-o", "initial_window_height=500")
    try:
        time.sleep(5)
        assert waiting() == [parent], ("a second kitty has its own", waiting())
        parent = two_at_once(more, parent)
    finally:
        more.terminate()
        assert more.wait(10) == 0, f"second kitty exited {more.returncode}"
    os.kill(parent, 9)                                       # the next card starts the ordinary way, and another one waits afterwards
    key(CHORD)
    until("no card without the waiting program", is_open, 8)
    key("Escape")
    until("nobody waits again", lambda: waiting() and waiting() != [parent])
    (parent,) = waiting()

    def serves():                                            # one that is still loading ends by another way than one that waits
        key(CHORD)
        until("no card", is_open, 8)
        copied = bool(children(parent))
        key("Escape")
        until("the card stayed", lambda: not is_open())
        return copied
    until("the new one never made a card", serves, 20)
    print("ok  a second kitty uses the same one, and a killed one is replaced")
    (out / "parent").write_text(str(parent))
    print("PASS: one waiting program makes every card")


def two_at_once(more, parent):
    """Two kitties that look nothing alike open search in the same moment. Each card must be the one its own kitty gets without the waiting
    program, pixel for pixel: colours, size, tabs, and what its agents do."""
    theirs = f"unix:{root}/run/mykitty-{more.pid}"
    kit = Path(os.environ.get("KMX_TREE") or HERE.parent) / "python/modal-kit.py"
    sock, xid = B["sock"], B["xid"]
    windows = {sock: int(xid), theirs: int(subprocess.check_output(["xdotool", "search", "--onlyvisible", "--pid", str(more.pid)], text=True).split()[0])}

    def to(s, *args):
        return subprocess.Popen(["kitty", "@", "--to", s, "action", "kitten", str(kit), "palette"] if not args else ["kitty", "@", "--to", s, *args], stdout=subprocess.DEVNULL)

    def picture(s):
        subprocess.run(["xdotool", "windowraise", str(windows[s]), "sleep", ".3"], check=True)
        subprocess.run(["import", "-window", str(windows[s]), out / "two.png"], check=True)
        return Image.open(out / "two.png").convert("RGBA")

    def shut():
        for s in windows:
            to(s, "send-key", "escape").wait()
        time.sleep(.6)
    os.kill(parent, 9)
    time.sleep(.2)
    bare, alone = {s: picture(s) for s in windows}, {}
    for s in windows:                                        # the ordinary way: a program of its own
        to(s).wait()
        time.sleep(1.2)
        alone[s] = picture(s)
        assert not same(bare[s], alone[s]), "no card came"
    until("nobody waits again while a card is open", lambda: waiting() and waiting() != [parent])
    shut()
    time.sleep(2.5)
    (new,) = waiting()
    for _ in range(3):
        for p in [to(s) for s in windows]:
            p.wait()
        until("the two cards are not both copies of the one program", lambda: len(children(new)) == 2, 3)
        time.sleep(1)
        for n, s in enumerate(windows):
            got = picture(s)
            got.convert("RGB").save(out / f"again-two-{n}.png")
            assert same(got, alone[s]), f"kitty {n + 1}'s card is not the one it gets alone (again-two-{n}.png)"
        shut()
        until("a card stayed", lambda: not children(new))
    print("ok  two kitties with other colours, text size and tabs, at the same time: each gets its own card")
    return new


def another(*options):
    """One more kitty of the same login."""
    env = dict(e.split("=", 1) for e in Path(f"/proc/{pid}/environ").read_text().split("\0") if "=" in e)
    env.pop("LD_AUDIT", None)
    (root / "agent").write_text(" Bash command\n   make\n   Build\n Do you want to proceed?\n ❯ 1. Yes\n   2. No, and tell Claude what to do differently (esc)\n")
    agent = f"""new_tab agent\nlaunch bash -c 'cat {root}/agent; exec -a claude sleep 86400'\n"""        # it needs you: the card says so first
    (root / "one").write_text("new_tab\nlaunch sh\n" + (agent if options else ""))
    with open(root / "more.log", "ab") as log:
        return subprocess.Popen(["kitty", "-o", "linux_display_server=x11", *options, "--session", str(root / "one")], env=env, stdout=log, stderr=log)


def memory():
    kitties, more = [pid], []
    try:
        for count in map(int, os.environ.get("BENCH_KITTIES", "1 3").split()):
            while len(kitties) < count:
                more.append(another())
                kitties.append(more[-1].pid)
            time.sleep(7)
            own, extra = [pss(p) for p in kitties], [pss(p) for p in waiting()]
            print(f"memory, {count} kitt{'y' if count == 1 else 'ies'}: {sum(own):.0f} MB in kitty ({', '.join(f'{v:.0f}' for v in own)}) + {sum(extra):.1f} MB waiting "
                  f"({', '.join(f'{v:.1f}' for v in extra) or 'nothing'})", flush=True)
        for p in waiting():
            os.kill(p, 9)
        time.sleep(1)
        own = [pss(p) for p in kitties]
        print(f"        and after it has left: {sum(own):.0f} MB in kitty ({', '.join(f'{v:.0f}' for v in own)}) + {sum(pss(p) for p in waiting()):.1f} MB waiting", flush=True)
    finally:
        for p in more:
            p.terminate()
            assert p.wait(10) == 0, f"test kitty exited {p.returncode}"


if __name__ == "__main__":
    parts = os.environ.get("BENCH_PARTS", "times memory").split()
    panes = len(json.loads(kitty("ls"))[0]["tabs"][0]["windows"])
    for part in (times, memory, check):
        if part.__name__ in parts:
            part()
