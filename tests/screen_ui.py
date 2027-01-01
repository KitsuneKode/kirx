"""One walk through the workspace, on whichever test screen look.sh is drawing (its desk-1 and desk-4 scenes).

tour   open a tab, split to four panes, open and close the search card and a tab menu, slim and widen the sidebar. Every step is checked in
       kitty's own state and pictured; tests/smoke_screen.sh lays the two screens' pictures side by side.
feel   the same actions timed on the hidden Hyprland: input to the first changed picture, and the cost of each frame (tests/bench_feel.sh)."""
import json
import os
from pathlib import Path
import statistics
import subprocess
import sys
import threading
import time

mode, sock, out, work, theme, screen, lib = sys.argv[1:8]
out, work = Path(out), Path(work)
HERE = Path(__file__).resolve().parent
SPLIT = "ctrl+shift+Return"      # named: after the word "key" a secret scanner takes the chord for one


def kitty(*args):
    return subprocess.check_output(["kitty", "@", "--to", sock, *args], text=True)


def x(*args):
    return subprocess.check_output(["xdotool", *map(str, args)], text=True)


def tabs():
    return json.loads(kitty("ls"))[0]["tabs"]


def active():
    tab = next(t for t in tabs() if t["is_active"])
    return tab, next(w for w in tab["windows"] if w["is_active"])


def bar():
    kitty("kitten", str(HERE / "probe_pxbar.py"), str(work / "bar.json"))
    return next(iter(json.loads((work / "bar.json").read_text())["windows"].values()))


def geometry():
    return json.loads(kitty("kitten", str(HERE / "probe_card_geometry.py")))[0]


def left():
    """Where the panes start: the sidebar's width in pixels."""
    return min(c[0] for c in geometry()["cells"].values())


def until(what, check, wait=5):
    end = time.monotonic() + wait
    while not (got := check()):
        if time.monotonic() > end:
            raise SystemExit(f"FAIL: {what}")
        time.sleep(.05)
    return got


def origin():
    ident = x("search", "--class", "kl-look").split()[0]
    at = next(line for line in x("getwindowgeometry", ident).splitlines() if "Position" in line)
    return [int(v) for v in at.split()[1].split(",")]


def row(number):
    """A point on the name of the Nth tab in the sidebar."""
    hit = [h for h in hits() if h[0] == "tab"][number]
    ox, oy = origin()
    return ox + 110, oy + (hit[1] + hit[2]) // 2


def hits():
    return bar()["hits"]


def shot(name, still=True):
    path = out / f"{theme}-{name}.png"
    last = None
    for _ in range(25 if still else 1):      # two pictures in a row agree: nothing is still moving
        subprocess.run(["bash", "-c", f'SCREEN_DISPLAY=$DISPLAY; . "$1"; screen_shot "$2"', "shot", lib, str(path)], check=True)
        now = path.read_bytes()
        if now == last:
            break
        last = now
        time.sleep(.1)
    print("  ", path.name, flush=True)


def modal():
    return any("kittymux_modal" in json.dumps(w.get("user_vars", {})) for w in active()[0]["windows"])


def rest():
    x("mousemove", *(int(v) - 40 for v in x("getdisplaygeometry").split()))


def tour():
    rest()
    first = active()[0]["id"]
    assert len(tabs()) == 3
    shot("1-start")
    x("key", "ctrl+shift+t")
    until("no new tab", lambda: len(tabs()) == 4 and active()[0]["id"] != first)
    time.sleep(.6)
    shot("2-new-tab")
    print("ok  a chord opens a tab")
    for chord, count in ((SPLIT, 2), ("ctrl+alt+Return", 3), ("ctrl+alt+Return", 4)):
        x("key", chord)
        until(f"{chord} did not split to {count}", lambda: len(active()[0]["windows"]) == count)
    time.sleep(.6)
    assert len(geometry()["cards"]) == 4, "not four cards"
    shot("3-four-panes")
    print("ok  three chords split it into four panes")
    x("type", "--delay", 30, "echo Hello_World 123")
    until("the typed text did not arrive", lambda: "echo Hello_World 123" in kitty("get-text", "--match", f"id:{active()[1]['id']}"))
    shot("4-typed")
    print("ok  typed text arrives, with shift")
    x("key", "ctrl+shift+p")
    until("the search card did not open", modal)
    time.sleep(1.5)
    shot("5-search-card")
    x("key", "Escape")
    until("Escape did not close the search card", lambda: not modal())
    print("ok  the search card opens, and one Escape closes it")
    x("mousemove", *row(1))
    time.sleep(.3)
    before = active()[1]["id"]
    x("click", 3)
    until("a right-click did not open the tab menu", lambda: active()[1]["id"] != before)
    time.sleep(1)
    shot("6-tab-menu")
    x("key", "Escape")
    until("Escape did not close the tab menu", lambda: active()[1]["id"] == before)
    print("ok  a right-click opens the tab menu, and one Escape closes it")
    rest()
    wide = left()
    x("key", "ctrl+alt+backslash")
    until("the sidebar did not get slim", lambda: left() < wide)
    time.sleep(.6)
    shot("7-slim-sidebar")
    x("key", "ctrl+alt+backslash", "sleep", .8, "key", "ctrl+alt+backslash")
    until("the sidebar did not come back", lambda: left() == wide)
    time.sleep(.6)
    shot("8-wide-again")
    print("ok  the sidebar goes slim, away and wide again")
    (out / f"{theme}-geometry.json").write_text(json.dumps(geometry()))


