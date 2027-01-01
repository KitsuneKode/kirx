"""Real keystrokes and pane contents in look.sh's private, credential-free kitty."""
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import time

sock, xid, tmp, mode = sys.argv[1:]
work = Path(tmp) / "home/code/web"
assert sock.startswith(f"unix:{tmp}/run/mykitty-") and work.is_dir()


def run(*args):
    return subprocess.check_output(list(map(str, args)), text=True, timeout=8)


def rc(*args):
    return run("kitty", "@", "--to", sock, *args)


def x(*args):
    run("xdotool", *args)


def key(*keys):
    x("key", "--clearmodifiers", *keys)


def row():
    return json.loads(rc("kitten", Path(__file__).with_name("probe_app_row.py")))


def text():
    return rc("get-text", "--match", f"id:{wid}")


def wait(label, check, seconds=15):
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        result = check()
        if result:
            return result
        time.sleep(.09)
    # Do not log real agent screens or htop's process list.
    r = row()
    info = {k: r[k] for k in ("columns", "lines", "logo", "state", "agent", "scan")}
    if mode == "tools" and r["logo"] == "neovim":
        lines = text().splitlines()
        info["grid"] = len(lines), [len(line) for line in lines[:2] + lines[-3:]]
        info["cursor_line"] = re.findall(r"LINE(\d+)", "\n".join(lines))
        info["edge"] = [i for i, line in enumerate(lines) if "EDGE" in line]
    raise AssertionError((label, info))


def shown(pattern):
    wait(pattern, lambda: re.search(pattern, text(), re.I))


def windows():
    return [w["id"] for o in json.loads(rc("ls")) for t in o["tabs"] for w in t["windows"]]


def close():
    # Offline, Claude quits by itself after a while. It must still be up now and gone soon after the key.
    assert wid in windows(), "the app closed before the close key"
    if not os.environ.get("REAL_APPS_CONTROL"):     # the control: without the key, both modes must fail
        key("ctrl+shift+w")
    wait("close did not return to original pane", lambda: windows() == [origin], 4)


def agents():
    # Keep Claude's first connectivity screen up without ever contacting
    # the provider. Listen only on loopback, never read or forward a byte.
    with socket.socket() as pending:
        pending.bind(("127.0.0.1", 0))
        pending.listen()
        first_screens(f"http://127.0.0.1:{pending.getsockname()[1]}")


def first_screens(proxy):
    global wid
    for name, first in (("claude", "text style|choose.*theme|welcome to claude|sign in"),
                        ("codex", "sign in|welcome to codex|log in")):
        # No inherited auth/config, no prompt, no account selection, no consent.
        wid = int(rc("launch", "--type=tab", f"--cwd={work}", "env",
                     "DISABLE_AUTOUPDATER=1", "CLAUDE_CODE_DISABLE_NONESSENTIAL_TRAFFIC=1",
                     f"HTTPS_PROXY={proxy}", f"HTTP_PROXY={proxy}", name))
        shown(first)

        def detected():
            r = row()
            assert not {r["state"], r["scan"]} & {"working", "done"}, name
            if r["agent"] == name and r["logo"] == name and r["title"].strip():
                return r["at"]
            return 0

        first_scan = wait(name + " sidebar", detected)
        wait(name + " second scan", lambda: detected() > first_scan)
        close()
        print("ok", name, "logged-out screen, agent, logo, idle close", flush=True)


def start(command, pattern, logo=None):
    global wid
    wid = int(rc("launch", "--type=tab", f"--cwd={work}", "bash", "--noprofile", "--norc", "-i"))
    line = ("printf '\\033[2J\\033[HBEFORE\\n'; " + command
       + "; printf '\\nEXIT-%s\\n' $?\r")
    subprocess.run(["kitty", "@", "--to", sock, "send-text", "--match", f"id:{wid}", "--stdin"],
                   input=line.encode(), check=True, timeout=8)
    shown(pattern)

    def named():
        r = row()
        title = r["title"].strip()
        return (title and title.lower() not in {"bash", "sh", "env", "~"} and "/" not in title
                and (not logo or r["logo"] == logo))

    wait(command.split()[0] + " sidebar", named)
    print("ok ", command.split()[0], "screen and sidebar", flush=True)


def finish(*keys, alternate=True):
    key(*keys)
    shown(r"(?m)^EXIT-0$")
    if alternate:
        assert "BEFORE" in text() and "row0001" not in text(), "alternate screen not restored"
    close()


def editor():
    start("nvim -u NONE -i NONE -n -c 'set nowrap mouse=a laststatus=2 statusline=LINE%l%=EDGE' rows",
          "LINE1", "neovim")

    def filled(changed):
        r = row()
        if not changed(r):
            return False
        cols, lines = r["columns"], r["lines"]
        screen = text().splitlines()
        if len(screen) < lines-1 or not screen[lines-2].endswith("EDGE") or len(screen[lines-2]) != cols:
            return False
        for i in range(1, lines-1):
            if screen[i-1] != f"row{i:04d}".ljust(cols, "."):
                return False
        return r

    def pixels(r):
        # Compare what X actually shows too. Leave out the cursor row and
        # command line, which may briefly show editor key hints.
        left, top, cw, ch = r["geom"]
        crop = f"{r['columns']*cw}x{(r['lines']-2)*ch}+{left}+{top+ch}"
        return subprocess.check_output(["import", "-window", xid, "-crop", crop,
                                        "-depth", "8", "rgb:-"], timeout=8)

    initial = wait("editor edges", lambda: filled(lambda r: True))
    x("windowsize", xid, 960, 620)
    small = wait("editor resize", lambda: filled(lambda r: r["lines"] < initial["lines"]))
    before = pixels(small)
    assert len(set(before)) > 1, "blank editor"
    key("ctrl+alt+b")
    wait("sidebar hidden", lambda: filled(lambda r: r["columns"] > small["columns"] and not r["title"]))
    key("ctrl+alt+b")
    r = wait("sidebar restored", lambda: filled(lambda r: r["geom"] == small["geom"] and r["title"]))
    wait("stale editor pixels after sidebar toggle", lambda: pixels(r) == before)
    left, top, cw, ch = r["geom"]
    x("mousemove", "--window", xid, left + cw * 4, top + 4 * ch + ch // 2, "click", 1)
    shown(r"LINE5\s")
    key("j")
    shown(r"LINE6\s")
    finish("Escape", "Z", "Q")
    print("ok  nvim grid, resize, sidebar, click, key, restored screen", flush=True)


def tools():
    (work / "rows").write_text("".join(f"row{i:04d}".ljust(320, ".") + "\n" for i in range(1, 250)))
    editor()
    start("htop", "F1.*Help")
    key("F1")
    shown("Press any key|htop [0-9]")
    key("Escape")
    shown("F1.*Help")
    finish("q")
    start("less -S rows", "row0001")
    key("shift+g")
    shown("row0249")
    finish("q")
    start("fzf < rows > chosen", "row0001")
    x("type", "0243")
    shown("row0243")
    finish("Return")
    assert (work / "chosen").read_text().startswith("row0243")
    (work / "patch").write_text("before\n")
    run("git", "-C", work, "add", "patch")
    (work / "patch").write_text("after\n")
    start("git add -p patch", "Stage this hunk", "git")
    finish("y", "Return", alternate=False)
    assert run("git", "-C", work, "show", ":patch") == "after\n"


origin = json.loads(rc("ls"))[0]["tabs"][0]["windows"][0]["id"]
(agents if mode == "agents" else tools)()
print("PASS: real", mode)
