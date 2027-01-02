#!/usr/bin/python3
"""Fake Claude or Codex: a composer whose mode is a file. Logs the exact bytes that came through the PTY."""
import os
from pathlib import Path
import select
import sys
import tty

claude = Path(sys.argv[0]).name == "claude"
mode = Path(sys.argv[1])
FOOT = {"plan": "⏸ plan mode on (shift+tab to cycle)", "bypass": "⏵⏵ bypass permissions on (shift+tab to cycle)",
        "busy": "esc to interrupt"}
tty.setraw(0)
state, draft = "", ""


def draw():
    os.write(1, (f"\033[?2004{'l' if state == 'keys' else 'h'}\033[2J\033[H").encode())
    lines = ["● Hello"]
    if state == "busy":
        lines.append("✻ Undulating… (2s · ↓ 1k tokens · esc to interrupt)")
    if state == "question":
        lines += ["─" * 20, " Bash command", "   rm -rf build", " Do you want to proceed?", " ❯ 1. Yes", "   2. No", "",
                  " Esc to cancel · Tab to amend"]
    elif state == "menu":       # a question kirX has never seen
        lines += ["─" * 20, " Pick a layout for the page", " ❯ 1. Grid", "   2. List"]
    elif state == "under":      # the same, under the prompt it left on screen
        lines += ["─" * 20, "❯ " + draft, "─" * 20, "  Which approach should I use?", "  1. Keep it", "  2. Replace it"]
    elif claude:
        lines += ["─" * 20, "❯ " + draft, "─" * 20, "  synthetic-model · 42% context · main*", "  " + FOOT.get(state, "? for shortcuts")]
    else:
        lines += ["", "› " + (draft or "\033[2mAsk Codex to do anything\033[0m"), "", "  offline default · /work"]
    os.write(1, "\r\n".join(lines).encode())


while True:
    now = mode.read_text().strip()
    if now == "exit":
        break
    if now and now != state:
        state = now
        draw()
        mode.with_suffix(".ready").write_text(state)
    if select.select([0], [], [], .02)[0]:
        data = os.read(0, 65536)
        with mode.with_suffix(".received").open("ab") as log:
            log.write(data)
        draft += data.replace(b"\033[200~", b"").replace(b"\033[201~", b"").decode()
        draw()
