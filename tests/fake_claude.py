#!/usr/bin/env python3
"""A stand-in for Claude Code, for the keep alive tests: run it as `python3 DIR/claude`. It keeps Claude's own two files for a
conversation (the list of live sessions and the transcript), leaves on SIGTERM after a moment, and writes down what happened in
$KEEP_LOG: when it starts, when it ends, and TWICE when another copy has the same conversation open.

Files beside the log change it: `refuse` ends one that has no kitty around it, `stubborn` makes it ignore SIGTERM."""
import json
import os
import pathlib
import signal
import sys
import time

args = sys.argv[1:]
if "--help" in args:
    sys.exit(print("--resume --continue"))
log = pathlib.Path(os.environ["KEEP_LOG"])
home = pathlib.Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude"))
sid = next((args[args.index(f) + 1] for f in ("--resume", "--session-id") if f in args), os.environ.get("KEEP_SID"))
in_kitty = "KITTY_WINDOW_ID" in os.environ
mine = home / "sessions" / f"{os.getpid()}.json"
words = home / "projects" / "-work" / f"{sid}.jsonl"


def note(what):
    with log.open("a") as f:
        print(what, "kitty" if in_kitty else "rex", os.getpid(), sid, os.getcwd(), home.name, file=f)


def leave(*_):
    time.sleep(.3)                                       # it saves first: a second copy started at once would meet it
    mine.unlink(missing_ok=True)
    note("end")
    os._exit(0)


def runs(pid):
    try:
        return open(f"/proc/{pid}/stat").read().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


signal.signal(signal.SIGTERM, signal.SIG_IGN if (log.parent / "stubborn").exists() else leave)
signal.signal(signal.SIGHUP, leave)
if "--resume" in args and not words.exists() and "KEEP_NEW" not in os.environ or not in_kitty and (log.parent / "refuse").exists():
    note("refused")
    sys.exit("No conversation found")
for other in (home / "sessions").glob("*.json"):
    if json.loads(other.read_text())["sessionId"] == sid and runs(other.stem):
        note("TWICE")
mine.parent.mkdir(parents=True, exist_ok=True)
start = open("/proc/self/stat").read().rsplit(")", 1)[1].split()[19]
mine.write_text(json.dumps(dict(sessionId=sid, pid=os.getpid(), procStart=start, cwd=os.getcwd())))
if not (log.parent / "empty").exists():
    words.parent.mkdir(parents=True, exist_ok=True)
    words.touch()
note("start")
print(f"conversation {sid[:8]} in {'kitty' if in_kitty else 'rex'}", flush=True)
while True:
    time.sleep(.05)
