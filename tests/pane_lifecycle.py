"""Check ownership and process safety in look.sh's disposable kitty."""
import json
import os
from pathlib import Path
import shlex
import subprocess
import sys
import time

sock, dest, theme, tmp, xid, pid = sys.argv[1:]
repo = Path(__file__).resolve().parents[1]
root = Path(tmp)
env = dict(PATH=os.environ["PATH"], HOME=str(root/"home"), XDG_RUNTIME_DIR=str(root/"run"),
           KITTYMUX_SOCKET_DIRS=str(root/"run"), KITTYMUX_STATE=str(root/"world/state"),
           KITTY_LISTEN_ON=sock, KITTY_PID=pid, KITTY_CONFIG_DIRECTORY=str(root/"cfg"), REX_AUTOSTART="0")


def run(*args, **kwargs):
    return subprocess.check_output(list(map(str, args)), timeout=12, text=True, **kwargs).strip()


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def geo():
    return json.loads(rc("kitten", repo/"tests/probe_card_geometry.py"))[0]


def ids():
    return {w["id"] for o in json.loads(rc("ls")) for t in o["tabs"] for w in t["windows"]}


def wait(label, check):
    deadline = time.monotonic()+10
    while not check():
        assert time.monotonic() < deadline, label
        time.sleep(.12)


def x(*args):
    run("xdotool", *args)
    time.sleep(.24)


