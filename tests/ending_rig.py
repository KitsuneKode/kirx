"""The checks of tests/smoke_ending.sh: one private kitty with kirX, and one without it beside it. `tree` or `scope`: how a pane's processes are found."""
import json
import os
from pathlib import Path
import signal
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_procs as P  # noqa: E402

mode, home = sys.argv[1], Path(sys.argv[2])
mine: dict[int, int] = {}                     # pid -> start: everything this rig started, and the only things it ends
kitties = []
STUBBORN = """python3 -c 'import signal,time
for s in (signal.SIGHUP, signal.SIGTERM, signal.SIGINT): signal.signal(s, signal.SIG_IGN)
while True: time.sleep(1)'"""


def note(pid):
    p = P.read(pid)
    if p is not None:
        mine[pid] = p.start
    return pid


def runs(pid):
    return P.alive(pid, mine.get(pid, -1))


def start(name, kirx, conf_more="", env_more=()):
    cfg, state, run = (home / name / d for d in ("cfg", "state", "run"))
    for d in (cfg, state, run):
        d.mkdir(parents=True, mode=0o700)
    conf = "allow_remote_control socket-only\nconfirm_os_window_close 0\ncursor_blink_interval 0\nupdate_check_interval 0\nenable_audio_bell no\n"
    if kirx:
        for f in [*(ROOT / "python").glob("kittymux_*.py"), ROOT / "python/tab_bar.py", ROOT / "python/window_title_bar.py"]:
            (cfg / f.name).symlink_to(f)
        conf += f"include {ROOT}/kittymux.conf\nwatcher {ROOT}/python/pane-state.py\ngeninclude {ROOT}/python/kittymux_layout.py\n{conf_more}"
    (cfg / "kitty.conf").write_text(conf)
    env = {**os.environ, "HOME": str(home / name), "KITTY_CACHE_DIRECTORY": str(home / name / "cache"), "XDG_RUNTIME_DIR": str(run), "KITTY_CONFIG_DIRECTORY": str(cfg), "KITTYMUX_STATE": str(state), "KITTYMUX_NOTIFY": "0",
           "KITTYMUX_SOCKET_DIRS": str(run), **dict(env_more)}
    sock = f"unix:{run}/mykitty"
    p = subprocess.Popen(["kitty", "-o", "linux_display_server=x11", "--listen-on", sock, "sh"], env=env, stderr=open(home / name / "log", "w"))
    kitties.append(p)
    me = {"proc": p, "sock": sock, "state": state, "env": env}
    until(f"{name} never opened its socket", lambda: (run / "mykitty").exists() and rc(me, "ls", ok=False), 40)
    return me


def rc(k, *args, ok=True):
    got = subprocess.run(["kitty", "@", "--to", k["sock"], *args], capture_output=True, text=True, env=k["env"])
    assert not ok or got.returncode == 0, got.stderr
    return got.stdout.strip()


def until(label, good, wait=8.0):
    end = time.monotonic() + wait
    while not (got := good()):
        assert time.monotonic() < end, label
        time.sleep(.01)
    return got


count = 0


def tab(k, script, shell="bash --norc -c"):
    """A tab running `script`, which says `say NAME PID`. (window id, {name: pid})"""
    global count
    count += 1
    out = home / f"pids{count}"
    text = f'say() {{ echo "$1 $2" >> {out}; }}\n{script}\nsay ready 0\nwait; sleep 600'
    wid = rc(k, "launch", "--type=tab", *shell.split(), text)
    until("a pane never started", lambda: out.exists() and "ready 0" in out.read_text())
    time.sleep(.25)                                  # kitty has moved it to its scope by now
    names = {n: int(pid) for n, pid in (line.split() for line in out.read_text().splitlines()) if n != "ready"}
    for w in (w for o in json.loads(rc(k, "ls")) for t in o["tabs"] for w in t["windows"]):
        if str(w["id"]) == wid:
            names["root"] = w["pid"]
    for pid in names.values():
        for p in P.family([pid]).values():
            note(p.pid)
    return wid, names


def close(k, *wids):
    at = time.monotonic()
    rc(k, "close-window", "--match", " or ".join(f"id:{w}" for w in wids))
    return at


def gone(at, pids, label, limit):
    try:
        until(label, lambda: not any(runs(p) for p in pids), limit)
    except AssertionError:
        raise AssertionError(f"{label}: still there {[P.command(p) or p for p in pids if runs(p)]}") from None
    return time.monotonic() - at


def clean_exit(proc):
    status = proc.wait(10)
    assert status == 0, f"kitty died by {signal.Signals(-status).name}" if status < 0 else f"kitty exited {status}"