# ── feel ─────────────────────────────────────────────────────────────────────
def table(path, kinds):
    """Whole lines only: the writer may be in the middle of the last one."""
    text = Path(path).read_text()
    return [[k(v) for k, v in zip(kinds, line.split())] for line in text[:text.rfind("\n") + 1].splitlines() if len(line.split()) == len(kinds)]


def at_most(values, share):
    values = sorted(values)
    return values[min(len(values) - 1, int(share * len(values)))]


def chip_clock(samples):
    """The chip's own clock while the walk runs: a slow clock and slow drawing are different news."""
    path = next(Path("/sys/devices").glob("pci*/*/drm/card*/gt_act_freq_mhz"), None)
    while path:
        samples.append(int(path.read_text()))
        time.sleep(.05)


def feel():
    hz = float(os.environ["KMX_MODES"].split("@")[1].split("x")[0])
    budget = {165: 6.0, 200: 5.0}.get(round(hz), 1000 / hz)
    marks = []

    def act(name, *words, wait=.5, undo=None, settle=.45):
        marks.append([name, time.monotonic_ns(), 0])
        x(*words)
        time.sleep(wait)
        marks[-1][2] = time.monotonic_ns()
        if undo:
            undo()
            time.sleep(settle)

    only = os.environ.get("KMX_ONLY", "").split()
    clock = []
    threading.Thread(target=chip_clock, args=(clock,), daemon=True).start()
    panes = len(active()[0]["windows"])
    shell = active()[1]["id"]
    rest()
    time.sleep(1)
    shot(f"feel-{panes}-{hz:g}", still=False)      # what was timed
    time.sleep(.5)
    marks.append(["rest", time.monotonic_ns(), 0])
    time.sleep(2)
    marks[-1][2] = time.monotonic_ns()

    def typing():
        for c in "the quick brown fox jumps over a lazy dog":
            act("typing", "key", "--delay", 30, {" ": "space"}.get(c, c), wait=.16)
        x("key", "ctrl+u")
        time.sleep(.3)

    def switching():
        for i in range(14):
            act("tab switch", "key", "ctrl+shift+Right" if i % 2 == 0 else "ctrl+shift+Left", wait=.4)

    def splitting():
        def close():
            kitty("close-window", "--match", f"id:{max(w['id'] for w in active()[0]['windows'])}")
        for _ in range(7):
            act("split", "key", SPLIT, wait=.6, undo=close)

    def menus():
        x("mousemove", *row(1))
        time.sleep(.4)
        for _ in range(7):
            act("tab menu", "click", 3, wait=1.1, undo=lambda: x("key", "Escape"))
        rest()
        time.sleep(.4)

    def cards():
        for _ in range(5):
            act("search card", "key", "ctrl+shift+p", wait=1.4, undo=lambda: x("key", "Escape"))

    def toggling():
        ox, oy = origin()
        for _ in range(8):
            hit = next(h for h in hits() if h[4] == "collapse")
            x("mousemove", ox + (hit[5] + hit[6]) // 2, oy + (hit[1] + hit[2]) // 2)
            time.sleep(.35)
            act("sidebar toggle", "click", 1, wait=.6)
        rest()
        time.sleep(.4)

    def sweeping():
        rows = [h for h in hits() if h[0] == "tab"]
        ox, oy = origin()
        top, bottom, steps = oy + rows[0][1], oy + rows[-1][2], 90
        words = []
        for i in range(8 * steps):      # down and up, a new point every 4 ms
            part = i % (2 * steps)
            part = part if part < steps else 2 * steps - part
            words += ["mousemove", ox + 110, top + (bottom - top) * part // steps, "sleep", .004]
        act("pointer sweep", *words, wait=.2)
        rest()

    steps = {"typing": typing, "tab switch": switching, "split": splitting, "tab menu": menus, "search card": cards, "sidebar toggle": toggling,
             "pointer sweep": sweeping}
    for name, step in steps.items():
        if not only or name.replace(" ", "-") in only:
            step()
    assert active()[1]["id"] == shell and len(active()[0]["windows"]) == panes, "the walk did not end where it began"
    x("key", "a", "sleep", .1, "key", "BackSpace")      # kitty's last timings come out with the next frames
    time.sleep(.4)

    flips = [f for f in table(os.environ["KMX_FRAMES"], (int,) * 5)]
    drawn = table(work / "kitty.frames", (int, int, int, int, float))
    inputs = [line.split(" ", 2) for line in Path(os.environ["KMX_INPUTS"]).read_text().splitlines()]
    inputs = [(int(t), word) for t, word, *_ in inputs]
    actions = {}
    strays = sum(1 for f in flips if marks[0][1] < f[1] < marks[0][2])
    for name, start, end in marks[1:]:
        a = actions.setdefault(name, dict(first=[], main=[], work=[], chip=[], cpu=[], parts=[], silent=0, gaps=[]))
        event = next((t for t, word in inputs if start < t < end and (name != "pointer sweep" or word == "move")), None)
        seen = [f for f in flips if event and f[1] > event and f[1] < end and f[4] > 0]
        frames = [d for d in drawn if event and event < d[0] < end]
        a["work"] += [(d[3] - d[0]) / 1e6 for d in frames]
        a["cpu"] += [(d[1] - d[0]) / 1e6 for d in frames]
        a["chip"] += [d[4] for d in frames]
        if not seen:
            a["silent"] += 1
            continue
        if name == "pointer sweep":      # every picture belongs to a move: the time since the last move the picture can know of, and the gaps
            moves = [t for t, word in inputs if word == "move" and start < t < end]
            a["gaps"] = [(q[3] - p[3]) / 1e6 for p, q in zip(seen, seen[1:])]
            for d in frames:
                shown = next((f for f in seen if f[1] >= d[1]), None)
                known = [t for t in moves if t < d[0]]
                if shown and known:
                    a["first"].append((shown[3] - known[-1]) / 1e6)
            continue
        first = seen[0]
        a["first"].append((first[3] - event) / 1e6)
        a["main"].append((max(seen, key=lambda f: f[4])[3] - event) / 1e6)      # a menu: first the cursor goes hollow, then the menu is there
        mine = [d for d in frames if d[1] <= first[1]]
        if mine:
            d = mine[-1]
            a["parts"].append([(b - c) / 1e6 for c, b in zip((event, d[0], d[1], first[1], first[2]), (d[0], d[1], first[1], first[2], first[3]))])
    report = dict(panes=panes, hz=hz, budget_ms=budget, slow_ms=os.environ.get("KMX_SLOW_MS", ""), load=os.getloadavg()[0], cards=(work / "world/state/cards-on").exists(), strays_at_rest=strays, actions={},
                  chip_mhz=[at_most([c for c in clock if c] or [0], p) for p in (.1, .5, .9)])
    print(f"{panes} pane{'s' * (panes > 1)}, cards {'on' if report['cards'] else 'off'}, {hz:g} Hz, budget {budget} ms, load {report['load']:.0f}, pictures at rest in 2 s: {strays}, chip {'/'.join(map(str, report['chip_mhz']))} MHz (10/50/90 %)")
    print(f"{'action':15}{'n':>4} | input to changed picture (ms) | the main change | one kitty frame (ms)        | over  | chip   ")
    print(f"{'':15}{'':>4} | median   p95  worst           | median    p95 | n    median   p95  worst    | budget| median ")
    for name, a in actions.items():
        if not a["first"] or not a["work"]:
            raise SystemExit(f"FAIL: {name}: no changed picture ({a['silent']} times)")
        row_ = {}
        for key in ("first", "main", "work", "chip", "cpu", "gaps"):
            if a[key]:
                row_[key] = dict(n=len(a[key]), median=statistics.median(a[key]), p95=at_most(a[key], .95), worst=max(a[key]))
        row_["over"] = sum(w > budget for w in a["work"]) / len(a["work"])
        row_["silent"] = a["silent"]
        if a["parts"]:
            row_["parts"] = dict(zip(("before_kitty_draws", "kitty_cpu", "kitty_to_hyprland_picture", "hyprland_chip", "wait_for_refresh"),
                                     (statistics.median(p) for p in zip(*a["parts"]))))
        report["actions"][name] = row_
        f, w = row_["first"], row_["work"]
        main = f"{row_['main']['median']:6.1f} {row_['main']['p95']:6.1f}" if a["main"] else "     -      -"
        print(f"{name:15}{f['n']:4} | {f['median']:6.1f} {f['p95']:5.1f} {f['worst']:6.1f}           | {main} | {w['n']:<4} {w['median']:6.1f} {w['p95']:5.1f} {w['worst']:6.1f}    |"
              f" {row_['over']:4.0%}  | {row_['chip']['median']:5.1f}" + (f"   {a['silent']} without a change" if a["silent"] else ""))
    for name, row_ in report["actions"].items():
        if "parts" in row_:
            print(f"{name:15} its first changed picture, median ms: " + ", ".join(f"{k.replace('_', ' ')} {v:.1f}" for k, v in row_["parts"].items()))
    if "pointer sweep" in report["actions"]:
        gaps = actions["pointer sweep"]["gaps"]
        print(f"pointer sweep: {sum(g > 1500 / hz for g in gaps)} of {len(gaps)} pictures came later than the next refresh")
    name = os.environ.get("KMX_NAME") or f"{panes}-panes-{hz:g}hz"
    (out / f"{name}.json").write_text(json.dumps(report, indent=1))
    raw = {"screen": flips, "kitty": drawn, "inputs": inputs, "marks": marks}      # every time behind the table
    (out / f"{name}-raw.json").write_text(json.dumps(raw))


{"tour": tour, "feel": feel}[mode]()
