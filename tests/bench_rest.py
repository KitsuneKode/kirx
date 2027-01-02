"""One lane, one comparison at a time. See docs/agents/verify.md."""
import ctypes
import json
import os
import shutil
import signal
import subprocess as sp
import sys
import tempfile
import time
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
PROBE = ROOT / "tests/probe_rest.py"


def others():
    counts = {}
    own = os.getenv("KITTY_LISTEN_ON", "").removeprefix("unix:")       # the kitty this runs in, wherever its socket is
    socks = {Path(own)} if own.startswith("/") else set()
    for folder in (Path("/tmp"), Path(os.getenv("XDG_RUNTIME_DIR", "/nonexistent"))):
        socks.update(folder.glob("mykitty-*"))
    for sock in socks:
        if sock.is_socket() and sock.stat().st_uid == os.getuid():
            result = sp.run(["kitty", "@", "--to", f"unix:{sock}", "ls"], capture_output=True, timeout=5)
            if result.returncode == 0:
                counts[sock] = sum(len(t["windows"]) for o in json.loads(result.stdout) for t in o["tabs"])
    return counts


def until(fn, seconds=8):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        if value := fn():
            return value
        time.sleep(.03)
    raise RuntimeError(f"Timed out at {fn}")


def tree_memory(pid, proc=Path("/proc")):
    """KiB for a private kitty and all descendants, including its pane shells on both sides.

    Children are per thread. A new session (the card helper) stays a child.
    Each arm has its own runtime directory, so helpers cannot cross arms.
    """
    pending, seen = [pid], set()
    private = pss = 0
    while pending:
        child = pending.pop()
        if child in seen:
            continue
        seen.add(child)
        root = proc / str(child)
        try:
            lines = (root / "smaps_rollup").read_text().splitlines()
        except (FileNotFoundError, ProcessLookupError):
            if child == pid:
                raise
            continue                              # exited or already a zombie
        stats = {s.split(":")[0]: int(s.split()[1]) for s in lines[1:]}
        private += stats["Private_Dirty"] + stats["Swap"]
        pss += stats["Pss"] + stats["SwapPss"]
        for path in root.glob("task/*/children"):
            try:
                pending.extend(map(int, path.read_text().split()))
            except (FileNotFoundError, ProcessLookupError):
                pass                              # the thread ended
    return private, pss


