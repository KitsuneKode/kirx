"""Pictures of Keep this tab alive, with real clicks: the menu, the question for a quiet and a working agent, and the pane's own
messages. Runs inside tests/look.sh (KMX_ABOVE), see docs/agents/verify.md. A silent socket stands in for Rex, so nothing moves."""
import json
import os
from pathlib import Path
import runpy
import shlex
import shutil
import socket
import subprocess
import sys
import time
import uuid

HERE = Path(__file__).resolve().parent
if sys.argv[1:] == ["writer"]:
    runpy.run_path(str(HERE / "open_times.py"))
os.environ["BENCH_LIBRARY"] = "1"
B = runpy.run_path(str(HERE / "open_times.py"))
key, click, move, kitty, out, theme, root = B["P_"].key, B["P_"].click, B["P_"].move, B["kitty"], B["out"], B["theme"], Path(B["root"])
scale = B["at"]["scale"]


def card():
    """The question that is open. None for no card, and for the menu, which says nothing."""
    try:
        return json.loads(kitty("kitten", HERE / "probe_card_geometry.py", "close-state") or "null")
    except subprocess.CalledProcessError:
        return None


def shot(name):
    time.sleep(.3)
    subprocess.run(["import", "-window", "root", out / f"{theme}-keep-{name}.png"], check=True)


def until(label, good):
    end = time.monotonic() + 20
    while not good():
        assert time.monotonic() < end, label
        time.sleep(.05)


def ask(tab, name):
    """Right-click the tab and choose the item by its first letter."""
    x, y = next(t["row"] for t in B["spots"]()["tabs"] if t["id"] == tab)
    move(x, y), time.sleep(.2), click(3)
    until(f"{name}: no menu", lambda: B["spots"]()["menu"])
    key("k")
    shot(f"{name}-menu")
    key("Return")
    until(f"{name}: no question", lambda: (card() or {}).get("said"))
    shot(name)
    return card()["said"]


def agent(line, *flags, known=True):
    """The stand-in for Claude Code, with `line` on its screen. `known`: it keeps Claude's list of live sessions, so kirX can tell its conversation."""
    (root / "bin").mkdir(exist_ok=True)
    shutil.copy(HERE / "fake_claude.py", root / "bin" / "claude")
    run = shlex.join([sys.executable, str(root / "bin" / "claude"), *flags])
    wid = int(kitty("launch", "--type=tab", "--cwd", "/", "--env", f"KEEP_LOG={root / 'keep.log'}", "--env", f"KEEP_SID={uuid.uuid4()}",
                    "bash", "-c", f"printf '\\033[?25l\\n  {line}\\n'; exec {run} >/dev/null"))
    time.sleep(1.5)
    tab, window = next((t["id"], w) for t in json.loads(kitty("ls"))[0]["tabs"] for w in t["windows"] if w["id"] == wid)
    if not known:
        (root / "home" / ".claude" / "sessions" / f"{window['foreground_processes'][0]['pid']}.json").unlink()
    return wid, tab


wid, tab = agent("Done.")
assert ask(tab, "no-rex")[0] in ("Start Rex first?", "Install Rex first")
key("Escape")
rex = socket.socket(socket.AF_UNIX)
(root / "run" / "rex").mkdir()
rex.bind(str(root / "run" / "rex" / "server.sock"))
assert ask(tab, "quiet")[1].startswith("It restarts")
key("y")
text = lambda: kitty("get-text", "--match", "state:focused")          # noqa: E731
until("no word from the pane", lambda: "does not answer" in text())
shot("no-answer")
key("Escape")
until("one Escape did not close it", lambda: "does not answer" not in text())
busy, tab = agent("* Thinking (esc to interrupt)", "--dangerously-skip-permissions")
said = ask(tab, "working")[1]
assert said.startswith("Claude Code is working.\n") and "without asking for permission" in said, said
key("Return")                                                        # it starts on Cancel: nothing may happen
time.sleep(.6)
assert "Thinking" in text() and not card(), "Enter did not cancel"
# one that cannot say which conversation it has: no question, the pane says why not
_, unknown = agent("Ready", known=False)
spot = next(t["row"] for t in B["spots"]()["tabs"] if t["id"] == unknown)
move(*spot), time.sleep(.2), click(3)
until("no menu", lambda: B["spots"]()["menu"])
key("k"), key("Return")
until("no reason", lambda: "cannot tell" in text())
assert not card(), "it asked about something it cannot do"
shot("unknown")
key("Escape")
until("one Escape did not close it", lambda: "cannot tell" not in text())
kitty("focus-window", "--match", f"id:{busy}")
move(*(round(v * scale) for v in (23, 22))), click(), time.sleep(.8)
ask(tab, "compact")
print("PASS: keep alive, every picture taken")
