#!/usr/bin/env python3
"""One memory cell: ARM TABS INSTANCES OUT. Private kitties under tests/xvfb.sh, drawn by the real GPU through VirtualGL's EGL back end.
Phase 1: start, settle, 60 s idle, measure. Phase 2: 50 card openings in the first kitty, measure. Lane 1 is held per phase only.
ARM = plain | TREE[:FLAG=VALUE...]; TREE is a directory under .worktrees. env MEM_GL=hw|sw, MEM_OPENS, MEM_IDLE, MEM_CARDS=0|1, MEM_LANE."""
import fcntl, json, os, re, shutil, signal, subprocess as sp, sys, time
from pathlib import Path
HERE = Path(__file__).resolve().parent; REPO = HERE.parents[1]
arm, tabs, inst, out = sys.argv[1], int(sys.argv[2]), int(sys.argv[3]), Path(sys.argv[4])
name, *flags = arm.split(":"); flags = dict(f.split("=", 1) for f in flags)
TREE = REPO if name in ("rust", "tree") else REPO / ".worktrees" / name if name != "plain" else REPO / ".worktrees/main"
GL, OPENS, IDLE = os.environ.get("MEM_GL", "hw"), int(os.environ.get("MEM_OPENS", 50)), float(os.environ.get("MEM_IDLE", 60))
CARDS, LANE = os.environ.get("MEM_CARDS", "1") == "1", os.environ.get("MEM_LANE", "/tmp/kirx-rigs.lock")
SIZE, DPI = os.environ.get("MEM_SIZE", "1920x1200"), os.environ.get("MEM_DPI", "128")
VGL = Path("/var/tmp/kirx-t/vgl/x/root/usr/lib")
out.parent.mkdir(parents=True, exist_ok=True)
T = Path(sp.check_output(["mktemp", "-d", "/var/tmp/kirx-t/mc.XXXXXX"], text=True).strip())
signal.signal(signal.SIGTERM, lambda *a: sys.exit(143))      # so that a time limit still stops what this started
procs = []

GATE, ME = os.environ.get("MEM_GATE"), os.environ.get("MEM_ID", "0")
class Lane:                       # round.py holds the lane and opens the gate; alone, this takes the lane itself (as flock -o: not inherited)
    n = 0
    def __enter__(self):
        t = time.time(); self.i = Lane.n; Lane.n += 1; self.f = None
        if GATE:
            while not Path(GATE, f"go{self.i}").exists(): time.sleep(.1)
        else: self.f = open(LANE, "a"); fcntl.flock(self.f, fcntl.LOCK_EX)
        signal.alarm(118); self.t = time.time(); print(f"  lane after {self.t - t:.0f} s", flush=True)
    def __exit__(self, *a):
        signal.alarm(0); self.f.close() if self.f else Path(GATE, f"done{self.i}-{ME}").touch()
        print(f"  held {time.time() - self.t:.0f} s", flush=True)

def others():
    rt, n = os.environ.get("XDG_RUNTIME_DIR", "/nonexistent"), []
    for s in sorted([*Path("/tmp").glob("mykitty-*"), *Path(rt).glob("mykitty-*")]):
        if s.is_socket():
            r = sp.run(["kitty", "@", "--to", f"unix:{s}", "ls"], capture_output=True, timeout=10)
            try: n.append((s.name, sum(len(t["windows"]) for o in json.loads(r.stdout) for t in o["tabs"])))   # counts only
            except ValueError: pass
    return n

def smaps(pid):
    rows, cur = {}, None
    try: text = Path(f"/proc/{pid}/smaps").read_text()
    except OSError: return {}
    for line in text.splitlines():
        m = re.match(r"^[0-9a-f]+-[0-9a-f]+ (\S+) \S+ \S+ \d+\s*(.*)$", line)
        if m: cur = rows.setdefault(m[2] or "[anon]", {}); continue
        k, _, v = line.partition(":")
        if v.endswith("kB"): cur[k] = cur.get(k, 0) + int(v.split()[0])
    return rows

