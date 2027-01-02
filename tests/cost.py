"""Drive the private kitty of look.sh (KMX_PERF) through the everyday actions and say what each one costs its main thread.

Software rendering: frames and bytes handed to GL are counted, GPU time is not measured."""
import json
import mmap
import os
import statistics as st
import struct
import subprocess
import sys
import time
from pathlib import Path

SOCK, WIN, PID, OUT, ROOT = sys.argv[1:6]
PROBE = str(Path(__file__).with_name("probe_cost.py"))
ONLY = os.environ.get("COST_ONLY", "").split()
TABS = int(os.environ.get("COST_TABS", "3"))
N = int(os.environ.get("COST_N", "20"))


def k(*args):
    return subprocess.run(["kitty", "@", "--to", SOCK, *args], check=True, capture_output=True, text=True).stdout.strip()


def probe(*args):
    return k("kitten", PROBE, *map(str, args))


def gl():
    with open(Path(OUT, "resize.frames"), "rb") as f, mmap.mmap(f.fileno(), 64, access=mmap.ACCESS_READ) as m:
        return struct.unpack("4Q", m[:32])


def cpu():
    """(main thread ms, whole process ms, times the main thread went to sleep)"""
    main = int(Path(f"/proc/{PID}/task/{PID}/schedstat").read_text().split()[0]) / 1e6
    every = sum(int(p.read_text().split()[0]) for p in Path(f"/proc/{PID}/task").glob("*/schedstat")) / 1e6
    text = Path(f"/proc/{PID}/task/{PID}/status").read_text()
    return main, every, int(text.split("voluntary_ctxt_switches:")[1].split()[0])


def threads():
    out = {}
    for t in Path(f"/proc/{PID}/task").iterdir():
        text, ms = (t / "status").read_text(), int((t / "schedstat").read_text().split()[0]) / 1e6
        name = (t / "comm").read_text().strip()
        old = out.get(name, (0, 0))
        out[name] = old[0] + int(text.split("voluntary_ctxt_switches:")[1].split()[0]), old[1] + ms
    return out


def private():
    return sum(int(x.split()[1]) for x in Path(f"/proc/{PID}/smaps_rollup").read_text().splitlines() if x.startswith("Private_")) / 1024


def xdo(*args):
    subprocess.run(["xdotool", *map(str, args)], check=True)


def wait(ready, what, limit=60):
    end = time.monotonic() + limit
    while not ready():
        assert time.monotonic() < end, f"no end after {limit} s: {what}"
        time.sleep(0.1)


def measure(name, count, go, settle=0.6):
    if ONLY and name not in ONLY:
        return None
    probe("start")
    time.sleep(0.7)
    probe("start")
    g0, c0 = gl(), cpu()
    t0 = time.monotonic()
    if name == os.environ.get("COST_PROFILE"):
        probe("profile")
    extra = go()
    while json.loads(probe("read"))["left"]:
        time.sleep(0.1)
    time.sleep(settle)
    span = time.monotonic() - t0
    if name == os.environ.get("COST_PROFILE"):
        print(probe("profiled"), flush=True)
    g1, c1 = gl(), cpu()
    data = json.loads(probe("read"))
    outer, calls = [ms for _, ms in data["outer"]], data["calls"]
    row = dict(name=name, n=count, span=round(span, 1), python_ms=round(sum(outer) / count, 2), median=round(st.median(outer), 2) if outer else 0,
               worst=round(max(outer), 2) if outer else 0, drawn=len(calls.get("drawn", ())), unchanged=len(calls.get("unchanged", ())),
               frames=g1[0] - g0[0], tex_mb=round((g1[2] - g0[2]) / 2**20, 2), pic_mb=round(data["uploads"] / 2**20, 2),
               main_ms=round(c1[0] - c0[0], 1), all_ms=round(c1[1] - c0[1], 1), sleeps=c1[2] - c0[2],
               calls={key: [len(v), round(st.median(v), 2), round(max(v), 2), round(sum(v), 1)] for key, v in calls.items()}, **(extra if isinstance(extra, dict) else {}))
    print(json.dumps(row), flush=True)
    return row


def run(action, times, gap=150):
    return lambda: probe("run", action, times, gap)


def sweep(points, gap=0.008):
    def go():
        for x, y in points:
            xdo("mousemove", x, y)
            time.sleep(gap)
    return go


