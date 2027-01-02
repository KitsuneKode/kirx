"""The checks of tests/smoke_undo.sh: a closed pane or tab goes on out of sight and comes back as the same program in the same place."""
import json
import os
from pathlib import Path
import subprocess
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "tests"))
import ending_rig as R  # noqa: E402
from ending_rig import P, gone, note, rc, runs, until  # noqa: E402

KIT = str(ROOT / "python")
COUNTER = "python3 -c 'import time\nn = 0\nwhile True:\n    n += 1; print(\"tick\", n, flush=True); time.sleep(.1)'"


def ls(k):
    """kitty 0.51.1 itself refuses an `ls` in the instant in which a pane is gone and its docks are still ending: ask again."""
    end = time.monotonic() + 3
    while True:
        try:
            return json.loads(rc(k, "ls"))
        except AssertionError as e:
            if "is not in list" not in str(e) or time.monotonic() > end:
                raise
            time.sleep(.02)


def tabs(k):
    return [(t["id"], t["title"], [w["id"] for w in t["windows"]]) for o in ls(k) for t in o["tabs"]]


def pid_of(k, wid):
    return note(next(w["pid"] for o in ls(k) for t in o["tabs"] for w in t["windows"] if w["id"] == int(wid)))


def probe(k, *args):
    got = rc(k, "kitten", "--match", "id:1", str(ROOT / "tests/probe_undo.py"), *(args or ("state",)))       # the first pane, which stays open
    return json.loads(got) if got else None


def kit(k, name, *args, wid=None):
    """What the keys run."""
    if wid is not None:
        rc(k, "focus-window", "--match", f"id:{wid}")
    rc(k, "action", "kitten", f"{KIT}/{name}", *args)


def close(k, what, wid):
    kit(k, "close-kit.py", what, wid=wid)
    until(f"the {what} of {wid} did not go", lambda: int(wid) not in [w for _i, _t, ws in tabs(k) for w in ws])


def undo(k, wid):
    kit(k, "focus-kit.py", "reopen")
    until(f"{wid} did not come back", lambda: int(wid) in [w for _i, _t, ws in tabs(k) for w in ws], 3)


def text(k, wid):
    return rc(k, "get-text", "--match", f"id:{wid}", "--extent", "all")


def cli(k, *args):
    return subprocess.run([sys.executable, str(ROOT / "bin/kittymux"), "undo", *args], capture_output=True, text=True,
                          env={**k["env"], "KITTY_LISTEN_ON": k["sock"], "KITTY_PID": str(k["proc"].pid)})


def os_windows():
    """Closing an OS window must never redraw a destroyed native window, even when the last tab is still present."""
    for keep in (False, True):
        k = R.start("held" if keep else "plain", True, "tab_bar_edge left\ntab_bar_min_tabs 1\n", {"KITTYMUX_PXBAR": "on"})
        (k["state"] / "closeguard-off").touch()
        until("no sidebar in close test", lambda: probe(k)["drawn"])
        other = rc(k, "launch", "--type=os-window", "sh")
        until("second OS window", lambda: len(ls(k)) == 2)
        for wid in (other, "1"):
            if keep:
                job = rc(k, "launch", "--type=tab", "--match", f"id:{wid}", "sleep", "600")
                pid = pid_of(k, job)
                close(k, "tab", job)
                assert runs(pid) and probe(k)["kept"]
            rc(k, "action", "--match", f"id:{wid}", "close_os_window")
            if wid == other:
                until("first window must survive", lambda: len(ls(k)) == 1 and tabs(k)[0][2] == [1])
                assert not probe(k)["kept"]
            else:
                R.clean_exit(k["proc"])
            if keep:
                gone(time.monotonic(), [pid], "kept pane outlived its OS window", 4)
            print(f"ok  OS window closed cleanly (last={wid == '1'}, kept={keep})", flush=True)


