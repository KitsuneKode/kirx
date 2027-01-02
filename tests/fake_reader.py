#!/usr/bin/env python3
"""Stand-ins for the agents `kirx fanout` starts, named by the file this is copied to. Each takes its first prompt the way that CLI documents, reads files in its own folder
without asking and ASKS before it reads anything outside it. One JSON object per start goes to $FANOUT_LOG: {agent, cwd, argv, task, asked}.
claude puts @file into the prompt itself; devin loads --prompt-file; agy's reading of ignored files is not documented, so here it refuses them and takes a paste."""
import json
import os
import re
import sys
import time

agent, argv, cwd = os.path.basename(sys.argv[0]), sys.argv[1:], os.getcwd()
seen = {"agent": agent, "cwd": cwd, "argv": argv, "task": None, "asked": False}


def read(name):
    path = os.path.realpath(os.path.join(cwd, name))
    if not path.startswith(cwd + os.sep):
        seen["asked"] = True
        return None
    with open(path, encoding="utf-8") as f:
        return f.read()


def note():
    with open(os.path.join(os.environ["FANOUT_LOG"], f"{agent}.{os.getpid()}"), "w", encoding="utf-8") as f:
        json.dump(seen, f)


if agent == "devin" and "--prompt-file" in argv:
    seen["task"] = read(argv[argv.index("--prompt-file") + 1])
elif argv and agent != "agy":
    said = argv[-1]
    named = re.search(r"@(\S+)" if agent == "claude" else r"Read (\S+) in this folder", said) or re.search(r'file "([^"]+)"', said)
    seen["task"] = read(named[1]) if named else said
note()
if sys.stdin.isatty() and agent == "agy":
    import tty
    tty.setraw(0)
    time.sleep(1)                                          # it draws its prompt a moment after it starts
    sys.stdout.write("\x1b[?2004h\x1b[2J\x1b[HWelcome\r\n" + "─" * 30 + "\r\n>\r\n" + "─" * 30 + "\r\n  ? for shortcuts")
    sys.stdout.flush()
    while True:
        seen["typed"] = seen.get("typed", "") + os.read(0, 65536).decode()
        note()
if os.environ.get("FANOUT_STAY"):
    time.sleep(600)