def main():
    k, stock = start("kirx", True), start("stock", False)
    time.sleep(1)
    _wid, other = tab(stock, f"{STUBBORN} & say a $!")                       # never closed: another kitty's program
    wid, left = tab(stock, f"{STUBBORN} & say a $!")
    close(stock, wid)

    wid, names = tab(k, "sleep 600 & say a $!")
    if mode == "scope":
        assert P.scope_of(names["root"], k["proc"].pid), "no scope: this run would prove nothing about it"
    took = gone(close(k, wid), names.values(), "a polite program", 3)
    print(f"ok  {mode}: a polite program and its child: gone after {took * 1000:.0f} ms", flush=True)

    wid, names = tab(k, f"""(trap '' HUP; exec sleep 600) & say hup $!
        {STUBBORN} & say everything $!
        bash -c "trap '' HUP TERM; sleep 600 & wait; sleep 600" & say parent $!""")
    took = gone(close(k, wid), names.values(), "stubborn programs", 4)
    assert took < 2.2, f"{took:.2f} s for one grace second"
    print(f"ok  {mode}: ignores the hangup, ignores everything, children: gone after {took:.2f} s", flush=True)

    one, a = tab(k, f"{STUBBORN} & say a $!")
    two, b = tab(k, f"{STUBBORN} & say a $!")
    took = gone(close(k, one, two), [*a.values(), *b.values()], "two tabs", 4)
    assert took < 2.2, f"two tabs took {took:.2f} s: they did not share the second"
    print(f"ok  {mode}: two tabs closed together: gone after {took:.2f} s", flush=True)

    wid, names = tab(k, f"""setsid {STUBBORN} & say setsid $!
        nohup sleep 600 > /dev/null 2>&1 < /dev/null & say nohup $!
        set -m; {STUBBORN} & say disowned $!; disown; set +m
        {STUBBORN} & say mine $!""")
    gone(close(k, wid), [names["mine"], names["root"]], "the pane's own program", 4)
    time.sleep(.6)
    kept = {n: p for n, p in names.items() if n not in ("mine", "root")}
    assert all(runs(p) for p in kept.values()), f"ended something that was detached: {[n for n, p in kept.items() if not runs(p)]}"
    cli = [sys.executable, str(ROOT / "bin/kittymux"), "left"]
    env = {**k["env"], "KITTYMUX_STATE": str(k["state"])}
    listed = subprocess.run(cli, capture_output=True, text=True, env=env).stdout
    assert all(str(p) in listed for p in kept.values()), f"not listed: {kept} in\n{listed}"
    assert subprocess.run([*cli, "end", str(kept["setsid"])], env=env, capture_output=True).returncode == 0 and not runs(kept["setsid"])
    assert runs(kept["nohup"]) and runs(kept["disowned"]), "ended more than it was asked to"
    print(f"ok  {mode}: setsid, nohup and disown run on and are listed; `kirx left end` ends one of them", flush=True)

    wid, names = tab(k, f"{STUBBORN} & say a $!")
    at = close(k, wid)
    rc(k, "load-config")
    took = gone(at, names.values(), "a reload in the grace second", 5)
    print(f"ok  {mode}: a reload in the middle: gone after {took:.2f} s", flush=True)

    wid, names = tab(k, f"{STUBBORN} & say a $!")
    _wid, still_open = tab(k, f"{STUBBORN} & say a $!")
    at = close(k, wid)
    k["proc"].send_signal(signal.SIGTERM)
    clean_exit(k["proc"])
    took = gone(at, [*names.values(), *still_open.values()], "kitty quit in the grace second", 6)
    print(f"ok  {mode}: kitty quits in the middle: the closed pane and the open one gone after {took:.2f} s", flush=True)

    assert runs(other["a"]), "a program of another kitty was ended"
    assert runs(left["a"]), "the control: without kirX the stubborn program should still run, so this rig proves nothing"
    log = (home / "kirx/log").read_text()
    assert "kirx closing" not in log and "Traceback" not in log, log[-1500:]
    print(f"ok  {mode}: another kitty's program untouched; control: closed without kirX it is still there", flush=True)



def run_all(main):
    """Run the checks, and end everything they started."""
    try:
        main()
    except AssertionError as e:
        print(f"FAIL {mode}: {e}")
        sys.exit(1)
    finally:
        for p in kitties:
            if p.poll() is None:
                p.terminate()
        try:
            for p in kitties:
                clean_exit(p)
        finally:
            for pid in mine:
                if runs(pid):
                    os.kill(pid, signal.SIGKILL)


if __name__ == "__main__":
    run_all(main)