def click(wid, key):
    wait("no "+key, lambda: key in dict(geo()["cards"].get(str(wid), [0, 0, []])[2]))
    l, t, r, b = dict(geo()["cards"][str(wid)][2])[key]
    x("mousemove", (l+r)//2, (t+b)//2, "click", 1)


def snap(label):
    run("import", "-window", xid, Path(dest)/f"{theme}-{label}.png")


def close(wid):
    if wid in ids():
        rc("close-window", "--match", f"id:{wid}")
        wait("fixture remained", lambda: wid not in ids())


def hidden(wid):
    return str(wid) in geo()["restored"]


def inbox():
    data = json.loads(run(repo/"bin/kirx", "inbox", "--json", env=env))
    return [e for e in data["events"] if e["status"] == "unread"]


rc("goto-layout", "splits")
original = geo()["active"]


def select(wid):
    rc("focus-window", "--match", f"id:{wid}")


def covered(which):
    initial = ids()
    cwd = root/"home/code/web"
    a = int(rc("launch", "--type=tab", "--cwd", cwd, "--title", "Notes", "sleep", "600"))
    rc("goto-layout", "splits")
    b = int(rc("launch", "--location=vsplit", "--cwd", cwd, "--title", "Build", "sh", "-c",
               r"printf '\033[7mBUILD OUTPUT\033[0m\n'; exec sleep 600"))
    panes = initial | {a, b}
    x("windowfocus", xid)

    def card(key="ctrl+alt+v"):
        x("key", key)
        wait("card did not open", lambda: geo()["menu_ready"])

    def parked(wid):
        wait("reader survived or marker lost", lambda: ids() == panes and hidden(wid))
        assert str(wid) not in geo()["cards"]

    if which == "owner":
        select(a)
        card("ctrl+alt+g")
        x("key", "ctrl+alt+l")
        assert geo()["active"] == b
        card()
        snap("new-owner")
        x("type", "--delay", 60, "close pane")
        x("key", "Return")
        wait("Close did not run", lambda: len(ids()) == len(panes)-1)
        assert ids() == panes - {b}, "Close used the previous pane"
    elif which == "float":
        x("key", "ctrl+alt+shift+equal")
        wait("no float", lambda: len(json.loads(rc("ls"))) == 2)
        floating = run("xdotool", "search", "--class", "kittymux-float").splitlines()[0]
        x("windowfocus", floating)
        card()
        x("type", "unfinished")
        x("key", "ctrl+alt+shift+minus")
        x("windowfocus", xid)
        wait("float not parked", lambda: hidden(b))
        snap("float-min")
        # The surviving shell is blank. Look for the other pane's inverse
        # video banner in its text area, excluding the cursor at the left.
        from PIL import Image
        left, top, right, bottom = geo()["cells"][str(a)]
        with Image.open(Path(dest)/f"{theme}-float-min.png") as picture:
            body = picture.crop((left+60, top, right, bottom)).convert("L")
            low, high = body.getextrema()
            assert high-low < 80, "parked float still painted over the visible pane"
        parked(b)
        x("key", "ctrl+alt+shift+minus")
        wait("float did not return", lambda: len(json.loads(rc("ls"))) == 2)
    elif which == "click":
        for side in ("hsplit", "vsplit"):
            panes.add(int(rc("launch", "--location="+side, "--cwd", cwd, "sleep", "600")))
        select(a)
        card()
        x("key", "ctrl+alt+l")
        assert geo()["active"] in panes - {a}
        click(a, "minimise")
        parked(a)
        card()
        snap("after-min")
        assert hidden(a)
        x("key", "Escape")
        parked(a)
    elif which == "others":
        click(b, "minimise")
        parked(b)
        extra = int(rc("launch", "--location=hsplit", "sleep", "600"))
        select(a)
        rc("action", "close_other_windows_in_tab")
        wait("visible sibling survived", lambda: extra not in ids())
        assert ids() == panes and hidden(b), "Close others killed a minimised pane"
    elif which == "direct":
        for key in ("ctrl+alt+v", "ctrl+shift+f", "set_tab_title", "close_window_with_confirmation"):
            select(b)
            if key.startswith("ctrl"):
                x("key", key)
            else:
                rc("action", key)
            wait("missing reader "+key, lambda: len(ids()) > len(panes))
            time.sleep(.45)
            if key != "close_window_with_confirmation":
                x("type", "unfinished")
            rc("kitten", repo/"tests/probe_card_geometry.py", "minimise", b)
            parked(b)
            select(b)
            wait("cannot restore", lambda: geo()["active"] == b)
    elif which == "maintenance":
        click(b, "minimise")
        parked(b)
        # Use a separate, empty config directory. Never unlink the running
        # fixture's own keys, modules or fonts.
        private = dict(env, KITTY_CONFIG_DIRECTORY=str(root/"empty-config"))
        run(repo/"bin/kirx", "uninstall", "--yes", env=private)
        wait("uninstall left pane hidden", lambda: not hidden(b) and str(b) in geo()["cards"])
        assert geo()["active"] == a and ids() == panes
    elif which == "same":
        select(a)
        card()
        x("key", "ctrl+alt+l")
        card()
        x("type", "--delay", 60, "minimise pane")
        x("key", "Return")
        parked(b)
    for wid in ids() - initial:
        close(wid)
    select(original)
    print("ok  covered pane", which, flush=True)


for case in ("owner", "float", "click", "others", "direct", "same", "maintenance"):
    if os.getenv("KMX_LIFECYCLE") == case:
        covered(case)
        sys.exit()
    if os.getenv("KMX_LIFECYCLE") == "1":
        covered(case)


def navigation():
    a = int(rc("launch", "--type=tab", "sleep", "600"))
    rc("goto-layout", "splits")
    b, c = [int(rc("launch", "--location="+side, "sleep", "600")) for side in ("vsplit", "hsplit")]
    select(b)
    click(b, "minimise")
    for layout, start, command in (
        ("splits", c, "previous_window"), ("splits", a, "next_window"),
        ("stack", a, "neighboring_window right"), ("fat", a, "neighboring_window bottom"),
    ):
        rc("goto-layout", layout)
        select(start)
        rc("action", *command.split())
        assert hidden(b) and geo()["active"] == (c if start == a else a), (layout, command, geo())
    rc("goto-layout", "splits")
    select(a)
    x("key", "ctrl+alt+2")
    assert hidden(b) and geo()["active"] == c
    select(b)
    click(b, "minimise")
    x("key", "ctrl+alt+o")
    assert hidden(b), "history revealed hidden pane"
    close(geo()["active"])
    assert hidden(b), "closing a pane revived a hidden sibling"
    close(geo()["active"])
    wait("last visible pane did not reveal one", lambda: geo()["active"] == b and not hidden(b))
    close(b)
    select(original)
    print("ok  cycling, number, history, neighbours and close skip hidden panes", flush=True)


navigation()
base = int(rc("launch", "--location=vsplit", "sleep", "600"))
overlay = int(rc("launch", "--type=overlay", "sleep", "600"))
rc("focus-window", "--match", f"id:{original}")
rc("focus-window", "--match", f"id:{overlay}")
# Right-click the tab while its second group is covered by a non-kirX overlay.
band = next(h for h in geo()["bands"] if h[0] == "tab")
x("windowfocus", xid, "mousemove", 45, (band[2]+band[3])//2, "click", 3)
wait("tab menu did not open", lambda: geo()["menu_ready"])
x("key", "Down", "Down", "Down", "Down", "Return")
wait("tab menu minimised the wrong group", lambda: hidden(base))
assert not hidden(original) and {base, overlay, original} <= ids()
rc("focus-window", "--match", f"id:{overlay}")
wait("overlay did not return to its own pane", lambda: not hidden(base) and geo()["active"] == overlay)
x("windowfocus", xid, "key", "ctrl+alt+v")
wait("palette did not open", lambda: geo()["menu_ready"])
x("type", "--delay", 60, "close pane")
x("key", "Return")
wait("overlay action missed its group", lambda: overlay not in ids() or base not in ids())
assert {original, base} <= ids() and overlay not in ids(), "Close pane must only dismiss the overlay"
close(base)
print("ok  overlay close targets only its own group", flush=True)

second = int(rc("launch", "--location=vsplit", "sleep", "600"))
click(second, "zoom")
click(second, "minimise")
wait("maximised pane was not minimised", lambda: hidden(second))
g = geo()
assert len(json.loads(rc("ls"))) == 1 and len(g["cards"]) == 1
assert g["cells"][str(original)][2] - g["cells"][str(original)][0] > (g["size"][0]-g["left"])*.85
assert not g["internal_focus"][str(second)]
session = root/"saved.kitty-session"
rc("action", "save_as_session", "--save-only", "--use-foreground-process", session)
wait("session missing", session.exists)
saved = session.read_text()
assert "kittymux_float_" not in saved and "kittymux-float" not in saved and "sleep 600" in saved
# Restore the actual save in another private process. Only look.sh fixtures
# and the known sleep command above are in this file.
for line in saved.splitlines():
    if line.startswith("launch "):
        argv = shlex.split(line)
        assert str(root/"agent") in argv or argv[-2:] == ["sleep", "600"]
other = dict(env, DISPLAY=os.environ["DISPLAY"], LANG="C.UTF-8", KITTYMUX_NOTIFY="0",
             KITTYMUX_STATE=str(root/"restored-state"), XDG_CACHE_HOME=str(root/"restored-cache"),
             XDG_DATA_HOME=str(root/"data"), XDG_CONFIG_HOME=str(root/"xcfg"), LIBGL_ALWAYS_SOFTWARE="1")
for name in ("KITTY_PID", "KITTY_LISTEN_ON"):
    other.pop(name)
q = subprocess.Popen(["kitty", "-o", "linux_display_server=x11", "--session", session],
                     env=other, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
try:
    path = root/"run"/f"mykitty-{q.pid}"
    wait("restore socket", path.is_socket)
    restored, = json.loads(run("kitty", "@", "--to", f"unix:{path}", "ls"))
    assert [len(t["windows"]) for t in restored["tabs"]] == [2, 1]
    assert all(not w.get("kirx_minimised") for t in restored["tabs"] for w in t["windows"])
finally:
    q.terminate()
    q.wait(timeout=10)
x("windowfocus", xid)
close(second)
wait("dead restore row", lambda: not hidden(second))
print("ok  saved membership, zoom, focus and child exit", flush=True)

trigger = root/"report"
script = root/"request"
script.write_text("""#!/usr/bin/env bash
if [ "$1" != go ]; then exec -a claude bash "$0" go; fi
printf '\\033]2;Review changes\\033\\\\'
printf '\\033]7501;state=working:app=claude\\033\\\\'
while [ ! -f "$HOME/../report" ]; do sleep .1; done
printf '\\033]7501;state=blocked:app=claude:kind=permission:msg=UnVu\\033\\\\'
while :; do sleep 60; done
""")
script.chmod(0o700)
agent = int(rc("launch", "--location=vsplit", script))
wait("working state", lambda: any(s.get("state") == "working" for o in json.loads(rc("ls")) for t in o["tabs"]
                                  for w in t["windows"] if w["id"] == agent for s in w["program_status"]))
click(agent, "minimise")
wait("agent not minimised", lambda: hidden(agent))
assert not geo()["internal_focus"][str(agent)]
wait("scanner did not see working", lambda: geo()["restored"].get(str(agent)) == "working")
trigger.touch()
wait("scanner did not see blocking", lambda: geo()["restored"].get(str(agent)) == "waiting")
notices = root/"home/notices"
wait("no popup for minimised agent", lambda: notices.exists() and f"x-kittymux-window:{agent}" in notices.read_text())
wait("request not unread", lambda: any(str(e["w"]) == str(agent) for e in inbox()))
snap("request")
extra = int(rc("launch", "--location=vsplit", "sleep", "600"))
click(extra, "zoom")
wait("zoom missing", lambda: len(geo()["cards"]) == 1)
run(repo/"bin/kirx", "inbox", "jump", env=env)
wait("jump missed hidden pane", lambda: geo()["active"] == agent and str(agent) in geo()["cards"] and not hidden(agent))
l, _, r, _ = geo()["cells"][str(agent)]
assert r-l > 50 and len(geo()["cards"]) == 3, "inbox jump focused a collapsed split"
assert not any(str(e["w"]) == str(agent) for e in inbox())
close(extra)
print("ok  synthetic popup, unread event, inbox jump and acknowledgement", flush=True)

click(agent, "minimise")
wait("no restore row", lambda: hidden(agent))
off = root/"world/state/pxbar-off"
off.touch()
rc("load-config")
wait("missing text restore row", lambda: agent in geo()["text_hits"].values() and not geo()["cards"])
snap("text")
restore_chord = "ctrl+alt+shift+minus"
x("key", restore_chord)
wait("shortcut did not restore", lambda: geo()["active"] == agent and agent not in geo()["text_hits"].values())
off.unlink()
rc("load-config")
wait("cards after text restore", lambda: str(agent) in geo()["cards"])
click(agent, "minimise")
off.touch()
rc("load-config")
wait("second text restore row", lambda: agent in geo()["text_hits"].values() and not geo()["cards"])
g = geo()
row = next(int(y) for y, wid in g["text_hits"].items() if wid == agent)
x("mousemove", 35, int(g["bar_top"] + (row+.5)*g["row_height"]), "click", 1)
wait("text click missed", lambda: geo()["active"] == agent)
off.unlink()
rc("load-config")
click(agent, "minimise")
wait("no row after reload", lambda: hidden(agent))
rc("action", "close_os_window")
wait("window did not ask", lambda: geo()["active"] != original)
time.sleep(.5)
snap("os-question")
x("key", "n")
wait("window close cancellation", lambda: geo()["active"] == original and hidden(agent))
# Keep a separate visible window for the rest of look.sh. Confirming the
# original window closes every one of its panes, including the hidden agent.
other = int(rc("launch", "--type=os-window", "sleep", "600"))
rc("focus-window", "--match", f"id:{original}")
x("windowfocus", xid)
rc("action", "close_os_window")
wait("second close prompt", lambda: geo()["active"] != original)
time.sleep(.5)
x("key", "y")
wait("orphaned pane after OS close", lambda: ids() == {other})
print("PASS: text row and shortcut, reload, OS-window close, no orphan")