def put_away(k):
    """A worktree goes to the Trash while a tab you just closed still works in it: asked by name, and only that program ends."""
    import pty
    data, repo, tree = R.home / "data", R.home / "repo", R.home / "lake"
    env = {**k["env"], "XDG_DATA_HOME": str(data), "GIT_CONFIG_GLOBAL": "/dev/null", "KITTY_LISTEN_ON": k["sock"], "KITTY_PID": str(k["proc"].pid), "KITTY_WINDOW_ID": "1"}
    for args in (["init", "-q", str(repo)], ["-C", str(repo), "-c", "user.name=Tester", "-c", "user.email=test@example.invalid", "commit", "-qm", "x", "--allow-empty"],
                 ["-C", str(repo), "worktree", "add", "-q", str(tree)]):
        subprocess.run(["git", *args], env=env, check=True)
    command = [str(ROOT / "bin/kirx"), "worktree", "put-away", str(tree)]
    subprocess.run([command[0], "board", "ideas"], cwd=tree, env=env, check=True)
    close(k, "window", next(w["id"] for o in ls(k) for t in o["tabs"] for w in t["windows"] if w["title"] == "Ideas"))      # saves as it goes: never named below
    here = rc(k, "launch", "--type=tab", "--tab-title", "lake", "--cwd", str(tree), "sleep", "600")
    other = rc(k, "launch", "--location=vsplit", "--cwd", "/", "sleep", "601")
    pids = [pid_of(k, here), pid_of(k, other)]
    close(k, "tab", here)
    got = subprocess.run([*command, "--yes"], cwd=repo, env=env, capture_output=True, text=True, stdin=subprocess.DEVNULL)
    assert got.returncode == 1 and " sleep in a tab you just closed is running there" in got.stderr and "," not in got.stderr.split(" is running")[0] and tree.exists() and runs(pids[0]), got
    master, slave = pty.openpty()
    said = R.home / "asked"
    with said.open("w") as out:
        asking = subprocess.Popen(command, cwd=repo, env=env, stdin=slave, stdout=out, stderr=out)
    until("no question", lambda: "Type y or yes" in said.read_text())
    os.write(master, b"yes\n")
    assert asking.wait(10) == 0 and "sleep in a tab you just closed" in said.read_text(), said.read_text()
    gone(time.monotonic(), pids[:1], "the program in the folder", 3)
    assert not tree.exists() and (data / "Trash/files/lake/.git").exists() and runs(pids[1]), said.read_text()
    undo(k, other)
    assert pid_of(k, other) == pids[1]
    gone(R.close(k, other), pids[1:], "fixture removed", 3)
    probe(k, "expire")
    until("Ideas is still kept", lambda: not probe(k)["kept"] and not probe(k)["ending"])
    for fd in (master, slave):
        os.close(fd)
    print("ok  put away a worktree: a program in a tab you just closed is asked about, and only that one ends", flush=True)


def hover_card():
    """Quit, and a closed OS window, while the compact bar's hover card is open. kitty once crashed on every one of these."""
    from subprocess import check_output, run
    if b"0.51.1" not in check_output(["kitty", "--version"]):
        return                                   # no hover card there
    for how in ("quit", "close_os_window"):
        k = R.start(f"peek-{how}", True, "tab_bar_edge left\ntab_bar_min_tabs 1\n", {"KITTYMUX_PXBAR": "on"})
        rc(k, "launch", "--type=tab", "--keep-focus", "sleep", "600")       # one tab alone may have no bar
        until("no sidebar under the card", lambda: probe(k)["drawn"])
        probe(k, "compact")
        xid = str(ls(k)[0]["platform_window_id"])
        run(["xdotool", "windowfocus", "--sync", xid], check=True)

        def rest(x=iter(range(16, 40))):         # a config still loading puts a card away: move a little and wait again
            run(["xdotool", "mousemove", "--window", xid, str(next(x)), "62", "sleep", ".5"], check=True)
            return probe(k)["peek"] == 1
        until("no hover card", rest)
        rc(k, "action", how)
        R.clean_exit(k["proc"])
        print(f"ok  {how} with a hover card open", flush=True)