def main():
    print("load", Path("/proc/loadavg").read_text().strip(), flush=True)
    for _ in range(TABS - 2):
        k("launch", "--type=tab", "--keep-focus", "--cwd", ROOT, "sleep", "9999")
    time.sleep(3)
    w, h = map(int, os.environ.get("KMX_SIZE", "1240x800").split("x"))
    print("private MB", round(private(), 1), flush=True)
    measure("tab", N, run("tab", N))
    measure("focus", N, run("focus", N))
    measure("split", N, run("split", N, 300))
    measure("toggle", N, run("toggle", N, 200))
    measure("redraw", N, run("redraw", N))
    measure("bar-sweep", 100, sweep([(100, 60 + 4 * i) for i in range(100)]))
    measure("header-sweep", 100, sweep([(w - 600 + 5 * i, 20) for i in range(100)]))
    measure("pane-sweep", 100, sweep([(w - 600 + 5 * i, 300) for i in range(100)]))

    def resize():
        for i in range(10):
            xdo("windowsize", WIN, w - 40 * ((i + 1) % 2), h)
            time.sleep(0.5)
    measure("resize", 10, resize)

    def titles(words):
        def go():
            Path(ROOT, "titles.done").unlink(missing_ok=True)
            pane = k("launch", "--type=tab", "--keep-focus", "--cwd", ROOT, "python3", "-c",
                     "import sys,time\nfor i in range(50):\n sys.stdout.write('\\033]2;' + (%s) + '\\007'); sys.stdout.flush(); time.sleep(.1)\nopen(%r, 'w').close()\ntime.sleep(99)"
                     % (words, str(Path(ROOT, "titles.done"))))
            wait(lambda: Path(ROOT, "titles.done").exists(), "50 titles")
            k("close-window", "--match", f"id:{pane}")
        return go
    measure("titles-spinner", 50, titles("'⠋⠙⠹⠸⠼⠴⠦⠧'[i%8] + ' Build the docs'"))
    measure("titles-new", 50, titles("'Building file %d' % i"))

    def run_steps(script, *, wait_final=""):
        agent = Path(ROOT, "steps.sh")
        Path(ROOT, "steps.done").unlink(missing_ok=True)
        agent.write_text(script)
        pane = k("launch", "--type=tab", "--keep-focus", "--cwd", ROOT, "bash", "-c", f"exec -a claude bash {agent}")
        seen, scan = set(), next(Path(ROOT, "world/state").glob("scan-*.json"))

        def done():                     # what the scanner read on the way: no pictures mean nothing if it never saw the agent
            entry = json.loads(scan.read_text()).get(str(pane)) or {}
            if entry.get("state") == "working" and entry.get("activity"):
                seen.add(entry["activity"])
            return Path(ROOT, "steps.done").exists()
        wait(done, "steps of an agent")
        final = ""
        if wait_final:
            end = time.monotonic() + 3.5
            while time.monotonic() < end:
                shown = json.loads(probe("shown"))
                if wait_final in shown:
                    final = wait_final
                    break
                time.sleep(0.1)
            if not final:
                shown = json.loads(probe("shown"))
                final = shown[-1] if shown else ""
        k("close-window", "--match", f"id:{pane}")
        return {"read": len(seen), **({"final": final} if wait_final else {})}

    step_script = "for i in $(seq 20); do printf '\\033[2J\\033[H* Reading part %s of the tree... (12s \u00b7 esc to interrupt)\\n' $i; sleep .5; done\n: > steps.done\nsleep 99\n"
    clock_script = "for i in $(seq 12); do printf '\\033[2J\\033[H* Checking build... (%ss \u00b7 %s%% \u00b7 %s/12 \u00b7 esc to interrupt)\\n' $i $((i*8)) $i; sleep .4; done\n: > steps.done\nsleep 99\n"

    def steps():                        # view WITH steps: full sidebar shows the agent's second line, capped at 1 picture / 2 s
        if os.environ.get("SMOKE_COST_CONTROL") == "unthrottled":
            probe("unthrottle")
        return run_steps(step_script, wait_final="Reading part 20 of the tree...")
    measure("steps", 20, steps)

    def steps_clock():                  # same words with changing clock/counter/percentage draw nothing extra
        return run_steps(clock_script)
    measure("steps-clock", 12, steps_clock)

    if not ONLY or "steps-rail" in ONLY:
        if os.environ.get("SMOKE_COST_CONTROL") != "rail":
            probe("toggle")
            time.sleep(0.6)
        try:
            measure("steps-rail", 20, lambda: run_steps(step_script))
        finally:
            if os.environ.get("SMOKE_COST_CONTROL") != "rail":
                probe("toggle")
                time.sleep(0.6)
    if os.environ.get("COST_IDLE"):
        xdo("mousemove", w - 300, 400)
        time.sleep(3)
        before = threads()
        measure("idle", 1, lambda: time.sleep(int(os.environ["COST_IDLE"])), 0)
        print("threads (wakeups, ms)", {k: (a - before.get(k, (0, 0))[0], round(b - before.get(k, (0, 0))[1]))
                                        for k, (a, b) in threads().items()}, flush=True)
    if os.environ.get("COST_REPEAT"):
        for action in os.environ.get("COST_LEAK", "toggle tab focus").split():
            probe("run", action, 2, 50)
            time.sleep(1)
            before, t0 = private(), time.monotonic()
            probe("run", action, int(os.environ["COST_REPEAT"]), 30)
            while json.loads(probe("read"))["left"]:
                time.sleep(0.5)
            time.sleep(1)
            print(action, "private MB", round(before, 1), "->", round(private(), 1), "in", round(time.monotonic() - t0), "s", flush=True)
    log = Path(ROOT, "world/state/tab_bar-error.log")
    assert not log.exists() or not log.stat().st_size, log.read_text()[-3000:]


main()
