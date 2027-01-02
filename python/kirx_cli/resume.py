import os
import shlex
import shutil
import sys
import time

import kittymux_journal
import kittymux_layout
import kittymux_place
import kittymux_resume
import kittymux_switches

from .common import c


RESUME_ALL_S = 120          # "resume all" answers every other waiting prompt for this long


def _resume_all_file() -> str:
    return os.path.join(kittymux_layout.state_dir(), "resume-all-until")


def _resume_all_active(now: float | None = None) -> bool:
    try:
        with open(_resume_all_file(), encoding="utf-8") as f:
            return float(f.read().strip() or 0) > (now if now is not None else time.time())
    except (OSError, ValueError):
        return False


def _auto_resume() -> bool:
    """Resume without asking: the `resume-auto` switch (KITTYMUX_RESUME=auto or the file `resume-auto`), or a recent `a` (resume all) answer."""
    return kittymux_switches.enabled("resume-auto", kittymux_layout.state_dir()) or _resume_all_active()


def resume_summary(info: dict, records: dict | None = None, now: float | None = None) -> list[str]:
    """The lines the prompt shows: what it would resume and what we know about that conversation (from the journal)."""
    now = now if now is not None else time.time()
    records = records if records is not None else kittymux_journal.load(kittymux_layout.state_dir())
    rec = records.get(f"{info['agent']}:{info['sid']}") if info["sid"] else None
    cwd = os.getcwd().replace(os.path.expanduser("~"), "~")
    sid = info["sid"]
    what = (f"session {sid if len(sid) <= 24 and not kittymux_resume._UUID.fullmatch(sid) else sid[:8]}" if sid else "the latest session in this directory")
    lines = [f"{info['agent']} was running here — resume {what}?", f"  {cwd}"]
    if rec:
        bits = [f"last active {kittymux_journal.human_span(now - rec.get('last', now))} ago"]
        if rec.get("turns"):
            bits.append(f"{rec['turns']} run{'s' if rec['turns'] != 1 else ''} finished")
        if rec.get("work_s"):
            bits.append(f"{kittymux_journal.human_span(rec['work_s'])} of work")
        if rec.get("tab"):
            bits.append(f"tab “{rec['tab'][:30]}”")
        lines.append("  " + " · ".join(bits))
        kept = kittymux_journal.recoverable([dict(rec, running=False)])
        if kept and kept[0]["left_out"] and kept[0]["argv"] == info.get("orig"):
            lines.append("  " + kittymux_journal.start_note(kept[0]))
    return lines


def resume_prompt(argv: list[str]) -> int:
    """`kirx resume-prompt --info JSON` — what a restored agent window runs instead of the agent. Asks once, then REPLACES itself with the answer
    (exec), so the agent is the window's foreground process exactly as if it had been started directly. Enter/r resume · n new conversation · s shell ·
    a resume this and every other waiting prompt · i show the commands."""
    if len(argv) == 2 and argv[0] == "--note":                       # a conversation kirX must not start by itself (history.start_again)
        print("kirX: " + kittymux_place.clean(argv[1]), file=sys.stderr)
        shell = os.environ.get("SHELL") or "/bin/sh"
        os.execvp(shell, [shell])
    info = None
    if len(argv) == 2 and argv[0] == "--info":
        info = kittymux_resume.parse_info(argv[1])
    shell = [os.environ.get("SHELL") or "/bin/sh"]
    if info is None:
        print("kirX: this restored window has a resume record I do not understand — opening a shell instead.", file=sys.stderr)
        os.execvp(shell[0], shell)
    choice = "resume" if _auto_resume() else None
    tty = None
    if choice is None:
        try:
            tty = os.open("/dev/tty", os.O_RDWR)
        except OSError:
            choice = "new"                      # nobody to ask: the original command is the harmless one
    if choice is None:
        choice = _ask_on_tty(tty, info)
        os.close(tty)
    if choice == "all":
        try:
            os.makedirs(kittymux_layout.state_dir(), mode=0o700, exist_ok=True)
            with open(_resume_all_file(), "w", encoding="utf-8") as f:
                f.write(str(time.time() + RESUME_ALL_S))
        except OSError:
            pass
        choice = "resume"
    target = {"resume": info["resume"], "new": info["orig"], "shell": shell}[choice]
    if shutil.which(target[0]) is None:
        print(f"kirX: {target[0]} is not on PATH — opening a shell instead.", file=sys.stderr)
        target = shell
    os.execvp(target[0], target)
    return 1


def _ask_on_tty(fd: int, info: dict) -> str:
    import select
    import termios
    import tty as ttymod
    old = termios.tcgetattr(fd)
    out = lambda text: os.write(fd, text.encode())
    # An unnamed tab would otherwise be called "python" (this very process) while it waits. The title is cleared again before the agent takes over:
    # kitty keeps the last title a program set, and an agent that never sets one must not wear "resume?" for the rest of its life.
    out(f"\x1b]2;↻ {kittymux_place.clean(str(info['agent']))} — resume?\x07")
    for line in resume_summary(info):
        out(c("1", line) + "\r\n" if line.startswith(info["agent"]) else c("2", line) + "\r\n")
    out("  " + c("1", "Enter") + " resume   " + c("1", "n") + " new conversation   " + c("1", "s") + " shell   " + c("1", "a") + " resume all   " + c("1", "i") + " commands\r\n")
    choice = None
    try:
        ttymod.setcbreak(fd)
        while choice is None:
            ready, _, _ = select.select([fd], [], [], 0.5)
            if not ready:
                if _resume_all_active():                # another window's prompt was answered with "a"
                    choice = "resume"
                continue
            data = os.read(fd, 32)
            if not data:
                choice = "new"
                break
            if ready and data == b"\x1b":                # a lone ESC; a sequence arrives in one read together
                more, _, _ = select.select([fd], [], [], 0.05)
                if more:
                    data += os.read(fd, 32)
            action = kittymux_resume.prompt_choice(data)
            if action == "info":
                out("  new:     " + shlex.join(info["orig"]) + "\r\n  resume:  " + shlex.join(info["resume"]) + "\r\n")
            elif action:
                choice = action
    finally:
        termios.tcsetattr(fd, termios.TCSADRAIN, old)
        out("\x1b]2;\x07")                          # an empty title: back to the process's own
    return choice
