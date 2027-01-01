#!/usr/bin/python3
"""Raw, deliberately slow test composer. Log exactly what came through the PTY."""
import os
from pathlib import Path
import select
import sys
import time
import tty

agent = Path(sys.argv[0]).name
mode = Path(sys.argv[1])
tty.setraw(0)


def draw(state, draft=""):
    busy = state == "busy"
    lines = ["esc to interrupt"] if busy else []
    if state == "question":
        lines.append("Do you want to proceed?")
    if agent == "claude":
        lines.append("────────────")
        if state == "multiline":
            lines.append("❯\u00a0unfinished")
        mark = "  ❯ " if state == "multiline" else "❯\u00a0"
        tail = ["────────────", "  ⏵⏵ auto mode on (shift+tab to cycle)"]
        value = draft
    else:
        mark = "› "
        tail = ["", "  offline default · /work"]
        style = "" if state == "draft" else "\033[2m"
        value = draft or style + "Ask Codex to do anything\033[0m"
    pos = f"\033[{len(lines)+1};{len(mark)+len(draft)+1}H"
    text = "\r\n".join([*lines, mark + value, *tail])
    os.write(1, ("\033[?2004h\033[2J\033[H" + text + pos).encode())


previous = ""
buf = b""
while True:
    state = mode.read_text().strip()
    if not state:
        continue
    if state != previous:
        previous, buf = state, b""
        draw(state)
        mode.with_suffix(".ready").write_text(state)
    if state == "unread":
        if mode.with_suffix(".exit").exists():
            break
        time.sleep(.02)
        continue
    if not select.select([0], [], [], .02)[0]:
        continue
    data = os.read(0, 65536)
    if not data:
        break
    with mode.with_suffix(".received").open("ab") as log:
        log.write(data)
    buf += data
    if state == "read":
        break
    delay = float(state.split(":")[1]) if state.startswith("slow:") else 0
    if b"\r" in buf:
        if state == "submitted":
            break
        time.sleep(delay)
        draw("busy")
        buf = b""
    elif b"\033[200~" not in buf or b"\033[201~" in buf:
        time.sleep(delay)
        draft = buf.replace(b"\033[200~", b"").replace(b"\033[201~", b"").decode()
        if state != "silent":
            draw("question" if state == "ask" else state, "[Pasted text]" if state == "fold" else draft)
        if state == "echo":
            break
