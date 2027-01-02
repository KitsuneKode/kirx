#!/usr/bin/env python3
"""A stand-in for Claude Code that does what the real one documents, for rigs: it reads its settings again at every tool call, runs a PermissionRequest hook with
the request on stdin and waits for it, draws its own menu when the hook decides nothing, and has a prompt that takes a bracketed paste and sends only on Enter.

The rig copies it as `claude`. It does what the next line of $FAKE_DIR/do says ("ask COMMAND", or "odd": a menu kirX has never seen, below the prompt it leaves
on screen) and writes what reached it to $FAKE_DIR/log, one JSON list a line:
["key", bytes] for every read, ["sent", words] for every Enter at the prompt, ["decision", allow|deny] and ["menu", command]."""
import json
import os
from pathlib import Path
import re
import select
import subprocess
import sys
import termios
import tty

D = Path(os.environ["FAKE_DIR"])
SETTINGS = Path(os.environ.get("CLAUDE_CONFIG_DIR") or os.path.expanduser("~/.claude")) / "settings.json"
RULE = "─" * 40


def log(*what):
    with open(D / "log", "a") as f:
        f.write(json.dumps(what) + "\n")


def draw(said, tail):
    sys.stdout.write("\x1b[2J\x1b[H" + "\r\n".join([*said[-6:], "", *tail]))
    sys.stdout.flush()


def prompt(said, typed):
    draw(said, [RULE, "❯ " + typed, RULE, "  ⏵⏵ auto mode on (shift+tab to cycle)"])


def menu(said, command, ticks=0):
    """A counter runs on above it, as in the real one while other work goes on."""
    draw([f"✻ {ticks + 3} files · {ticks / 10:.1f}k tokens · {ticks // 10}s", *said[-5:]], [RULE, " Bash command", "", "   " + command, "", " Do you want to proceed?", " ❯ 1. Yes", "   2. No, and tell Claude what to do differently (esc)"])


def hook(command):
    """What the permission hook decides, or '' (none, timed out, or nothing printed)."""
    try:
        groups = json.loads(SETTINGS.read_text())["hooks"]["PermissionRequest"]
    except (OSError, ValueError, KeyError):
        return ""
    ask = json.dumps({"hook_event_name": "PermissionRequest", "tool_name": "Bash", "tool_input": {"command": command}, "cwd": os.getcwd()})
    for h in (h for g in groups for h in g["hooks"]):
        try:
            out = subprocess.run(h["command"], shell=True, input=ask, capture_output=True, text=True, timeout=h.get("timeout", 600)).stdout
            return json.loads(out)["hookSpecificOutput"]["decision"]["behavior"]
        except (subprocess.TimeoutExpired, ValueError, KeyError):
            pass
    return ""


def main():
    said, typed, asked, done, ticks, held = ["● All 214 tests pass."], "", "", 0, 0, ""
    sys.stdout.write("\x1b[?2004h")
    tty.setraw(0, termios.TCSANOW)
    prompt(said, typed)
    while True:
        if select.select([0], [], [], 0.1)[0]:
            data = os.read(0, 65536).decode(errors="replace")
            log("key", data)
            rest, held = held + data, ""
            if asked:
                said, asked = [*said, f"● The menu took {data[:1]!r}."], ""
            else:
                cut = re.search(r"\x1b(\[(2(0[01]?)?)?)?$", rest)             # a read can end inside the mark of a paste: the rest comes with the next
                if cut:
                    rest, held = rest[:cut.start()], cut[0]
                for ch in re.sub(r"\x1b\[20[01]~", "", rest):
                    if ch == "\r":
                        log("sent", typed)
                        said, typed = [*said, "● " + typed], ""
                    elif ch.isprintable():
                        typed += ch
            prompt(said, typed)
        elif asked:
            ticks += 1
            menu(said, asked, ticks)
        todo = (D / "do").read_text().splitlines() if (D / "do").exists() else []
        if len(todo) > done:
            command, done = todo[done].removeprefix("ask "), done + 1
            if command == "odd":
                draw(said, [RULE, "❯ ", RULE, "  ⏵⏵ auto mode on (shift+tab to cycle)", "  Choose a mode", "  Yes", "  No"])
                continue
            draw(said, ["✻ Running… (2s · esc to interrupt)"])
            decision = hook(command)
            if decision:
                log("decision", decision)
                said.append(f"● {command}: {decision}")
                prompt(said, typed)
            else:
                log("menu", command)
                asked = command
                menu(said, command)


main()