def main():
    k = R.start("kirx", True, "tab_bar_edge left\ntab_bar_min_tabs 1\n", {"KITTYMUX_PXBAR": "on"})
    (k["state"] / "closeguard-off").touch()                # the questions have a rig of their own (smoke_ask)
    if os.environ.get("SMOKE_UNDO_CONTROL"):
        (k["state"] / "undo-close-off").touch()
    time.sleep(1)
    rc(k, "goto-layout", "splits")
    first = tabs(k)[0][2][0]

    # the control: closed the way a script closes, a program is gone, and this rig sees it
    wid = rc(k, "launch", "--type=tab", "sleep", "600")
    pid = pid_of(k, wid)
    gone(R.close(k, wid), [pid], "a pane closed by kitty @", 2)
    assert not probe(k)["kept"]
    print("ok  control: closed by `kitty @`, the program ends and nothing is kept", flush=True)

    # The saved layout excludes closed tabs. Two CLI callers cannot both win the same entry.
    from concurrent.futures import ThreadPoolExecutor
    wid = rc(k, "launch", "--type=tab", "--tab-title", "undo-fixture", "sleep", "600")
    pid = pid_of(k, wid)
    assert probe(k, "saved"), "the session control never contained the tab"
    close(k, "tab", wid)
    assert not probe(k, "saved"), "a closed tab would reopen from a saved session"
    number = str(probe(k)["kept"][0][0])
    with ThreadPoolExecutor(max_workers=2) as pool:
        results = list(pool.map(lambda n: cli(k, n).returncode, [number, number]))
    assert sorted(results) == [0, 1] and pid_of(k, wid) == pid and probe(k, "saved"), results
    close(k, "tab", wid)
    assert cli(k, number).returncode == 1, "an old undo restored a later close"
    undo(k, wid)
    gone(R.close(k, wid), [pid], "fixture removed", 3)
    print("ok  saved layout, simultaneous undo and a second close", flush=True)

    # one pane of three, with its own share of the room
    a = rc(k, "launch", "--type=tab", "--tab-title", "work", "sh")
    b = rc(k, "launch", "--location=vsplit", "sh", "-c", COUNTER)
    c = rc(k, "launch", "--location=hsplit", "sh")
    rc(k, "resize-window", "--match", f"id:{b}", "--axis", "vertical", "--increment", "4")
    rc(k, "resize-window", "--match", f"id:{b}", "--axis", "horizontal", "--increment", "9")
    time.sleep(.3)
    pid, before = pid_of(k, b), probe(k)["tabs"]
    close(k, "window", b)
    now = probe(k)
    assert runs(pid) and [int(b)] in [e[3] for e in now["kept"]] and now["timer"], now
    assert now["tabs"] != before and now["active"] in (int(a), int(c)) and now["focused"] in ([], [now["active"]]), now
    seen = max(int(line.split()[1]) for line in text(k, a).splitlines() or ["tick 0"] if line.startswith("tick")) if "tick" in text(k, a) else 0
    time.sleep(.6)
    undo(k, b)
    time.sleep(.3)
    assert probe(k)["tabs"] == before, f"the panes do not lie as before:\n{before}\n{probe(k)['tabs']}"
    now = probe(k)
    assert pid_of(k, b) == pid and now["active"] == int(b) and not now["kept"] and not now["timer"], now
    ticks = [int(line.split()[1]) for line in text(k, b).splitlines() if line.startswith("tick")]
    assert ticks == list(range(ticks[0], ticks[-1] + 1)) and len(ticks) > 12 and not seen, ticks
    print(f"ok  a pane: the same program ({len(ticks)} lines without a gap), the same place and size", flush=True)

    # a whole tab, in the middle, with two panes
    last = rc(k, "launch", "--type=tab", "--tab-title", "last", "sh")
    before, order = probe(k)["tabs"], [t for _i, t, _w in tabs(k)]
    pids = [pid_of(k, w) for w in (a, b, c)]
    close(k, "tab", a)
    assert all(runs(p) for p in pids) and len(tabs(k)) == 2
    listed = cli(k, "list").stdout
    assert "work" in listed and "tab" in listed, listed
    file = Path(k["state"]) / f"closed-{k['proc'].pid}.json"
    row = json.loads(file.read_text())["closed"][0]
    assert file.stat().st_mode & 0o777 == 0o600 and 25 < row["until"] - time.time() <= 31, row
    rc(k, "load-config")                                  # a reload in between changes nothing
    time.sleep(1)
    assert all(runs(p) for p in pids)
    got = cli(k)
    assert got.returncode == 0 and "work is back" in got.stdout, got
    time.sleep(.3)
    assert probe(k)["tabs"] == before, f"the tab does not lie as before:\n{before}\n{probe(k)}\n" + (R.home / "kirx/log").read_text()[-1500:]
    assert [t for _i, t, _w in tabs(k)] == order and [pid_of(k, w) for w in (a, b, c)] == pids
    assert not file.exists() and cli(k).returncode == 1
    print("ok  a tab: the same programs, the same position, name and panes, also over a reload, by `kirx undo`", flush=True)

    put_away(k)

    # the row at the foot of the sidebar, with a real click
    drawn = until("no sidebar", lambda: probe(k)["drawn"], 5)
    assert drawn and not probe(k)["row"]
    close(k, "window", b)
    (x, y), = until("the sidebar has no undo row", lambda: probe(k)["row"], 3)
    subprocess.run(["xdotool", "mousemove", str(x), str(y), "sleep", ".1", "click", "1"], check=True)
    until("the click did not bring it back", lambda: probe(k)["tabs"] == before, 3)
    until("the row stayed", lambda: not probe(k)["row"], 3)
    print("ok  the row in the sidebar: a click brings it back, and the row goes", flush=True)

    close(k, "window", b)
    close(k, "tab", a)
    undo(k, a)
    undo(k, b)
    assert probe(k)["tabs"] == before and pid_of(k, b) == pid, probe(k)
    print("ok  undo the tab first, then its pane returns to the original split", flush=True)

    # kitty's own close action counts as a person; its tab closes meanwhile, and the pane gets one of its own
    rc(k, "focus-window", "--match", f"id:{c}")
    rc(k, "action", "close_window")
    until("close_window did not go", lambda: int(c) not in [w for _i, _t, ws in tabs(k) for w in ws])
    close(k, "tab", a)
    assert [e[1] for e in probe(k)["kept"]] == ["tab", "pane"]
    number = probe(k)["kept"][1][0]
    assert cli(k, str(number)).returncode == 0
    assert [int(c)] in [w for _i, _t, w in tabs(k)] and runs(pids[2])
    undo(k, a)
    assert all(runs(p) for p in pids) and not probe(k)["kept"]
    print("ok  a pane whose tab went too comes back in a tab of its own", flush=True)

    # Moving the tab between OS windows also replaces kitty's Tab object.
    moving = rc(k, "launch", "--type=tab", "sh")
    split = rc(k, "launch", "--location=vsplit", "sleep", "600")
    close(k, "window", split)
    rc(k, "detach-tab", "--match", f"window_id:{moving}")
    until("moved tab", lambda: len(ls(k)) == 2)
    undo(k, split)
    assert [int(moving), int(split)] in [ws for _, _, ws in tabs(k)], tabs(k)
    rc(k, "action", "--match", f"id:{moving}", "close_os_window")
    until("moved window stayed", lambda: len(ls(k)) == 1)
    print("ok  the pane follows its tab to another OS window", flush=True)

    # its program ends by itself while nobody sees it
    close(k, "tab", c)
    os.kill(pids[2], 9)
    try:
        until("", lambda: not probe(k)["kept"] and not probe(k)["ending"] and not file.exists(), 3)
    except AssertionError:
        raise AssertionError(f"an ended program is still listed: {runs(pids[2])} {file.exists()} {probe(k)}") from None
    print("ok  a program that ends out of sight leaves the list", flush=True)

    # the time is up: the ending that always was
    rc(k, "kitten", str(ROOT / "tests/probe_undo.py"), "seconds", "1.5")
    wid, names = R.tab(k, f"{R.STUBBORN} & say a $!")
    close(k, "tab", wid)
    at = time.monotonic()
    time.sleep(.8)
    assert all(runs(p) for p in names.values()), "ended before its time"
    took = gone(at, names.values(), "its time is up", 5)
    until("still listed", lambda: not probe(k)["ending"] and not file.exists(), 2)
    print(f"ok  nobody wanted it back: the stubborn program is gone {took - 1.5:.2f} s after its time", flush=True)
    rc(k, "kitten", str(ROOT / "tests/probe_undo.py"), "seconds", "30")

    # never more than ten
    wids = [rc(k, "launch", "--type=tab", "sleep", "600") for _ in range(11)]
    pids = [pid_of(k, w) for w in wids]
    for w in wids:
        close(k, "tab", w)
    gone(time.monotonic(), pids[:1], "the oldest of eleven", 2)
    assert all(runs(p) for p in pids[1:]) and len(probe(k)["kept"]) == 10
    print("ok  the eleventh ends the oldest", flush=True)

    # another OS window takes its own with it
    w1 = rc(k, "launch", "--type=os-window", "sh")
    w2 = rc(k, "launch", "--type=tab", "--match", f"id:{w1}", "sleep", "600")
    gone_pid = pid_of(k, w2)
    close(k, "tab", w2)
    pids = pids[2:]                                       # it was the eleventh again
    assert runs(gone_pid)
    rc(k, "close-window", "--match", f"id:{w1}")
    gone(time.monotonic(), [gone_pid], "kept by an OS window that closed", 2)
    assert all(runs(p) for p in pids)
    until("its windows are still held", lambda: not probe(k)["ending"], 2)
    print("ok  an OS window takes what it kept with it, and nothing else", flush=True)

    # off: a close is a close
    (k["state"] / "undo-close-off").touch()
    wid = rc(k, "launch", "--type=tab", "sleep", "600")
    pid = pid_of(k, wid)
    close(k, "tab", wid)
    gone(time.monotonic(), [pid], "undo close is off", 2)
    print("ok  the setting off: the program ends at once", flush=True)

    # quit
    rc(k, "action", "quit")
    gone(time.monotonic(), pids, "kitty quit", 4)
    R.clean_exit(k["proc"])
    assert not file.exists()
    print("ok  kitty quits: nothing it kept runs on", flush=True)
    bad = [line for line in (R.home / "kirx/log").read_text().splitlines() if "Traceback" in line or "kirx undo" in line]
    assert not bad, (R.home / "kirx/log").read_text()[-3000:]
    _ = first, last
    os_windows()
    hover_card()


if __name__ == "__main__":
    R.run_all(main)