def gpu(pid):
    """kB the kernel says this process holds in GPU buffers (fdinfo; an integrated GPU takes them from ordinary memory, and smaps does not show them)."""
    seen = {}
    for f in Path(f"/proc/{pid}/fdinfo").glob("*"):
        try: t = dict(l.split(":", 1) for l in f.read_text().splitlines() if ":" in l)
        except (OSError, ValueError): continue
        if "drm-client-id" in t: seen[t.get("drm-pdev", "") + t["drm-client-id"]] = {k: int(v.split()[0]) * 1024 if "MiB" in v else int(v.split()[0]) if "KiB" in v else int(v.split()[0]) // 1024 for k, v in t.items() if k.startswith(("drm-total-", "drm-resident-")) and v.split()}
    return {k: sum(c.get(k, 0) for c in seen.values()) for k in {k for c in seen.values() for k in c}}

def tree(pid):
    kids, todo = [], [pid]
    while todo:
        p = todo.pop(); kids.append(p)
        for t in Path(f"/proc/{p}/task").glob("*/children"):
            try: todo += map(int, t.read_text().split())
            except OSError: pass
    return kids

def measure(kitties, label):
    got = []
    for k in kitties:
        for p in tree(k):
            try: cmd = Path(f"/proc/{p}/cmdline").read_bytes().replace(b"\0", b" ").decode("utf8", "replace").strip().replace(str(T), "$T")[:160]
            except OSError: continue
            maps = smaps(p)
            if not maps: continue
            tot = {f: sum(r.get(f, 0) for r in maps.values()) for f in ("Rss", "Pss", "Private_Dirty", "Private_Clean", "Swap", "SwapPss", "Pss_Anon", "Pss_File", "Pss_Shmem")}
            st = Path(f"/proc/{p}/stat").read_text().rsplit(")", 1)[1].split()
            sw = [int(x) for x in re.findall(r"ctxt_switches:\s*(\d+)", Path(f"/proc/{p}/status").read_text())]
            got.append({"kitty": k, "pid": p, "root": p == k, "cmd": cmd, "total": tot, "maps": maps, "gpu": gpu(p), "ticks": int(st[11]) + int(st[12]), "switches": sw})
    return {"label": label, "t": time.time(), "procs": got}

def env(run):
    e = dict(PATH=os.environ["PATH"], HOME=f"{T}/home", USER="me", SHELL="/bin/sh", LANG="C.UTF-8", TERM="xterm-256color", DISPLAY=DISP,
             XDG_RUNTIME_DIR=f"{T}/run", XDG_DATA_HOME=f"{T}/data", XDG_CACHE_HOME=f"{T}/cache", XDG_STATE_HOME=f"{T}/xstate", XDG_CONFIG_HOME=f"{T}/xcfg",
             KITTY_CACHE_DIRECTORY=f"{T}/cache", KITTY_CONFIG_DIRECTORY=str(CFG), KITTYMUX_STATE=str(STATE), KITTYMUX_USAGE_HOME=f"{T}/world/home",
             KITTYMUX_SOCKET_DIRS=f"{T}/run", KITTYMUX_NOTIFY="0", KITTYMUX_REX_ENDPOINT=f"unix://{T}/no-rex.sock", REX_AUTOSTART="0", PYTHONPYCACHEPREFIX=f"{T}/pyc")
    if GL == "hw":
        e |= dict(LD_LIBRARY_PATH=str(VGL), LD_PRELOAD="libdlfaker.so:libvglfaker.so", VGL_DISPLAY="egl", VGL_LOGO="0",
                  __EGL_VENDOR_LIBRARY_FILENAMES="/usr/share/glvnd/egl_vendor.d/50_mesa.json", __GLX_VENDOR_LIBRARY_NAME="mesa")
    else: e |= dict(__GLX_VENDOR_LIBRARY_NAME="mesa", LIBGL_ALWAYS_SOFTWARE="1", LP_NUM_THREADS="2")
    if name == "rust": e |= dict(KIRX_PAINT="rust", KIRX_PAINT_LIB="/var/tmp/kirx-t/paint-target/release/libkirx_paint.so")
    return e | {k: v for k, v in flags.items() if k.isupper()}

def at(k, *a, **kw): return sp.run(["kitty", "@", "--to", f"unix:{T}/run/mykitty-{k}", *a], capture_output=True, text=True, timeout=20, **kw)
def X(*a): return sp.run(["xdotool", *map(str, a)], env={"DISPLAY": DISP, "PATH": os.environ["PATH"]}, capture_output=True, text=True).stdout.split()
def modal(k): return "kittymux_modal" in at(k, "ls").stdout

before = others(); result = {"arm": arm, "tabs": tabs, "instances": inst, "gl": GL, "cards": CARDS, "size": SIZE, "dpi": DPI, "opens": OPENS}
try:
    CFG, STATE = T / "cfg", T / "world/state"
    for d in ("cfg", "home/code", "data/fonts", "run"): (T / d).mkdir(parents=True)
    os.chmod(T / "run", 0o700)
    sp.run([sys.executable, REPO / "tools/demo_world.py", T / "world"], check=True, stdout=sp.DEVNULL)
    shutil.copy(TREE / "assets/kittymux-icons.ttf", T / "data/fonts"); os.symlink(Path.home() / ".local/share/fonts/Inter", T / "data/fonts/Inter")
    look = (REPO / "tests/look.sh").read_text()
    (CFG / "theme.conf").write_text(look.split("else cat > \"$CFG/theme.conf\" <<'C'\n")[1].split("\nC\n")[0] + "\n")
    agent = look.split("""cat > "$T/agent" <<'A'\n""")[1].split("\nA\n")[0]; (T / "agent").write_text(agent + "\n"); (T / "agent").chmod(0o755)
    conf = f"""font_family JetBrainsMono Nerd Font Mono
font_size 10.5
window_padding_width 8
confirm_os_window_close 0
allow_remote_control socket-only
cursor_blink_interval 0
listen_on unix:{T}/run/mykitty
remember_window_size no
initial_window_width {SIZE.split('x')[0]}
initial_window_height {SIZE.split('x')[1]}
enabled_layouts grid,stack,splits
env LD_PRELOAD
include theme.conf
"""
    if name != "plain":
        for f in [TREE / "python/tab_bar.py", TREE / "python/window_title_bar.py", *(TREE / "python").glob("kittymux_*.py")]: os.symlink(f, CFG / f.name)
        conf += f"""include {TREE}/kittymux.conf
watcher {TREE}/python/pane-state.py
tab_bar_edge left
tab_bar_min_tabs 1
window_title_bar_min_windows 1
window_title_bar_align left
geninclude {TREE}/python/kittymux_layout.py
include kittymux-keys.conf
env LD_PRELOAD
"""
        (CFG / "kittymux-keys.conf").write_text((TREE / "kittymux-keys.conf.tpl").read_text().replace("@KITTYMUX_HOME@", str(TREE)))
        sys.path.insert(0, str(TREE / "python")); import kittymux_switches as S; S.apply_preset(str(STATE), "kirx")
        if CARDS and flags.get("cards") != "0": (STATE / "cards-on").touch()
        for f in flags.get("touch", "").split(","):
            if f: (STATE / f).touch()
    conf += flags.get("conf", "").replace("~", " ").replace(";", "\n") + "\n"
    (CFG / "kitty.conf").write_text(conf)
    if flags.get("slang") == "0":      # the same commands without the shader compiler: kirX leaves its shaders off
        (T / "bin").mkdir()
        for f in Path("/usr/bin").iterdir():
            if f.name != "slangc": os.symlink(f, T / "bin" / f.name)
        flags["PATH"] = str(T / "bin")
    jobs = ["claude working 'Redesign the pricing page' 'Editing Pricing.svelte'", "codex done 'Fix the flaky sync test' 'All 214 tests pass'",
            "gemini working 'Roll out the new region' 'Applying manifests'", "opencode done 'Tidy the changelog' 'Wrote 3 entries'"]
    for r in ("web", "api", "site", "infra"): (T / "home/code" / r).mkdir()
    (T / "session").write_text("os_window_class kl-look\n" + "".join(f"new_tab\ncd {T}/home/code/{r}\nlaunch {T}/agent {j}\n" for r, j in list(zip(("web", "api", "infra", "site"), jobs))[:tabs]) + "focus_tab 0\n")
    with Lane(), open(T / "d", "wb") as d:
        procs.append(sp.Popen(["bash", "-c", 'exec 3>&1 >/dev/null; exec bash "$0" -noreset -screen 0 "$1"x24', REPO / "tests/xvfb.sh", SIZE], stdout=d, stderr=sp.DEVNULL))
        for _ in range(60):
            if (T / "d").read_text().strip(): break
            time.sleep(.1)
        DISP = ":" + (T / "d").read_text().strip(); assert DISP not in (":", ":0"), DISP
        sp.run(["xprop", "-root", "-f", "RESOURCE_MANAGER", "8s", "-set", "RESOURCE_MANAGER", f"Xft.dpi:\t{DPI}"], env={"DISPLAY": DISP, "PATH": os.environ["PATH"]}, check=True)
        kitties = []
        for i in range(inst):
            p = sp.Popen(["kitty", "-o", "linux_display_server=x11", "--session", T / "session"], env=env(T), stdout=open(T / f"k{i}.log", "wb"), stderr=sp.STDOUT, cwd=T / "home"); procs.append(p); kitties.append(p.pid)
        for k in kitties:
            for _ in range(200):
                if (T / f"run/mykitty-{k}").exists(): break
                time.sleep(.1)
        for k in kitties:
            for _ in range(150):
                if name == "plain" or at(k, "kitten", str(REPO / "tests/settled.py")).stdout.strip() == "yes": break
                time.sleep(.1)
            else: print("  NOT SETTLED", flush=True)
        ids = X("search", "--class", "kl-look"); w, h = SIZE.split("x")
        for i in ids: X("windowmove", i, 0, 0, "windowsize", i, int(w) - 10, int(h) - 10)
        time.sleep(.3)
        for i in ids: X("windowsize", i, w, h)
        X("windowfocus", ids[0]) if ids else None
        time.sleep(3); first = measure(kitties, "start"); time.sleep(IDLE - 3); result["idle"] = measure(kitties, "idle")
        result["cpu"] = [{"cmd": b["cmd"][:60], "cpu_ms_per_s": round((b["ticks"] - a["ticks"]) * 10 / (IDLE - 3), 2), "wakeups_per_s": round((b["switches"][0] - a["switches"][0]) / (IDLE - 3), 2)}
                         for b in result["idle"]["procs"] for a in first["procs"] if a["pid"] == b["pid"]]
        shot = out.with_suffix(".png"); sp.run(["import", "-window", "root", shot], env={"DISPLAY": DISP, "PATH": os.environ["PATH"]})
        result["renderer"] = at(kitties[0], "kitten", str(HERE / "glname.py")).stdout.strip()
        if not OPENS:
            result["probe"] = json.loads(at(kitties[0], "kitten", str(HERE / "probe.py"), "trim").stdout or "{}"); time.sleep(10)
            result["trimmed"] = measure(kitties, "trimmed"); print("  probe", result["probe"], flush=True)
    if OPENS:
        with Lane():
            k, missed, t0 = kitties[0], 0, time.time()
            for n in range(OPENS):
                t = time.time()
                if name == "plain":       # the control: an overlay that comes and goes, as often
                    at(k, "launch", "--type=overlay", "sh", "-c", "sleep .35")
                else:
                    at(k, "kitten", str(TREE / "python/modal-kit.py"), "palette"); time.sleep(.45)
                    if not modal(k): missed += 1
                    if n == 2: sp.run(["import", "-window", "root", out.with_name(out.stem + "-card.png")], env={"DISPLAY": DISP, "PATH": os.environ["PATH"]})
                    at(k, "kitten", str(TREE / "python/modal-kit.py"), "palette")
                time.sleep(max(0, 1.3 - (time.time() - t)))
            for _ in range(8):               # a card that opened late would count as one of kitty's children
                if name == "plain" or not modal(k): break
                at(k, "kitten", str(TREE / "python/modal-kit.py"), "palette"); time.sleep(1)
            time.sleep(4); result["opened"] = measure(kitties, "opened") | {"missed": missed, "still_open": name != "plain" and modal(k)}
    err = STATE / "tab_bar-error.log"; result["errors"] = err.read_text()[-2000:] if err.exists() else ""
    result["log"] = [(T / f"k{i}.log").read_text(errors="replace")[-1500:] for i in range(inst)]
finally:
    signal.alarm(0)
    for p in procs[1:] + procs[:1]:
        p.terminate()
        try: p.wait(8)
        except sp.TimeoutExpired: p.kill(); p.wait()
    if os.environ.get("KEEP"): print("kept", T)
    else: shutil.rmtree(T, ignore_errors=True)
after = others(); result["tripwire"] = {"before": before, "after": after, "same": before == after}
if before != after: print("  TRIPWIRE: another kitty's pane count changed while this ran")
out.parent.mkdir(parents=True, exist_ok=True); out.write_text(json.dumps(result))
def line(m):
    roots = [p for p in m["procs"] if p["root"]]; kids = [p for p in m["procs"] if not p["root"]]
    f = lambda ps, k: sum(p["total"][k] for p in ps) / 1024
    return " | ".join(f"{n}: PSS {f(ps,'Pss') + f(ps,'SwapPss'):.1f} PD {f(ps,'Private_Dirty') + f(ps,'Swap'):.1f} RSS {f(ps,'Rss'):.1f} of that swapped {f(ps,'SwapPss'):.1f}" for n, ps in (("kitty", roots), (f"children({len(kids)})", kids)))
print(arm, tabs, inst, "idle  ", line(result["idle"]))
if "trimmed" in result: print(arm, tabs, inst, "trimmed", line(result["trimmed"]))
if "opened" in result: print(arm, tabs, inst, "opened", line(result["opened"]), "missed", result["opened"]["missed"])