class Arm:
    def __init__(self, name, tree, root, tabs, mode, procs):
        self.name, self.tree = name, tree
        if not name.isidentifier():
            raise ValueError("Use a short name for each arm")
        self.dir = d = root / name
        for path in ("home", "cfg", "run", "state", "cache", "data/fonts"):
            (d / path).mkdir(mode=0o700, parents=True)
        with (d / "display").open("wb") as f:
            procs.append(sp.Popen(["bash", "-c", 'exec 3>&1 >/dev/null; exec bash "$0" -noreset -screen 0 1920x1200x24',
                                   ROOT / "tests/xvfb.sh"], stdout=f))
        num = until(lambda: (d / "display").read_text().strip())
        assert int(num) >= 1000
        e = dict(PATH=os.environ["PATH"], HOME=str(d / "home"), DISPLAY=":" + num, SHELL="/bin/sh",
                 TMPDIR=tempfile.gettempdir(), LANG="C.UTF-8", XDG_RUNTIME_DIR=str(d / "run"),
                 XDG_DATA_HOME=str(d / "data"), KITTY_CONFIG_DIRECTORY=str(d / "cfg"),
                 KITTY_CACHE_DIRECTORY=str(d / "cache"), KITTYMUX_STATE=str(d / "state"),
                 KITTYMUX_SOCKET_DIRS=str(d / "run"), KITTYMUX_NOTIFY="0", KITTYMUX_BELL="0",
                 KITTYMUX_LEGACY_SOCKET_DIR=str(d / "run"), KITTYMUX_CHANGES="0",
                 KITTYMUX_REX="0", KITTYMUX_REX_ENDPOINT=f"unix://{d}/run/no-rex", REX_AUTOSTART="0",
                 KITTYMUX_PAINTER=os.getenv("KITTYMUX_PAINTER", ""), __GLX_VENDOR_LIBRARY_NAME="mesa", LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS="2")
        self.env = e.copy()
        sp.run(["xprop", "-root", "-f", "RESOURCE_MANAGER", "8s", "-set", "RESOURCE_MANAGER", "Xft.dpi:\t128"], env=e, check=True)
        if lib := os.getenv("KMX_VGL"):
            del e["LIBGL_ALWAYS_SOFTWARE"]
            e.update(LD_LIBRARY_PATH=lib, LD_PRELOAD="libdlfaker.so:libvglfaker.so", VGL_DISPLAY="egl", VGL_LOGO="0",
                     __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/50_mesa.json")
        conf = f"""confirm_os_window_close 0
allow_remote_control socket-only
listen_on unix:{d}/run/mykitty
cursor_blink_interval 0
remember_window_size no
initial_window_width 1920
initial_window_height 1200
scrollback_lines 60000
font_size 10.5
window_padding_width 8
env LD_PRELOAD
"""
        if mode == "battery":
            conf += "repaint_delay 16\ninput_delay 5\nsync_to_monitor yes\ncursor_trail 0\n"
        if tree:
            shutil.copy(tree / "assets/kittymux-icons.ttf", d / "data/fonts")
            for f in (tree / "python").glob("*.py"):
                (d / "cfg" / f.name).symlink_to(f)
            conf += f"""include {tree}/kittymux.conf
watcher {tree}/python/pane-state.py
tab_bar_edge left
tab_bar_min_tabs 1
window_title_bar_min_windows 1
geninclude {tree}/python/kittymux_layout.py
"""
            (d / "state/cards-on").touch()
        (d / "cfg/kitty.conf").write_text(conf)
        launch = "launch sh\n"
        if mode in ("agent", "latency", "titles"):
            os.mkfifo(d / "feed")
            (d / "agent").write_text('printf "✻ Cogitating… (12s · esc to interrupt)\\n"\nwhile IFS= read -r msg; do printf "%b" "$msg"; done <> ../feed\n')
            launch = f"launch bash -c 'exec -a claude bash {d}/agent'\n"
        session = "new_tab\n" + launch + ("launch --location=vsplit sh\nfocus\n" if mode == "titles" else "")
        session += "new_tab\nlaunch sh\n" * (tabs - 1)
        if mode == "latency":
            assert tabs > 1
            session += "focus_tab 1\n"
        (d / "session").write_text(session)
        with (d / "log").open("wb") as log:
            self.proc = sp.Popen(["kitty", "-o", "linux_display_server=x11", "--session", d / "session"],
                                 env=e, cwd=d / "home", stdout=log, stderr=sp.STDOUT)
        procs.append(self.proc)
        self.pid = self.proc.pid
        self.socket = d / f"run/mykitty-{self.pid}"
        until(self.socket.exists, 20)
        self.win = until(lambda: self.x("search", "--pid", self.pid).strip().splitlines())[0]
        self.x("windowfocus", self.win)
        if tree:
            until(lambda: self.at("kitten", ROOT / "tests/settled.py") == "yes", 25)
        if mode == "unfocused":
            lib = ctypes.CDLL("libX11.so.6")
            lib.XOpenDisplay.restype = ctypes.c_void_p
            display = ctypes.c_void_p(lib.XOpenDisplay(e["DISPLAY"].encode()))
            assert display.value
            self.x("windowfocus", lib.XDefaultRootWindow(display))
            lib.XCloseDisplay(display)
        until(lambda: json.loads(self.at("ls"))[0]["is_focused"] == (mode != "unfocused"))
        current = json.loads(self.at("ls"))[0]["tabs"]
        assert len(current) == tabs
        # Kitty 0.51.1 marks the active pane of *every* tab in the focused OS
        # window as focused in ls. Check its tab first for the hidden-tab case.
        if mode == "latency":
            assert current[1]["is_active"] and not current[0]["is_active"]
        elif mode == "titles":
            assert not current[0]["windows"][0]["is_focused"], "the agent must be in the background"

    def x(self, *args):
        return sp.run(["xdotool", *map(str, args)], env=self.env, capture_output=True, text=True).stdout

    def at(self, *args):
        return sp.run(["kitty", "@", "--to", "unix:" + str(self.socket), *args], capture_output=True,
                      check=True, timeout=6, text=True).stdout.strip()

    def probe(self, action):
        return self.at("kitten", PROBE, action)

    def memory(self):
        return [round(kib / 1024, 2) for kib in tree_memory(self.pid)]

    def cpu(self):
        root = Path(f"/proc/{self.pid}")
        switches = int((root / "status").read_text().split("voluntary_ctxt_switches:")[1].split()[0])
        ns = sum(int(f.read_text().split()[0]) for f in root.glob("task/*/schedstat"))
        return switches, ns

    def cards(self, total):
        for _ in range(total):
            if self.tree:
                kit = self.tree / "python/modal-kit.py"
                self.at("kitten", kit, "palette")
                until(lambda: self.probe("card") == "shown")
                self.at("kitten", kit, "palette")
                until(lambda: "kittymux_modal" not in self.at("ls"))
            else:
                self.at("launch", "--type=overlay", "sleep", ".4")
                time.sleep(.48)
        return total

    def send(self, message):
        start = time.monotonic_ns()
        with os.fdopen(os.open(self.dir / "feed", os.O_WRONLY | os.O_NONBLOCK), "wb", buffering=0) as fifo:
            fifo.write((message + "\n").encode())
        return start

    def wait_for(self, start, match):
        def image():
            log = self.dir / "state/images"
            if log.exists():
                for row in log.read_text().splitlines():
                    try:
                        when, states, titles = json.loads(row)
                    except ValueError:
                        continue
                    if when > start and match(states, titles):
                        return (when - start) / 1e6
            return None
        return until(image, 5)

    def titles(self):
        self.probe("watch")
        first = self.send(r"\033]2;⠋ Repair build\007")
        self.wait_for(first, lambda s, t: "Repair build" in t)
        time.sleep(.5)
        path = self.dir / "state/images"
        before = path.read_text()
        for frame in "⠙⠹⠸⠼⠴⠦":
            self.send(r"\033]2;" + frame + r" Repair build\007")
            time.sleep(.07)
        time.sleep(.35)
        assert path.read_text() == before, "A spinner repainted the pane header"
        start = self.send(r"\033]2;Review changes\007")
        delay = self.wait_for(start, lambda s, t: "Review changes" in t)
        print(self.name, "spinner repaints 0, title ms", round(delay, 1))
        assert delay < 250

    def latency(self, n):
        self.probe("watch")
        samples = {}
        for i in range(n):
            for state, message in (("waiting", r"Do you want to proceed?\n ❯ 1. Yes\n   2. No\n"),
                                   ("working", "✻ Cogitating… (12s · esc to interrupt)"),
                                   ("done", "Ready"),
                                   ("error", r"\033]7501;state=error:app=claude\007"),
                                   ("resume", r"✻ Cogitating… (12s · esc to interrupt)\033]7501;state=idle:app=claude\007")):
                time.sleep(.07 + (i * .113) % .38)
                start = self.send(r"\033[2J\033[H" + message)
                wanted = "working" if state == "resume" else state
                try:
                    delay = self.wait_for(start, lambda s, t: wanted in s)
                except RuntimeError as exc:
                    raise RuntimeError(f"{self.name} never showed {state} in round {i}") from exc
                samples.setdefault(state, []).append(round(delay, 2))
        print(self.name, "latency", json.dumps(samples), flush=True)


WAKE_BUDGET = 6            # 3.4 to 4.4 at rest on five machines, 80 in the control
MEMORY_BUDGET = 64         # whole tree at rest (with probe kitten + 5-min Rust helper). Lower with every saving, never raise
AFTER_MEMORY_BUDGET = 58   # whole tree after card openings + 30 s idle trim (5-min Rust helper still waiting)
AFTER_TRIM_WAIT = 33       # IDLE_TRIM_S (30 s) + margin for the one-shot post-card trim
AFTER_SAMPLE_S = 6


def budget(arms, rates, label="rest", limit=MEMORY_BUDGET):
    plain, lean = arms
    wake = rates[lean] - rates[plain]
    delta = lean.memory()[0] - plain.memory()[0]
    print(f"{label} extra voluntary switches/s, private MiB", round(wake, 2), round(delta, 2), flush=True)
    failures = []
    if wake > WAKE_BUDGET:
        failures.append("wake-ups")
    if delta > limit:
        failures.append("memory")
    return failures


def sample_rates(arms, seconds):
    start = {a: a.cpu() for a in arms}
    t = time.monotonic()
    time.sleep(seconds)
    end = {a: a.cpu() for a in arms}
    elapsed = time.monotonic() - t
    rates, cpu_ms = {}, {}
    for a in arms:
        w, ns = (b - c for b, c in zip(end[a], start[a]))
        rates[a] = w / elapsed
        cpu_ms[a] = ns / elapsed / 1e6
    return rates, cpu_ms


def run(root, procs):
    mode, tabs, duration, opens = sys.argv[1], *map(int, sys.argv[2:5])
    arms = [Arm(name, Path(path).resolve() if path else None, root, tabs, mode, procs)
            for name, path in (arg.split("=", 1) for arg in sys.argv[5:])]
    time.sleep(5)
    for a in arms:
        if mode == "control" and a.tree:
            a.probe("control")
        if a.tree:
            info = json.loads(a.probe("read"))
            print(a.name, info, flush=True)
            assert info["cards"], "Missing the pane atlas"
            if mode in ("agent", "latency", "titles"):
                assert info["interval"] == .5, "The fake agent is not working"
    if mode == "typing":
        for a in arms:
            assert a.probe("typing") == "ok"
        time.sleep(5)
        for a in arms:
            a.x("type", "--delay", "10", "a" * duration)
            delays = json.loads(a.probe("delays"))
            assert len(delays) >= duration
            print(a.name, "keyboard allocations", len(delays), "max ms", max(delays), flush=True)
            assert max(delays) <= 2
        return
    if mode == "titles":
        return arms[0].titles()
    if mode == "latency":
        with ThreadPoolExecutor(len(arms)) as pool:
            list(pool.map(lambda a: a.latency(duration), arms))
        return
    time.sleep(1)
    rates, cpu_ms = sample_rates(arms, duration)
    for a in arms:
        print(a.name, mode, tabs, "idle tree MiB [private+swap, PSS+swap PSS]", a.memory(), "wake/s", round(rates[a], 3),
              "ms/s", round(cpu_ms[a], 3), flush=True)
    if mode in ("control", "budget"):
        violations = budget(arms, rates)
        if mode == "control":
            assert violations == ["wake-ups", "memory"], violations
            print("Control failed both budgets as expected")
        else:
            assert not violations, violations
    if opens:
        with ThreadPoolExecutor(len(arms)) as pool:
            list(pool.map(lambda a: a.cards(opens), arms))
        if mode == "budget":
            time.sleep(AFTER_TRIM_WAIT)
            after_rates, after_ms = sample_rates(arms, AFTER_SAMPLE_S)
            for a in arms:
                info = json.loads(a.probe("read")) if a.tree else ""
                print(a.name, "after-use", opens, a.memory(), "wake/s", round(after_rates[a], 3),
                      "ms/s", round(after_ms[a], 3), info, flush=True)
                if a.tree:
                    assert info.get("trim_count", 0) >= 1, f"idle trim did not run: {info}"
            after_violations = budget(arms, after_rates, label="after-use", limit=AFTER_MEMORY_BUDGET)
            assert not after_violations, after_violations
        else:
            time.sleep(10)
            for a in arms:
                print(a.name, "cards", opens, a.memory(), a.probe("read") if a.tree else "", flush=True)
    for a in arms:
        if a.tree:
            print(a.name, a.probe("read"), flush=True)
            assert not (a.dir / "state/tab_bar-error.log").exists()


if __name__ == "__main__":
    signal.signal(signal.SIGTERM, lambda *_: sys.exit(143))
    before = others()
    with tempfile.TemporaryDirectory(prefix="rest.") as folder:
        processes = []
        try:
            run(Path(folder), processes)
        except BaseException:
            for log in Path(folder).glob("*/log"):
                print(log.parent.name, log.read_text(errors="replace")[-900:])
            raise
        finally:
            for p in reversed(processes):
                if p.poll() is None:
                    p.terminate()
                    try:
                        p.wait(3)
                    except sp.TimeoutExpired:
                        p.kill()
                        p.wait()
            assert others() == before, "Another kitty's window count changed"
