# kittymux scan — the in-kitty side of agent status: scanner, spinner clock, notifier.
#
# Runs inside the kitty process. Twice a second (2 s when no pane runs an agent) it looks at
# every window whose foreground process is a known agent CLI, reads the bottom of its visible
# screen, combines that with hook status from panes-<pid>.json, and stores the verdict from
# kittymux_state.resolve() in scan-<pid>.json. The sidebar, the card and the jump queue all read
# that verdict (kittymux_agents.merge_scan), so they can never disagree. The same pass publishes
# agents.json (kittymux_agentsnap): one file for every running kitty, rewritten only when a visible
# field changed.
#
# Lifecycle — the part that is easy to get wrong in a long-lived process:
#   * All runtime state lives in `_RT`, parked in sys.modules, so re-executing / reloading this
#     file (every config reload does) NEVER forgets a timer id. ensure_started() is idempotent:
#     it re-uses a live timer instead of stacking another.
#   * Timers are removed the moment their job is gone (spinner: nothing working; scanner: kitty
#     has no windows). Nothing here grows without bound: verdicts for closed windows are dropped
#     each scan, the notify map is pruned, and files are rewritten only when something changed
#     (plus a 3 s heartbeat so consumers can tell the scanner is alive).
#   * Everything is wrapped: an exception here must never reach kitty's event loop.
#
# Privacy: only a matched marker and one short line (the prompt's question / the limit notice,
# control characters stripped, <= 100 chars) are stored, in a 0600 file inside the 0700 state dir.

from collections import deque
import json
import os
import re
import shutil
import subprocess
import sys
import time
import types

_RT = sys.modules.setdefault("_kittymux_scan_rt", types.SimpleNamespace(
    scan_timer=None, interval=0.0,
    book={},                      # wid -> private resolver bookkeeping (kittymux_state.resolve)
    verdicts={},                  # wid -> {state, reason, ts_state, ts_scan}
    last_sig="", last_write=0.0,
    notified={},                  # wid -> monotonic time of last notification
    panes=(0.0, {}),              # (mtime, parsed panes-<pid>.json)
))

SCAN_FAST, SCAN_REST, SCAN_IDLE = 0.5, 1.0, 2.0      # an agent at work, agents that all stand still, no agent
HEARTBEAT = 3.0
ACCOUNT_KEEP = 60.0           # an agent's account does not change while it runs; a reused process group must not keep a label for long
AGE_REFRESH = 20.0            # tabs that show "waiting 5m" / "done 2m" are redrawn this often, so the minutes tick (a working tab already redraws with its spinner)
NOTIFY_EVERY = 10.0
PROMPT_SETTLE = 1.0           # a password/yes-no prompt is announced once it has STAYED this long: a prompt answered at once is not news
NOTIFY_DONE_MIN = 15.0        # a completion the AGENT announced (hook / its own notification) pops up after this much work: a quick reply is not news
NOTIFY_DONE_LOW_MIN = 60.0    # …one inferred from the screen alone only after this much (it is shown in the inbox and the bar either way)
DONE_SETTLE = 5.0             # ...and only once it has STAYED finished this long: a screen that blinks (a repaint, a popup,
                              # a status line that changes wording) is not a completion
_PRIVATE = ("marker", "marker_ts", "seen_working", "unseen", "ack_ts", "work_ts", "handled_wait_ts",
            "hook_turn", "hook_turn_ts", "completed", "unseen_cause", "why", "done_source", "agent_done_ts")
CHILDREN_MAX = 64             # cap on simultaneously tracked background Popen handles (drained every scan tick)


def track_child(proc):
    """Register a subprocess.Popen started inside kitty so scan_all() reaps it non-blockingly. Never waits."""
    if proc is None:
        return proc
    try:
        reap_children()
        if callable(getattr(proc, "poll", None)):
            children = vars(_RT).setdefault("children", [])
            children.append(proc)
            if len(children) > CHILDREN_MAX:
                del children[:-CHILDREN_MAX]
    except Exception:
        _debug()
    return proc


def reap_children() -> int:
    """Poll every tracked child process without blocking; drop any that exited. Returns count still running."""
    children = vars(_RT).get("children")
    if children:
        alive = []
        for proc in children:
            try:
                if proc.poll() is None:
                    alive.append(proc)
            except Exception:
                pass
        children[:] = alive
    changes = vars(_RT).get("changes")
    if isinstance(changes, dict) and changes.get("procs"):
        changes["procs"][:] = [p for p in changes["procs"] if getattr(p, "poll", lambda: 0)() is None]
    return len(children) if children else 0

_helper_dirs_done = False


def _ensure_path() -> None:
    global _helper_dirs_done
    if _helper_dirs_done:
        return
    import kittymux_reload
    if not hasattr(kittymux_reload, "prefer_own"):   # an older copy a running kitty kept (tab_bar.py: test_reload)
        import importlib
        kittymux_reload = importlib.reload(kittymux_reload)
    kittymux_reload.prefer_own(globals().get("__file__"))
    _helper_dirs_done = True


def state_dir() -> str:
    return os.environ.get("KITTYMUX_STATE") or os.path.join(
        os.environ.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kittymux")


def scan_path() -> str:
    return os.path.join(state_dir(), f"scan-{os.getpid()}.json")


def _panes_path() -> str:
    return os.path.join(state_dir(), f"panes-{os.getpid()}.json")


def _debug() -> None:
    """KITTYMUX_DEBUG=1: record the traceback of an exception that would otherwise be swallowed
    (nothing here may ever raise into kitty's event loop, so failures are silent by default)."""
    if not os.environ.get("KITTYMUX_DEBUG"):
        return
    try:
        import traceback
        _ensure_path()
        import kittymux_bounded
        os.makedirs(state_dir(), mode=0o700, exist_ok=True)
        kittymux_bounded.append_capped(os.path.join(state_dir(), "scan-debug.log"), traceback.format_exc() + "\n")
    except Exception:
        pass


def _mods():
    _ensure_path()
    import kittymux_agents
    import kittymux_state
    return kittymux_agents, kittymux_state


# ── reading hook state ───────────────────────────────────────────────────────
def _panes() -> dict:
    """panes-<pid>.json (hook status, title activity), re-parsed only when it changes."""
    try:
        mtime = os.stat(_panes_path()).st_mtime
    except OSError:
        return _RT.panes[1]
    if mtime != _RT.panes[0]:
        try:
            with open(_panes_path(), encoding="utf-8") as f:
                _RT.panes = (mtime, json.load(f))
        except Exception:
            pass
    return _RT.panes[1]


# ── scanning ─────────────────────────────────────────────────────────────────
_CTRL = {c: " " for c in list(range(0, 32)) + [127] + list(range(0x80, 0xA0))}


# ── decision log (kittymux explain) ──────────────────────────────────────────
# Every state change and every notification decision (sent, or why it was not) is recorded: in memory (a bounded deque that survives config
# reloads in _RT) and appended to decisions-<pid>.jsonl (0600, rotated at DECISION_FILE_MAX). Events are rare — a state change, a
# notification — so this is a handful of tiny writes a minute at most, no per-tick work, nothing unbounded. A false "finished" can then be
# diagnosed after the fact instead of guessed at.
DECISION_KEEP = 300             # events kept in memory
DECISION_FILE_MAX = 192 * 1024  # rotate the file past this many bytes…
DECISION_FILE_KEEP = 400        # …keeping this many of the newest lines


def decisions_path() -> str:
    return os.path.join(state_dir(), f"decisions-{os.getpid()}.jsonl")


def _record(kind: str, wid: str, agent: str, **fields) -> None:
    """Remember one decision. Never raises."""
    try:
        import collections
        ev = {"t": round(time.time(), 1), "kind": kind, "w": wid, "agent": agent or "", **fields}
        vars(_RT).setdefault("decisions", collections.deque(maxlen=DECISION_KEEP)).append(ev)
        _append_decision(decisions_path(), json.dumps(ev, separators=(",", ":")) + "\n")
    except Exception:
        pass


def _append_decision(path: str, line: str) -> None:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    try:
        os.write(fd, line.encode("utf-8"))
        size = os.fstat(fd).st_size
    finally:
        os.close(fd)
    if size > DECISION_FILE_MAX:
        _rotate_decisions(path)


def _rotate_decisions(path: str) -> None:
    """Keep the newest DECISION_FILE_KEEP lines (atomic replace; a concurrent append lands in the old file at worst)."""
    with open(path, "rb") as f:
        lines = f.read().splitlines(keepends=True)[-DECISION_FILE_KEEP:]
    tmp = path + ".tmp"
    fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "wb") as f:
        f.writelines(lines)
    os.replace(tmp, path)


def _clean(text, limit: int = 100) -> str:
    return " ".join(str(text).translate(_CTRL).split())[:limit]


def _screen_cols(window) -> int:
    """The pane's width in cells (kitty's Screen.columns); 0 when unknown, and then a prompt is not bound."""
    try:
        cols = getattr(getattr(window, "screen", None), "columns", 0)
        return cols if isinstance(cols, int) and cols > 0 else 0
    except Exception:
        return 0


def _screen_text(window) -> str:
    """The pane's LIVE screen, whatever the scroll position. window.as_text() is the visual view: scrolled up, it is the
    old output you are reading, so a prompt vanished from the scan (measured in kitty 0.50, 2026-11-13). Screen's
    as_text_non_visual without history is the screen's own lines; an older kitty without it gets as_text()."""
    screen = getattr(window, "screen", None)
    reader = getattr(screen, "as_text_non_visual", None)
    if reader is not None:
        try:
            parts: list[str] = []
            reader(parts.append, False, False)
            return "".join(parts)
        except Exception:
            pass
    return window.as_text()


def agent_of(window):
    """Agent CLI in the pty's foreground process group (two cheap syscalls), else None."""
    agents, _ = _mods()
    fd = getattr(window.child, "child_fd", None)
    if fd is None:
        return None
    pgrp = os.tcgetpgrp(fd)
    if pgrp <= 0:
        return None
    with open(f"/proc/{pgrp}/cmdline", "rb") as f:
        args = [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a]
    window._kirx_tool = agents.tool_in([args])  # A job like git add -p need not set a title or change agent state.
    if "attach" in args and "rex" in args:
        import kittymux_psp
        uv = getattr(window, "user_vars", None) or {}
        return agents.agent_in(args, uv, kittymux_psp.read_window(window, time.monotonic()))
    return agents.agent_in(args)


def fg_job(window):
    """(argv, True) when a command other than the shell itself runs in the foreground of this window's pty, else ([], False).
    One tcgetpgrp compared with the shell's pid; /proc is read only when something really is running."""
    fd = getattr(window.child, "child_fd", None)
    if fd is None:
        return [], False
    pgrp = os.tcgetpgrp(fd)
    if pgrp <= 0 or pgrp == getattr(window.child, "pid", None):
        return [], False
    with open(f"/proc/{pgrp}/cmdline", "rb") as f:
        return [a.decode("utf-8", "replace") for a in f.read().split(b"\0") if a], True


def _prompts():
    _ensure_path()
    import kittymux_prompts
    return kittymux_prompts


def _prompt_features(now: float) -> frozenset:
    """Which prompt kinds are switched on, re-read at most every 2 s (flag files; one stat each)."""
    cached = vars(_RT).get("prompt_on")
    if cached and now - cached[0] < 2.0:
        return cached[1]
    try:
        _ensure_path()
        import kittymux_features
        names = frozenset(n for n in _prompts().FEATURES if kittymux_features.enabled(n, state_dir()))
    except Exception:
        names = frozenset()
    vars(_RT)["prompt_on"] = (now, names)
    return names


def scan_prompt(window, now: float) -> None:
    """A plain terminal waiting on you for a password or a yes/no (sudo, ssh, git, pacman…): announce it like an agent
    that needs you. Evidence is the last screen line plus the program leading the pty (kittymux_prompts); the matched line
    is never stored (the event text is fixed), and nothing typed is read. Never changes the tab's verdict. Never raises."""
    try:
        rt = vars(_RT)
        table, seen = rt.setdefault("prompt", {}), rt.setdefault("prompt_seen", set())
        wid = str(window.id)
        first = wid not in seen
        seen.add(wid)
        P = _prompts()
        rule, argv = None, []
        enabled = _prompt_features(now)
        if enabled:
            argv, job = fg_job(window)
            if job:
                rule = P.classify(argv, _screen_text(window), enabled)
        cur = table.get(wid)
        if rule is None:
            if cur:
                table.pop(wid, None)
                if cur.get("announced"):
                    _ack_window(wid, auto=True)    # it may have timed out by itself: no proof that you looked
                    rt.setdefault("unread", set()).discard(wid)
                _record("prompt", wid, cur["who"], rule=cur["rule"], outcome="cleared: the prompt is gone")
            return
        if not cur or cur["rule"] != rule.id:
            cur = table[wid] = {"rule": rule.id, "who": P.who(rule, argv), "since": now, "announced": bool(first)}
            if first:
                _record("prompt", wid, cur["who"], rule=rule.id, outcome="suppressed: first sight of this window (a scanner restart must not replay old prompts)")
        if not cur["announced"] and now - cur["since"] >= PROMPT_SETTLE:
            cur["announced"] = True
            outcome = _announce(window, rule.kind, cur["who"], "screen", f"{cur['who']} {rule.say}", origin="tool")
            _record("prompt", wid, cur["who"], rule=rule.id, outcome=outcome)
        unread = rt.get("unread")
        if getattr(window, "is_focused", False) and unread and wid in unread:
            unread.discard(wid)                    # you are looking at it
            _ack_window(wid, auto=_born_here(wid))
    except Exception:
        _debug()


def _wall() -> float:
    return time.time()


def _tz() -> float:
    return float(time.localtime().tm_gmtoff or 0)


LIMIT_SAME_S = 120.0          # two reset times this close are the same limit (a retry re-prints the message)
LIMIT_UNKNOWN_S = 600.0       # a limit message with NO time: one episode for this long


def _same_limit_episode(book: dict, reset, wall: float) -> bool:
    """Was this usage limit already announced? A retry re-prints the same message (limited → working → limited), and each flip used to be a new popup."""
    last = book.get("limit_announced")
    if not last:
        return False
    if reset is not None and last.get("reset") is not None:
        return abs(reset - last["reset"]) <= LIMIT_SAME_S
    return reset is None and last.get("reset") is None and wall - last.get("t", 0) < LIMIT_UNKNOWN_S


# The states that say a prompt is over: it was answered (the agent works again) or the turn ended. Not "idle": looking at a
# pane reads as idle, and focusing acknowledges by itself; a flicker must not settle a prompt that is still up.
SETTLES_PROMPT = ("working", "done", "error", "limited")
RETIRE_EVERY = 60.0


def _settle_prompts(wid: str, why: str) -> None:
    """The agent in this window stopped asking: its unread prompts leave the inbox's "needs you" (kittymux_inbox.settle)."""
    try:
        n = _submit_inbox(lambda: _inbox().settle(state_dir(), time.time(), window=wid, pid=os.getpid(), wait=False))
        if n:                                      # the unread marker stays: a done or error of this window may still be unread
            _record("inbox", wid, "", outcome=f"settled {n} prompt(s): {why}")
    except Exception:
        _debug()


def _retire_gone(now: float) -> None:
    """At most once a minute: unread events from kitties that no longer run are read (kittymux_inbox.retire_gone)."""
    if now - vars(_RT).get("last_retire", 0.0) < RETIRE_EVERY:
        return
    _RT.last_retire = now
    try:
        _inbox().retire_gone(state_dir(), time.time(), alive=lambda pid: os.path.exists(f"/proc/{int(pid)}"))
    except Exception:
        _debug()


def scan_window(window, now: float) -> bool:
    """Re-resolve one window. True when its verdict or foreground tool needs a redraw."""
    agents, st = _mods()
    try:
        previous_tool = getattr(window, "_kirx_tool", None)
        agent = agent_of(window)
    except Exception:
        return False                               # we could not tell (the tty went away mid-read): keep the last verdict
    wid = str(window.id)
    prev = _RT.verdicts.get(wid) or {}
    tool_changed = previous_tool != getattr(window, "_kirx_tool", None)
    if (tool_changed or agent != prev.get("agent")) and (drop := getattr(_RT, "drop_foreground", None)):
        drop(getattr(window, "tab_id", None), None)  # A focus callback can beat the periodic scan and cache the shell.
    if agent is None:
        try:
            import kittymux_psp
            kittymux_psp.mark_stale(window)            # what kitty still holds here is left over from an agent that is gone
        except Exception:
            pass
        if prev.get("state"):
            _RT.verdicts[wid] = {"state": "", "reason": "", "ts_state": now, "ts_scan": now}
            _RT.book.pop(wid, None)
            if prev.get("state") == "waiting":
                _settle_prompts(wid, "the agent exited")
            return True
        _RT.verdicts.pop(wid, None)
        return tool_changed

    marker, line, text = "", "", ""
    if agent in st.SCREEN_AGENTS:
        try:
            text = _screen_text(window)
            marker, line = st.classify_screen(text)
        except Exception:
            marker, line, text = "", "", ""
    screen_prompt = st.request_text(text) if marker == "waiting" else ""   # the whole request on screen, before a report is folded in
    screen_cols = _screen_cols(window) if screen_prompt else 0               # and the width it was drawn at: a resize redraws it
    screen_rows, screen_jump = st.request_card(text) if screen_prompt else ([], "")   # what its card shows, from that same read,
    screen_words = "\n".join(screen_rows) if any(row.strip() for row in screen_rows) else ""   # and why it cannot (Jump-only)
    screen_marker = marker                         # what the screen itself showed, before a report is folded in
    entry = dict(_panes().get(wid) or {})
    book = _RT.book.setdefault(wid, {})
    view = {**entry, **book}
    focused = bool(getattr(window, "is_focused", False))
    # What the agent itself reported (OSC 7501: kitty's own records on 0.50+ first, else bin/mux-pty's user variable): the
    # strongest evidence, folded in like a hook.
    try:
        import kittymux_psp
        rec = kittymux_psp.read_window(window, now)
        marker, line = kittymux_psp.apply_to_view(rec, view, marker, line)
    except Exception:
        pass
    if view.get("status") != "error":                          # an error is not a completion; a stale done time must not turn it into one
        adt = view.get("agent_done_ts")
        if adt and adt > float(view.get("ts_status") or 0):
            view["status"], view["ts_status"] = "done", adt    # the agent's own "finished" notification counts like its Stop hook
    new = st.resolve(view, agent, marker, now, focused)
    wall = _wall()
    reset_at = book.get("limit_reset")
    if marker == "limited":
        found, relative, hint = st.limit_hint(text, wall, _tz())
        if found is not None:
            if relative:                                           # "resets in 2h": its epoch moves with the clock, so take it once per MESSAGE
                if book.get("limit_hint") != hint:
                    reset_at, book["limit_reset"], book["limit_hint"] = found, found, hint
            elif reset_at is None or abs(found - reset_at) > LIMIT_SAME_S:
                reset_at = book["limit_reset"] = found             # a new episode, or the first time its end is known
                book.pop("limit_hint", None)
    if new == "limited" and reset_at is not None and wall >= reset_at:
        new = "idle"                                               # the limit has lifted: the message on screen is old news until a fresh one appears
        view["why"] = "its usage limit has reset; the old message is still on screen"
    if new != prev.get("state", "") or wid not in _journal_rt()["keys"]:
        _journal_note(window, new)
    for k in _PRIVATE:
        if k in view:
            book[k] = view[k]
        else:
            book.pop(k, None)
    reason = _clean(line) if marker in ("waiting", "limited", "error") else ""
    old_state = prev.get("state", "")
    changed = new != old_state or reason != prev.get("reason", "") or agent != prev.get("agent", agent)
    why = view.get("why", "")
    _RT.verdicts[wid] = {"state": new, "reason": reason, "agent": agent, "why": why,
                         "ts_state": now if changed else prev.get("ts_state", now), "ts_scan": now}
    if new == "working" and not _private():
        # what it is doing (plan 016 §2); not a change of state: the clock keeps running. Read only from a screen that shows
        # its busy line; a screen that does not (a repaint gap, or a quiet screen under an OSC 7501 `working` report) keeps
        # the last one instead of flickering back to "Working"
        if screen_marker == "working" and text:
            doing = st.activity(text)
        else:
            doing = prev.get("activity", "") if prev.get("state") == "working" else ""
        if doing:
            _RT.verdicts[wid]["activity"] = doing
    # a new or dropped activity (a new step, private mode switched on, the screen says nothing more) is rewritten and
    # redrawn on this tick, without restarting the state's clock
    stepped = (prev.get("activity") or "") != (_RT.verdicts[wid].get("activity") or "")
    if reset_at is not None and (marker == "limited" or new == "limited"):
        _RT.verdicts[wid]["reset_at"] = int(reset_at)
    if new != old_state:
        _record("state", wid, agent, frm=old_state, to=new, why=why)
        if old_state == "waiting" and new in SETTLES_PROMPT:
            _settle_prompts(wid, f"it moved on ({new})")
        if new == "working" and old_state in ("idle", "done", "error"):
            _checkpoint(window, "start", now)
        elif old_state == "working" and new in ("waiting", "limited", "error", "done", "idle"):
            _checkpoint(window, "finish", now)
    if new == "working" and old_state != "working":
        book["work_ts"] = now                      # when this run of work began (completion threshold)
    if changed and old_state and new in agents.NEEDS_YOU and old_state not in agents.NEEDS_YOU:
        text = entry.get("msg") or reason
        if new == "limited":
            kind = "limit"
        else:
            kind = _inbox().classify_text("", text)[0]
            kind = kind if kind in ("permission", "question") else "permission"
        reset = reset_at if kind == "limit" else None
        source = "hook" if "hook" in why or "OSC 7501" in why else "screen"     # a report is the agent's own word, like a hook
        if kind == "limit" and _same_limit_episode(book, reset, wall):
            outcome = "suppressed: the same usage-limit episode was already announced"
        else:
            # a binding and its card come from ONE screen read: a hook's message may still describe an earlier request, so a bound
            # card says what the screen said; with no words from that read the event goes unbound (Jump-only)
            bound = kind == "permission" and bool(screen_prompt and screen_cols and screen_words)
            outcome = _announce(window, kind, agent, source, screen_words if bound else text, confidence="high" if source == "hook" else "low",
                                reset_at=reset, prompt=screen_prompt if bound else "", prompt_cols=screen_cols if bound else 0,
                                prompt_jump=screen_jump if bound else "")
            if kind == "limit":
                book["limit_announced"] = {"reset": reset, "t": wall}
        _record("notify", wid, agent, state=new, source=source, outcome=outcome)
        _record("attention", wid, agent, outcome=_alert(window))
    elif changed and not old_state and new in agents.NEEDS_YOU:
        _record("notify", wid, agent, state=new, outcome="suppressed: first sight of this window (a scanner restart must not replay old events)")
    if new == "error":
        # One announcement per report. A second, different message is a new report. Blinking away
        # (waiting, limited) and back to the same message is not.
        announced = book.get("error_report")
        if not old_state:
            book["error_report"] = reason
            _record("notify", wid, agent, state="error", outcome="suppressed: first sight of this window (a scanner restart must not replay old events)")
        elif reason != announced:
            outcome = _announce(window, "error", agent, "agent", reason, confidence="high", tag="psp")
            book["error_report"] = reason
            _record("notify", wid, agent, state="error", source="agent", outcome=outcome)
    if new == "done":
        if old_state and old_state != "done":
            # first sight of a window (no previous verdict) never notifies: after a scanner restart every
            # old unseen completion would fire at once
            book["done_since"] = now
            book["done_worked"] = (now - book["work_ts"]) if book.get("work_ts") else None
            book["done_conf"] = "high" if view.get("done_source") == "agent" else "low"
        since = book.get("done_since")
        if since is not None and now - since >= DONE_SETTLE:
            book.pop("done_since", None)           # settled: decide once
            worked = book.pop("done_worked", None)
            conf = book.pop("done_conf", "low")
            outcome = _announce(window, "done", agent, "agent" if conf == "high" else "screen", "", confidence=conf, worked=worked)
            _record("notify", wid, agent, state="done", worked=None if worked is None else round(worked), confidence=conf, outcome=outcome)
    else:
        book.pop("done_since", None)               # it blinked back to work: that was no completion
        book.pop("done_worked", None)
        book.pop("done_conf", None)
    unread = vars(_RT).get("unread")
    if focused and unread and wid in unread:       # you are looking at it: whatever it reported is seen
        unread.discard(wid)
        _ack_window(wid, auto=_born_here(wid))
    return changed or stepped


def _tab_manager(window):
    try:
        tab = window.tabref()
        return tab.tab_manager_ref() if tab is not None else None
    except Exception:
        return None


def refresh_bar(tm) -> None:
    """Redraw a TabManager's bar NOW: re-run the draw, flag the tab bar dirty, then flag the OS
    window itself and wake kitty's main loop. Without the last two, kitty updates the bar's cells
    but does not render until something else asks for a frame (cursor blink, output), so a
    spinner advanced ~1 frame per second on an idle window instead of 10."""
    tm.update_tab_bar_data()
    tm.mark_tab_bar_dirty()
    try:
        from kitty.fast_data_types import mark_os_window_dirty, wakeup_main_loop
        mark_os_window_dirty(tm.os_window_id)
        wakeup_main_loop()
    except Exception:
        pass


def _fraction(window):
    """OSC 9;4 as 0–1 when the program reported an amount, else None (unset or indeterminate)."""
    progress = getattr(window, "progress", None)
    if progress is None:
        return None
    if isinstance(progress, (int, float)) and not isinstance(progress, bool):
        number = float(progress)
        return round(number, 4) if 0 <= number <= 1 else None
    name = getattr(getattr(progress, "state", None), "name", "")
    if name not in ("set", "paused", "error"):
        return None
    try:
        pct = int(getattr(progress, "percent", 0) or 0)
    except (TypeError, ValueError):
        return None
    if pct < 0 or pct > 100:
        return None
    return round(pct / 100, 4)


def _env_var(pid, name: str) -> str:
    """One variable from a process's environment (/proc), or "". Only that value is read out; nothing else is kept."""
    try:
        with open(f"/proc/{int(pid)}/environ", "rb") as f:
            data = f.read(1 << 20)
    except (OSError, ValueError, TypeError):
        return ""
    key = name.encode() + b"="
    for item in data.split(b"\0"):
        if item.startswith(key):
            return item[len(key):].decode("utf-8", "replace")
    return ""


def _cwd(child) -> str:
    """The folder a pane is in: the foreground program's, else where the pane started. kitty's own `current_cwd` walks all of
    /proc to list the process group; its leader answers in two system calls, and this runs for every pane on every scan."""
    try:
        pgrp = os.tcgetpgrp(child.child_fd)
        if pgrp > 0:
            return os.readlink(f"/proc/{pgrp}/cwd").removesuffix(" (deleted)")
    except (OSError, AttributeError, TypeError):
        pass
    return getattr(child, "current_cwd", None) or getattr(child, "cwd", None) or ""


def _account(child, agent: str) -> str:
    """The account the agent in this pane runs under (kittymux_agentsnap.account_label): read from the foreground processes'
    own environment, so a pane started with CLAUDE_CONFIG_DIR=~/.claude_personal says "personal". The label is kept for
    ACCOUNT_KEEP seconds a process group: listing the group walks all of /proc, and that was most of what a scan cost. Never raises."""
    try:
        import kittymux_agentsnap
        var = kittymux_agentsnap._ACCOUNT_VARS.get(agent, ("", ""))[0]
        if not var or child is None:
            return ""
        try:
            pgrp = os.tcgetpgrp(child.child_fd)
        except (OSError, AttributeError, TypeError):
            pgrp = 0                                          # no terminal to ask: read it every time
        key, now = (pgrp, agent), time.monotonic()
        cache = vars(_RT).setdefault("accounts", {})
        if pgrp and key in cache and now - cache[key][0] < ACCOUNT_KEEP:
            return cache[key][1]
        label = ""
        for proc in list(getattr(child, "foreground_processes", None) or [])[:8]:
            value = _env_var(proc.get("pid"), var)
            if value:
                label = kittymux_agentsnap.account_label(agent, {var: value}, os.path.expanduser("~"))
                break
        if pgrp:
            import kittymux_bounded
            cache.pop(key, None)                              # newest last: cap_newest drops the oldest
            cache[key] = now, label
            kittymux_bounded.cap_newest(cache, 256)
        return label
    except Exception:
        return ""


def _agent_spec(window) -> dict | None:
    wid = getattr(window, "id", None)
    verdict = _RT.verdicts.get(str(wid)) or {}
    state = verdict.get("state") or ""
    agent = verdict.get("agent") or ""
    if not agent or state not in ("working", "waiting", "limited", "error", "done", "idle"):
        return None
    child = getattr(window, "child", None)
    cwd = _cwd(child) if child is not None else ""
    tab = None
    try:
        tab = window.tabref()
    except Exception:
        tab = None
    tab_title = getattr(tab, "title", "") or "" if tab is not None else ""
    session = (getattr(tab, "session_name", "") or "") if tab is not None else ""
    if not session:
        session = getattr(window, "session_name", "") or ""
    return {"window_id": wid, "agent": agent, "state": state, "title": getattr(window, "title", "") or "",
            "tab_title": tab_title, "cwd": cwd, "session": session, "account": _account(child, agent),
            "reason": "" if _private() else (verdict.get("reason") or ""),     # private mode: no screen text in agents.json/tabs.json either
            "progress": _fraction(window), "limit_reset": verdict.get("reset_at"), **_place_of(window)}


def _place_of(window) -> dict:
    """Which run of which agent this is and where it runs, for the one list of working agents (kittymux_working)."""
    import kittymux_pxbar
    import kittymux_working as working
    uv, feed = getattr(window, "user_vars", None) or {}, getattr(kittymux_pxbar._S, "rex_feed", None)
    return {"run": working.run_of(window.id), "block": uv.get(working.REX_BLOCK) or "", "machine": working.machine_of(uv, feed.hosts() if feed is not None else ())}


def _mutes() -> set:
    """mutes-<pid>.json, re-parsed only when its stat signature changes (missing file -> empty set without opening)."""
    _ensure_path()
    import kittymux_quiet
    sdir, pid = state_dir(), os.getpid()
    path = kittymux_quiet.mutes_path(sdir, pid)
    try:
        st = os.stat(path)
        sig = (path, st.st_ino, st.st_mtime_ns, st.st_size)
    except OSError:
        sig = (path, 0, 0, -1)
    cached = vars(_RT).get("mutes")
    if cached and cached[0] == sig:
        return cached[1]
    try:
        data = kittymux_quiet.load_mutes(sdir, pid, strict=True) if sig[3] >= 0 else set()
    except (OSError, ValueError):
        return cached[1] if cached and cached[0][0] == path else set()
    vars(_RT)["mutes"] = (sig, data)
    return data


def _publish_agents(boss, muted=None) -> None:
    """Replace this kitty's rows in the shared agents.json. Never raises, and skips locking/reading when this kitty
    has no agents and the published file is already empty or freshly maintained by another kitty."""
    try:
        _ensure_path()
        import kittymux_agentsnap
        if muted is None:
            muted = _mutes()
        specs = []
        for window in list(getattr(boss, "all_windows", None) or []):
            spec = _agent_spec(window)
            if spec is not None:
                spec["muted"] = str(spec.get("window_id")) in muted
                specs.append(spec)
        sdir, rt = state_dir(), vars(_RT)
        need_agents = True
        if not specs and rt.get("agents_had_rows") is False:
            path = kittymux_agentsnap.path_for(sdir)
            try:
                st = os.stat(path)
                sig = kittymux_agentsnap.file_signature(path, st)
            except OSError:
                sig = None
            if sig is not None and (sig == rt.get("agents_idle_sig") or time.time() - st.st_mtime < kittymux_agentsnap.STALE_S):
                need_agents = False
        if need_agents:
            if specs:
                kittymux_agentsnap.publish(sdir, os.getpid(), specs, time.time())
                rt["agents_had_rows"] = True
                rt["agents_idle_sig"] = None
            else:
                report = []
                kittymux_agentsnap.publish(sdir, os.getpid(), specs, time.time(), report=report)
                # A failed or contended publish must retry even if the old file is fresh.
                rt["agents_had_rows"] = False if report else None
                rt["agents_idle_sig"] = report[0][1] if report else None
        _publish_tabs(boss, muted, {spec["window_id"]: spec for spec in specs})
    except Exception:
        _debug()


def _os_window_geometry(osw, tm) -> dict:
    """Where this OS window's bar is, for a client that draws over it (kittymux_tabsnap.geometry_of): kitty's own viewport (framebuffer
    pixels), its logical size and scale, and the background opacity. {} when kitty cannot say."""
    try:
        from kitty.fast_data_types import get_options, get_os_window_size, viewport_for_window
        central, bar, vw, vh, cell_w, cell_h = viewport_for_window(osw)
        size = get_os_window_size(osw) or {}
        visible = bool(getattr(tm, "tab_bar_should_be_visible", False)) and not getattr(tm, "tab_bar_hidden", False)
        # `central` is the terminal. geometry_of drops a bar that does not push it aside.
        return {"vw": vw, "vh": vh, "width": size.get("width"), "height": size.get("height"),
                "bar": [int(bar.left), int(bar.top), int(bar.right), int(bar.bottom)] if visible else None,
                "central": [int(central.left), int(central.top), int(central.right), int(central.bottom)],
                "cell": [cell_w, cell_h],
                "opacity": float(getattr(get_options(), "background_opacity", 1.0))}
    except Exception:
        return {}


def layout_changed(boss) -> None:
    """A window was resized (pane-state's on_resize): publish tabs.json now, so a client drawn over the bar follows without waiting
    for the next scan. Cheap when nothing a client draws changed (the publish skips)."""
    try:
        _publish_agents(boss)
    except Exception:
        _debug()


def _publish_tabs(boss, muted, by_window) -> None:
    """This kitty's OS windows and tabs into the shared tabs.json (kittymux_tabsnap), for a client drawn outside kitty."""
    try:
        import kittymux_tabsnap
        import kittymux_target
        # Focus as the compositor sees it: 0 when no window of THIS kitty has it, so two kitties never both claim it (the boss's
        # active tab manager is only this process's last one). Unknown (an older kitty) falls back to that.
        try:
            from kitty.fast_data_types import current_focused_os_window_id
            focused_id = current_focused_os_window_id()
        except Exception:
            focused_id = None
        colors = {}
        try:
            import kittymux_theme
            from kitty.fast_data_types import get_options
            from kitty.utils import color_as_int
            o = get_options()
            colors = kittymux_theme.colors_from_options(o, color_as_int(o.background), color_as_int)
        except Exception:
            colors = {}
        specs = []
        for osw, tm in list((getattr(boss, "os_window_map", None) or {}).items()):
            tabs = []
            active_tab = getattr(tm, "active_tab", None)
            for tab in list(getattr(tm, "tabs", None) or []):
                lead = getattr(tab, "active_window", None)
                wins = []
                for w in list(tab):
                    spec = by_window.get(w.id, {})
                    child = getattr(w, "child", None)
                    cwd = spec["cwd"] if spec else _cwd(child)
                    uv = getattr(w, "user_vars", None) or {}
                    wins.append({"window_id": w.id, "active": w is lead, "cwd": cwd, "agent": spec.get("agent") or "",
                                 "state": spec.get("state") or "", "reason": spec.get("reason") or "",
                                 "progress": spec.get("progress"), "limit_reset": spec.get("limit_reset"),
                                 "muted": str(w.id) in muted, "kind": kittymux_target.window_kind(w),
                                 "kid": kittymux_target.ensure_kid(w), "title": getattr(w, "title", "") or "",
                                 "rex_block": str(uv.get("kittymux_rex_block") or ""),
                                 "rex_session": str(uv.get("kittymux_rex_session") or "")})
                tabs.append({"tab_id": tab.id, "title": getattr(tab, "name", "") or getattr(tab, "title", "") or "",
                             "active": tab is active_tab, "windows": wins})
            specs.append({"os_window_id": osw, "wm_class": getattr(tm, "wm_class", "") or "kitty", "focused": (osw == focused_id) if focused_id is not None else tm is getattr(boss, "active_tab_manager", None),
                          "session": "", "colors": colors, "tabs": tabs, "geometry": _os_window_geometry(osw, tm),
                          "title": getattr(getattr(tm, "active_window", None), "title", "") or ""})
        # Most scans change nothing a client draws: skip the file (its read, git lookups, compare) when this kitty's tabs are what
        # was published last, except once per AGE_REFRESH so a kitty that exited is still pruned from the shared file.
        key = repr(specs)
        rt = vars(_RT)
        now = time.monotonic()
        if key == rt.get("tabs_key") and now - rt.get("tabs_at", 0.0) < AGE_REFRESH:
            return
        if kittymux_tabsnap.publish(state_dir(), os.getpid(), specs, time.time()) is None:
            return                                      # another kitty is writing: try again next pass (nothing remembered)
        rt["tabs_key"], rt["tabs_at"] = key, now
    except Exception:
        _debug()


def ring_wanted(state: str, muted: bool, active: bool, on: bool = True) -> bool:
    """A pane's divider takes kitty's bell colour while its agent needs you, the pane is not the one you are in, and it is not muted."""
    return bool(on and state in ("waiting", "limited") and not muted and not active)


def _sync_rings(boss, live: set, muted=None) -> None:
    """The cmux-style ring, drawn by kitty: a window with `needs_attention` gets the bell colour on its border (on the dividers beside it,
    with kittymux's minimal borders). kitty sets that flag only on a bell and clears it when the window is focused; this sets it for a
    pane whose agent needs you, WITHOUT a bell (no urgency hint, no focus change), and clears only the marks it set itself, so a real
    bell's mark is never taken away. One pass per scan; a relayout only for a window that changed."""
    try:
        ours = vars(_RT).setdefault("rings", set())
        if not _RT.verdicts and not ours:
            return
        on = _switch("ring")
        if muted is None:
            muted = _mutes()
        active = getattr(boss, "active_window", None)
        for w in list(boss.all_windows):
            wid = str(w.id)
            state = (_RT.verdicts.get(wid) or {}).get("state") or ""
            want = ring_wanted(state, wid in muted, w is active, on)
            have = bool(getattr(w, "needs_attention", False))
            if want and not have:                            # mark it
                w.needs_attention = True
                ours.add(wid)
            elif not want and wid in ours:                   # our mark, no longer wanted: take it back (kitty may have already, on focus)
                ours.discard(wid)
                if not have:
                    continue
                w.needs_attention = False
            else:
                if not have:
                    ours.discard(wid)                        # focused since: kitty cleared our mark itself
                continue
            tab = w.tabref() if hasattr(w, "tabref") else None
            if tab is not None:
                tab.relayout_borders()
        ours &= live
    except Exception:
        _debug()


def scan_all(timer_id=None) -> None:
    if timer_id is not None and timer_id != _RT.scan_timer:
        return                                               # a tick of a timer that was removed in the same batch (see kittymux_timers): not ours any more
    try:
        from kitty.fast_data_types import get_boss
        boss = get_boss()
        reap_children()
        _drain_inbox()
        _socket_link()                                       # a flag check once it has run; retries until kitty is listening
        _maybe_autoreattach_rex()                            # a flag check once restored; retries if rex starts after kitty
        now = time.monotonic()
        live, bars, n_agents, busy, dirty = set(), {}, 0, False, False
        age_due = now - vars(_RT).get("age_refresh", 0.0) >= AGE_REFRESH
        for w in list(boss.all_windows):
            live.add(str(w.id))
            try:
                changed = scan_window(w, now)
                state = (_RT.verdicts.get(str(w.id)) or {}).get("state")
                if not state:
                    scan_prompt(w, now)
                dirty = dirty or changed
                if changed:
                    try:
                        tab = w.tabref()
                        update = getattr(w, "update_title_bar", None)
                        if update is not None:
                            update(is_active=bool(tab and tab.active_window is w))
                    except Exception:
                        pass
                if state:
                    n_agents += 1
                    busy = busy or state == "working"
                if changed or (age_due and state in ("waiting", "limited", "done")):
                    if (tm := _tab_manager(w)) is not None:
                        bars[id(tm)] = tm
            except Exception:
                _debug()
        for table in (vars(_RT).get("prompt", {}), _RT.notified, vars(_RT).get("alerted", {})):
            for wid in [k for k in table if k not in live]:
                table.pop(wid, None)
        if seen := vars(_RT).get("prompt_seen"):
            seen &= live
        for key in ("unread", "unread_here"):
            unread = vars(_RT).get(key)
            if unread:
                unread &= live              # the id must not outlive the window
        for wid in [k for k in _RT.verdicts if k not in live]:      # closed windows
            _RT.verdicts.pop(wid, None)
            _RT.book.pop(wid, None)
            dirty = True
        muted = _mutes()
        _sync_rings(boss, live, muted=muted)
        if age_due:
            vars(_RT)["age_refresh"] = now
            _prune_mutes(live, muted=muted)
        _maybe_autosave(now, live)
        _journal_tick(boss, live, time.time())
        import kittymux_awake
        bars.update(kittymux_awake.tick(boss, _RT.verdicts, now))
        import kittymux_pxbar
        bars.update({id(tm): tm for osw in kittymux_pxbar.changed_rex_windows() if (tm := boss.os_window_map.get(osw)) is not None})
        _flush(now, force=bool(bars), dirty=dirty)            # first: the bar reads its verdicts from this file (merge_scan)
        for tm in bars.values():
            try:
                refresh_bar(tm)
            except Exception:
                pass
        _publish_agents(boss, muted=muted)
        _retire_gone(now)
        _retime(SCAN_FAST if busy else SCAN_REST if n_agents else SCAN_IDLE)
    except Exception:
        _debug()
        _let_sleep()


def _prune_mutes(live, muted=None) -> None:
    """A closed window's mute goes with it (kittymux_quiet.prune_mutes): the file never outgrows the windows."""
    try:
        if muted is None:
            muted = _mutes()
        if not muted:
            return
        _ensure_path()
        import kittymux_quiet
        kittymux_quiet.prune_mutes(state_dir(), os.getpid(), live)
    except Exception:
        _debug()


def poke(window) -> None:
    """Resolve focus and hook changes immediately, before the next scan tick."""
    try:
        now = time.monotonic()
        if scan_window(window, now):
            _flush(now, force=True)                            # first: the bar reads its verdicts from this file (merge_scan)
            tm = _tab_manager(window)
            if tm is not None:
                refresh_bar(tm)
            from kitty.fast_data_types import get_boss
        boss = get_boss()
        if boss is not None:
            _publish_agents(boss)
    except Exception:
        pass


# ── persistence ──────────────────────────────────────────────────────────────
def _flush(now: float, force: bool = False, dirty: bool = True) -> None:
    """Write scan-<pid>.json when the verdicts changed (or every HEARTBEAT seconds, so readers
    can see the scanner is alive). The heartbeat field itself is not part of the change test. `dirty=False` (no window's verdict
    changed this tick) skips even serialising the verdicts to compare them — that was the bulk of an idle tick.
    When no agents are running (`verdicts == {}` and already written), refresh mtime via `os.utime` instead of
    rewriting a temp file so mtime-based liveness readers (`doctor`, `soak_kitty`, `smoke_timers`) stay green with zero disk I/O."""
    if not force and not dirty and now - _RT.last_write < HEARTBEAT:
        return
    if not force and not dirty and not _RT.verdicts and _RT.last_sig == "{}" and _RT.last_write > 0.0:
        try:
            os.utime(scan_path(), None)
            _RT.last_write = now
            return
        except OSError:
            pass                       # file was removed: fall through and recreate it
    sig = json.dumps({w: {k: v for k, v in e.items() if k != "ts_scan"} for w, e in _RT.verdicts.items()},
                     sort_keys=True)
    if not force and sig == _RT.last_sig and now - _RT.last_write < HEARTBEAT:
        return
    path = scan_path()
    tmp = path + ".tmp"
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        os.fchmod(fd, 0o600)                       # the verdicts hold screen words (reason, activity); a leftover .tmp keeps its old mode
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(_RT.verdicts, f)
        os.replace(tmp, path)
        _RT.last_sig, _RT.last_write = sig, now
    except Exception:
        pass


# ── spinner clock ────────────────────────────────────────────────────────────
def _timers():
    _ensure_path()
    import kittymux_timers
    return kittymux_timers


# ── autosave: the last state of things ───────────────────────────────────────
# So a crash, a reboot or "I closed kitty" never loses the layout or the agents' conversations: when the set of windows changes (and has been stable for
# AUTOSAVE_SETTLE), and at least every AUTOSAVE_PERIOD, `kittymux sessions autosave` saves this kitty with kitty's own save_as_session and rewrites agent
# windows to `--resume <id>`. It is a detached subprocess (a couple of times an hour at most); the scanner only compares a tuple of window ids per tick.
# Restore with `kittymux sessions restore last`. Off: the `autosave` switch.
AUTOSAVE_SETTLE = 20.0
AUTOSAVE_MIN_GAP = 60.0
AUTOSAVE_PERIOD = 900.0


def _switch(name: str) -> bool:
    """One switch of the catalog (kittymux_switches): environment, then flag file, then default. Never raises: a switch that cannot be read keeps its default."""
    try:
        _ensure_path()
        import kittymux_switches
        return kittymux_switches.enabled(name, state_dir())
    except Exception:
        try:
            import kittymux_switches
            return kittymux_switches.get(name).default
        except Exception:
            return False


def _autosave_enabled() -> bool:
    return _switch("autosave")


def _quit_capture(boss, window, data) -> None:
    """Capture before teardown; the detached writer never needs the closing socket."""
    if not data.get("confirmed") or not _autosave_enabled() or os.environ.get("KITTYMUX_PANEL") == "1":
        return
    if getattr(_RT, "exit_captured", False) or not callable(getattr(boss, "serialize_state_as_session", None)):
        return
    originals = []
    outcome = "exit capture failed"
    try:
        import tempfile
        from kitty.session import default_save_as_session_opts
        _, R = _journal_mod()
        agents = _journal_agents(R)
        for w in list(boss.all_windows):
            original = dict(w.user_vars)
            originals.append((w, original))
            for key in ("kittymux_agent", "kittymux_resume", "kittymux_sid"):
                w.user_vars.pop(key, None)
            fg = [{"pid": p.get("pid"), "cmdline": p.get("cmdline") or []}
                  for p in getattr(w.child, "foreground_processes", [])]
            ident = R.identify(agents, fg, os.environ.get("KITTYMUX_CLAUDE_HOME") or os.path.expanduser("~/.claude"))
            if ident and ident.get("sid"):
                w.user_vars.update(kittymux_agent=ident["agent"], kittymux_resume="exact", kittymux_sid=ident["sid"])
        opts = default_save_as_session_opts()
        opts.use_foreground_process = True
        opts.match = ""
        captured_ns = time.time_ns()
        chunks, size = [], 0
        for line in boss.serialize_state_as_session(ser_opts=opts):
            raw = (line + "\n").encode("utf-8")
            size += len(raw)
            if size > 8 * 1024 * 1024:
                raise ValueError("capture too large")
            chunks.append(raw)
        os.makedirs(state_dir(), mode=0o700, exist_ok=True)
        # TemporaryFile is unlinked; no partially captured restore candidate exists.
        with tempfile.TemporaryFile(dir=state_dir()) as f:
            f.write(b"".join(chunks))
            f.seek(0)
            cli = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
            track_child(subprocess.Popen([cli, "sessions", "finalize", str(f.fileno()), str(os.getpid()), str(captured_ns)],
                                         pass_fds=(f.fileno(),), stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                         stderr=subprocess.DEVNULL, start_new_session=True))
        _RT.exit_captured = True
        outcome = "exit capture handed to offline writer"
    except Exception:
        _debug()
    finally:
        for w, original in originals:
            w.user_vars.clear()
            w.user_vars.update(original)
        _record("autosave", "", "", outcome=outcome)


def _install_quit_capture() -> None:
    """Replace our callback on reload without touching other global watchers."""
    try:
        from kitty.window import global_watchers
        callbacks = global_watchers().on_quit
        old = getattr(_RT, "quit_callback", None)
        if old in callbacks:
            callbacks.remove(old)
        callbacks.append(_quit_capture)
        _RT.quit_callback = _quit_capture
    except Exception:
        pass


def _maybe_autosave(now: float, window_ids) -> str:
    """Decide (and, when due, start) an autosave. Returns what it did (for tests/debugging)."""
    st = vars(_RT).setdefault("autosave", {"sig": None, "since": 0.0, "last": now, "pending": False})
    sig = hash(tuple(sorted(window_ids)))
    if st["sig"] is None:
        st["sig"], st["last"] = sig, now                       # first look: a baseline, nothing has changed yet
        return "baseline"
    if sig != st["sig"]:
        st["sig"], st["since"], st["pending"] = sig, now, True
    due = (st["pending"] and now - st["since"] >= AUTOSAVE_SETTLE and now - st["last"] >= AUTOSAVE_MIN_GAP) or now - st["last"] >= AUTOSAVE_PERIOD
    if not due or not window_ids or not _autosave_enabled():
        return "idle"
    st["last"], st["pending"] = now, False
    try:
        from kitty.fast_data_types import get_boss
        sock = getattr(get_boss(), "listening_on", "") or ""
        if not sock.startswith("unix:"):
            return "no socket"
        env = dict(os.environ, KITTYMUX_TARGET=sock)
        track_child(subprocess.Popen([os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux"), "sessions", "autosave"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, env=env))
        return "started"
    except Exception:
        return "error"


# ── what did it change? (kittymux_changes) ───────────────────────────────────
# A run starting (idle/done/error → working) takes a baseline snapshot of the repository around the window's directory; a run ending (working → waiting/limited/error/done/idle) takes the
# summary. Both are done by a detached, low-priority `kittymux checkpoint` — git is never run on kitty's main thread. First sight of a window never starts one (we did not see the
# run begin; the summary then compares with HEAD), at most CHANGES_MAX helpers run at once, and the same (window, kind) is not repeated within CHANGES_GAP seconds.
CHANGES_MAX, CHANGES_GAP = 2, 3.0


def _changes_enabled() -> bool:
    return _switch("changes")


def _checkpoint(window, kind: str, now: float) -> str:
    """Start the detached helper for one transition. Returns what it did (tests / decision log). Never raises."""
    try:
        if not _changes_enabled():
            return "off"
        cwd = getattr(window, "cwd_of_child", "") or ""
        if not cwd:
            return "no directory"
        rt = vars(_RT).setdefault("changes", {"procs": [], "last": {}})
        rt["procs"] = [p for p in rt["procs"] if p.poll() is None]
        wid = str(window.id)
        if len(rt["procs"]) >= CHANGES_MAX:
            return "busy"
        if now - rt["last"].get((wid, kind), -1e9) < CHANGES_GAP:
            return "too soon"
        rt["last"][(wid, kind)] = now
        if len(rt["last"]) > 512:
            rt["last"].clear()
        exe = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
        argv = [exe, "checkpoint", kind, "--pid", str(os.getpid()), "--window", wid, "--cwd", cwd]
        if shutil.which("nice"):
            argv = ["nice", "-n", "10", *argv]
        proc = track_child(subprocess.Popen(argv, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True))
        rt["procs"].append(proc)
        return "started " + kind
    except Exception:
        return "error"


# ── the journal: every agent session, recorded as it runs ────────────────────
# kittymux_journal keeps one record per agent session (which agent, where, what command, last state, runs, working time) in agent-sessions.json. The scanner
# feeds it from here: an observation on every state change (cheap: the identity — session id, command — is read only then) and one per HEARTBEAT_S for every
# agent window, so a session id that appears late, a `cd`, or a renamed tab is picked up. Writes are coalesced (FLUSH_GAP) and never block (see journal.flush).
JOURNAL_FLUSH_GAP = 5.0


def _journal_rt() -> dict:
    return vars(_RT).setdefault("journal", {"recs": {}, "keys": {}, "dirty": False, "flushed": 0.0, "beat": 0.0})


def _journal_prune_memory(wall: float) -> None:
    """The in-memory records obey the file's limits (kittymux_journal.prune: age and count, pinned exempt) and no stricter ones: a record dropped early would come back
    blank on the next observation and win the merge by its newer `last`. Never raises."""
    try:
        J, _ = _journal_mod()
        J.prune(_journal_rt()["recs"], wall)
    except Exception:
        _debug()


def _journal_enabled() -> bool:
    return _switch("journal")


def _journal_mod():
    _ensure_path()
    import kittymux_journal
    import kittymux_resume
    return kittymux_journal, kittymux_resume


def _journal_agents(R) -> dict:
    """The resume definitions (shipped + the user's override), loaded once per scanner life: they only tell the journal which commands are agents."""
    rt = _journal_rt()
    if "agents" not in rt:
        here = globals().get("__file__")
        shipped = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(here))), "assets", "resume-agents.json") if here else ""
        user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "resume.json")
        rt["agents"] = R.load_agents(shipped, user)
    return rt["agents"]


def _journal_note(window, state: str, wall: float | None = None) -> None:
    """One observation of an agent window. Never raises: the journal must not be able to hurt the scanner."""
    rt = _journal_rt()
    wid = str(window.id)
    try:
        if not _journal_enabled():
            rt["keys"].setdefault(wid, None)
            return
        J, R = _journal_mod()
        wall = wall if wall is not None else time.time()
        agents = _journal_agents(R)
        fg = [{"pid": p.get("pid"), "cmdline": p.get("cmdline") or []} for p in getattr(window.child, "foreground_processes", [])]
        ident = R.identify(agents, fg, os.environ.get("KITTYMUX_CLAUDE_HOME") or os.path.expanduser("~/.claude"))
        if ident is None:
            return
        tab = getattr(window, "tabref", lambda: None)()
        obs = {"agent": ident["agent"], "sid": ident["sid"], "argv": ident["argv"], "state": state, "kitty_pid": os.getpid(), "wid": window.id,
               "cwd": getattr(window, "cwd_of_child", "") or "", "tab": getattr(tab, "effective_title", "") if tab is not None else ""}
        key = J.key_for(obs["agent"], obs["sid"], obs["kitty_pid"], obs["wid"])
        old = rt["keys"].get(wid)
        if J.observe(rt["recs"], obs, wall) or old != key:
            rt["dirty"] = True
        rt["keys"][wid] = key
    except Exception:
        _debug()


def closed_events(seen: dict, live, now: float, together_s: float = 3.0) -> list:
    """Agent windows that were seen and are gone from kitty: one event each, saying what the agent was doing when it was last seen and how many agent windows
    went in the same few seconds. Several at once is a tab or an OS window being closed (by a key, the window manager or `kitty @`), not an agent quitting. Pure.
    `seen` is {window id: {"agent", "state", "tab", "last"}} and is updated in place: gone windows are removed from it."""
    out = []
    for wid in [w for w in seen if w not in live]:
        info = seen.pop(wid)
        out.append({"w": wid, "agent": info.get("agent", ""), "last_state": info.get("state", ""), "tab": info.get("tab"), "seen_ago": round(max(0.0, now - info.get("last", now)), 1)})
    for ev in out:
        ev["together"] = len(out)
        ev["same_tab"] = sum(1 for o in out if o["tab"] is not None and o["tab"] == ev["tab"])
    return out


def _note_closes(boss, live, wall: float) -> None:
    """Write `closed` decisions: the one piece of evidence a vanished tab leaves behind (kitty keeps no record of who closed what). Never raises."""
    try:
        rt = _journal_rt()
        seen = rt.setdefault("seen", {})
        for w in list(boss.all_windows):
            v = _RT.verdicts.get(str(w.id)) or {}
            if v.get("agent"):
                try:
                    tab = w.tabref().id
                except Exception:
                    tab = None
                seen[str(w.id)] = {"agent": v.get("agent"), "state": v.get("state", ""), "tab": tab, "last": wall}
        for ev in closed_events(seen, set(live), wall):
            _record("closed", ev.pop("w"), ev.pop("agent"), **ev)
    except Exception:
        _debug()


def _journal_tick(boss, live, wall: float) -> None:
    """Heartbeat (re-observe every agent window), close what vanished, and write when something changed."""
    _note_closes(boss, live, wall)
    rt = _journal_rt()
    try:
        gone = [k for k in rt["keys"] if k not in live or not (_RT.verdicts.get(k) or {}).get("agent")]
        for k in gone:
            rt["keys"].pop(k, None)
        if not _journal_enabled():
            return
        J, _ = _journal_mod()
        if wall - rt["beat"] >= J.HEARTBEAT_S:
            rt["beat"] = wall
            for w in list(boss.all_windows):
                v = _RT.verdicts.get(str(w.id)) or {}
                if v.get("agent"):
                    _journal_note(w, v.get("state", ""), wall)
                    rt["dirty"] = True              # `last seen` moves on every beat: write it (once a minute at most), or a crash would lose how recent it was
        running = {v for v in rt["keys"].values() if v}
        if J.close_missing(rt["recs"], os.getpid(), running, wall) or gone:
            rt["dirty"] = True
        _journal_prune_memory(wall)
        if rt["dirty"] and wall - rt["flushed"] >= JOURNAL_FLUSH_GAP:
            rt["flushed"] = wall
            if J.flush(state_dir(), rt["recs"], wall):
                rt["dirty"] = False
    except Exception:
        _debug()


# ── typed events: the inbox ──────────────────────────────────────────────────
# Every needs-you, limit and completion is a typed event in the shared inbox (kittymux_inbox: docs/inbox.md). `_announce` is the ONE place that
# decides whether it also pops up: the inbox says whether this occurrence was already reported (by the agent's own notification, a hook or the
# screen scan — a popup per occurrence, not per source), and the confidence of a completion decides whether a screen-only guess may interrupt you.
def _inbox():
    _ensure_path()
    import kittymux_inbox
    return kittymux_inbox


def _submit_inbox(write):
    """Keep adds, focus acknowledgements and settlements ordered across a busy lock."""
    pending = vars(_RT).setdefault("pending_inbox", deque(maxlen=256))
    if not pending:
        result = write()
        if result is not None:
            return result
    pending.append(write)
    return None


def _drain_inbox():
    pending = vars(_RT).get("pending_inbox")
    for _ in range(min(len(pending or ()), 8)):
        try:
            if pending[0]() is None:
                break
        except Exception:
            _debug()
        pending.popleft()


def _born_here(wid) -> bool:
    """The news arrived in a pane that already had the focus. It is read, but nobody had to be at the desk for that: only
    going to a pane proves you looked ("Since you last looked", kittymux_away)."""
    here = vars(_RT).get("unread_here") or set()
    born = wid in here
    here.discard(wid)
    return born


def _ack_window(wid, auto=False):
    now = time.time()
    _submit_inbox(lambda: _inbox().ack(state_dir(), now, window=wid, pid=os.getpid(), wait=False, auto=auto) or None)


def _announce(window, kind: str, agent: str, source: str, detail: str, *, confidence: str = "high", worked=None, reset_at=None, tag: str = "",
              origin: str = "agent", prompt: str = "", prompt_cols: int = 0, prompt_jump: str = "") -> str:
    """Record the event and, if it is new and the policy allows, show the popup. Returns the outcome for the decision log. Never raises.
    `source` is who reported it. `origin` is what it is about (`agent`, or `tool` for a sudo/ssh/git/pacman prompt). `prompt` is the
    permission request read off the screen for this moment and `prompt_cols` the pane's width: the event keeps the fingerprint and the
    width, which an inline Allow / Deny must match."""
    try:
        agents = _mods()[0]
        inbox = _inbox()
        wid = str(window.id)
        tab = agents.strip_agent_prefix(agents.strip_title_prefix(window.title or ""), agent) or agent
        focused = getattr(window, "is_focused", False)       # now: a busy inbox can save this much later
        ev = inbox.make_event(kind, agent, wid, source, time.time(), pid=os.getpid(), tab=tab, title=f"{agent or 'agent'} {_TEXT_BY_KIND.get(kind, kind)}",
                              body=detail, confidence=confidence, reset_at=reset_at, private=_private(), tag=tag, origin=origin, prompt=prompt,
                              prompt_cols=prompt_cols, prompt_jump=prompt_jump)

        def write():
            result = inbox.add(state_dir(), ev, wait=False)
            if result is None:
                return None
            return _announce_saved(window, ev, result, prior, detail, worked, origin, focused)

        # A text-only error is inbox-only. If the agent's own OSC 7501 error then merges into it, the
        # popup was never sent. A different message is a different report even inside the merge window.
        prior = inbox.matching_unread(state_dir(), ev) if kind == "error" and tag == "psp" else None
        outcome = _submit_inbox(write)
        return "inbox busy: deferred" if outcome is None else outcome
    except Exception:
        return "error: could not record the event"


def _announce_saved(window, ev, result, prior, detail, worked, origin, focused):
    try:
        wid, agent, kind, confidence, tag = ev["w"], ev["agent"], ev["kind"], ev["confidence"], ev.get("tag")
        is_new, canonical = result
        if is_new:
            unread, here = vars(_RT).setdefault("unread", set()), vars(_RT).setdefault("unread_here", set())
            if focused and getattr(window, "is_focused", False) and (wid not in unread or wid in here):
                here.add(wid)
            else:
                here.discard(wid)
            unread.add(wid)
        if not is_new:
            same = prior is not None and prior.get("tag") == "psp" and (prior.get("body") or "") == (ev.get("body") or "")
            if kind == "error" and tag == "psp" and not same:
                return _notify(window, "error", detail, agent, canonical.get("id") or "", origin)
            return "merged into an earlier report of the same thing: no second popup"
        told = (canonical.get("id") or "", origin)
        if kind in ("permission", "question"):
            return _notify(window, "waiting", detail, agent, *told)
        if kind == "limit":
            return _notify(window, "limited", detail, agent, *told)
        if kind == "error":
            if tag == "psp":                               # the agent's own status report; a failure only mentioned in other text stays inbox-only
                return _notify(window, "error", detail, agent, *told)
            return "inbox only"
        if kind == "done":
            if confidence == "high":
                if worked is not None and worked < NOTIFY_DONE_MIN:
                    return f"inbox only: the agent said it finished, but it worked only {round(worked)} s (< {int(NOTIFY_DONE_MIN)} s)"
                return _notify(window, "done", "", agent, *told)
            if worked is not None and worked >= NOTIFY_DONE_LOW_MIN:
                return _notify(window, "done", "", agent, *told)
            return ("inbox only: finish judged from the screen alone and the run was short (< %d s)" % int(NOTIFY_DONE_LOW_MIN)
                    if worked is not None else "inbox only: finish judged from the screen alone and the duration is unknown")
        return "inbox only"
    except Exception:
        return "error: could not record the event"


_TEXT_BY_KIND = {"permission": "needs permission", "question": "asks a question", "limit": "hit a usage limit", "done": "finished",
                 "error": "reported an error", "info": "says"}


def _kitty_own_notice(cmd) -> bool:
    """kitty's notify_on_cmd_finish notice (title "kitty", "Command … finished with status"): kitty speaking, not the agent."""
    return (getattr(cmd, "title", "") or "") == "kitty" and str(getattr(cmd, "body", "") or "").startswith("Command ")


def _on_agent_notification(cmd) -> bool:
    """The agent announced something itself (an OSC 9/99/777 notification — kitty hands it to NotificationManager). This is the most authoritative
    thing we ever learn about an agent's state: classify what it SAID, record it, and (for a completion) let the resolver treat it like a Stop hook.
    Returns True when kittymux took the event over (recorded it, and notified in its own name if it notifies at all), so kitty must not show the
    agent's raw copy as well: that copy has kitty's icon, no pane to jump to, and — for an unnamed question like "Do you want to proceed?" —
    nothing the filter_notification rule could match. Notifications from windows that are not agent windows, and kitty's own, are left alone."""
    wid = str(getattr(cmd, "channel_id", 0))
    agent = (_RT.verdicts.get(wid) or {}).get("agent") or ""
    if not agent or _kitty_own_notice(cmd):
        return False
    from kitty.fast_data_types import get_boss
    window = get_boss().window_id_map.get(int(wid))
    if window is None:
        return False
    inbox = _inbox()
    title, body = inbox.clean(cmd.title, 200), inbox.clean(cmd.body, 400)
    kind, tag = inbox.classify_text(title, body)
    detail = body or title
    now = time.time()
    if tag == "idle-notice":                      # the agent has been idle since it finished: not a new event, but worth keeping in the inbox
        ev = inbox.make_event("info", agent, wid, "agent", now, pid=os.getpid(), tab=window.title or "", title=title, body=detail,
                              private=_private(), tag=tag)
        _submit_inbox(lambda: inbox.add(state_dir(), ev, wait=False))
        _record("agent-notification", wid, agent, what="info", tag=tag, outcome="inbox only: its idle notice (it finished earlier)")
        return True
    reset = inbox.parse_reset(f"{title} {body}", now, float(time.localtime().tm_gmtoff or 0)) if kind == "limit" else None
    if kind == "done":
        _RT.book.setdefault(wid, {})["agent_done_ts"] = time.monotonic()    # the resolver treats this like its Stop hook (scan_window)
    outcome = _announce(window, kind, agent, "agent", detail, confidence="high", reset_at=reset)
    _record("agent-notification", wid, agent, what=kind, outcome=outcome)
    return True


_TAP_VERSION = 2     # 2: the wrapper suppresses kitty's copy of an event kittymux took over (1 = True: observe only)


def _closure_value(fn, name):
    """A free variable of a closure (the original method an older wrapper kept), or None."""
    try:
        return dict(zip(fn.__code__.co_freevars, (c.cell_contents for c in fn.__closure__ or ()))).get(name)
    except Exception:
        return None


def _install_focus_history() -> None:
    """kittymux_focushist's watchers, in kitty's global list and every live window (kitty caches the `watcher` module, so they cannot live there)."""
    try:
        import kittymux_focushist
        kittymux_focushist.install()
    except Exception:
        _debug()


def _install_notification_tap() -> None:
    """Observe every notification kitty is about to filter/show, once per process: wrap NotificationManager.is_notification_filtered (it receives
    the finalised notification, with the window it came from, before our filter_notification rule drops the agents' own popups — we show our own).
    The wrapper only delegates to this module's function by name, so a reload's new code applies without re-wrapping, and it never raises."""
    try:
        from kitty.notifications import NotificationManager
        current = NotificationManager.is_notification_filtered
        wrapped = getattr(current, "_kittymux_wrapped", False)
        if wrapped == _TAP_VERSION:
            return
        original = current
        if wrapped:                    # an older wrapper (installed before a hot reload): rewrap kitty's own method, never the wrapper
            original = getattr(current, "_kittymux_original", None) or _closure_value(current, "original")
            if original is None:
                return

        def is_notification_filtered(self, cmd):
            owned = False
            try:
                owned = _on_agent_notification(cmd) is True
            except Exception:
                _debug()                                                 # failed: let kitty show it rather than lose it
            return True if owned else original(self, cmd)

        is_notification_filtered._kittymux_wrapped = _TAP_VERSION              # type: ignore[attr-defined]
        is_notification_filtered._kittymux_original = original                 # type: ignore[attr-defined]
        NotificationManager.is_notification_filtered = is_notification_filtered  # type: ignore[method-assign]
    except Exception:
        _debug()


# ── notifications ────────────────────────────────────────────────────────────
def _notify_enabled(kind: str = "needs") -> bool:
    """The `notify` switch silences everything; the `notify-done` switch silences only "finished" notifications (kittymux_switches has the spellings)."""
    if not _switch("notify"):
        return False
    if kind == "done":
        return _switch("notify-done")
    return True


def _quiet_reason(window=None, wall: float | None = None) -> str | None:
    """Why popups and bells are held back right now (`kittymux notify mute`, `kittymux snooze`), or None — see kittymux_quiet. Events still go to the inbox either way."""
    try:
        _ensure_path()
        import kittymux_quiet
        return kittymux_quiet.quiet_reason(state_dir(), os.getpid(), getattr(window, "id", ""), wall)
    except Exception:
        return None


def _plain(text, limit: int) -> str:
    """Notification text: cleaned, and markup-escaped (many daemons render Pango markup)."""
    return _clean(text, limit).replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;")


def _helper() -> str:
    return os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "mux-notify")


_TEXT = {   # state -> (title suffix, default body, urgency, category)
    "waiting": ("needs you", "Waiting for your input", "normal", "kittymux.attention"),
    "limited": ("hit a limit", "Usage limit reached", "normal", "kittymux.attention"),
    "done": ("finished", "Ready for your next prompt", "low", "kittymux.done"),
    "error": ("reported an error", "Reported an error", "normal", "kittymux.error"),
}


def _attention_allowed() -> tuple[bool, str]:
    """(allowed, why not): may we ask the window manager for attention? Checked at most once a minute. Not when the compositor would answer
    the request by FOCUSING the window (Hyprland `misc:focus_on_activate`) — see kittymux_layout.attention_allowed."""
    now = time.monotonic()
    cached = vars(_RT).get("attention")
    if cached is None or now - cached[0] > 60.0:
        _ensure_path()
        import kittymux_layout
        steals = kittymux_layout.hypr_focus_on_activate()
        ok = kittymux_layout.attention_allowed(state_dir(), steals)
        cached = _RT.attention = (now, ok, "" if ok else "your compositor focuses windows that request attention (Hyprland misc:focus_on_activate): it would steal focus")
    return cached[1], cached[2]


def _alert(window) -> str:
    """Ask the window manager for attention (taskbar flash / urgent border) when an agent you are not looking at needs you. This is kitty's own
    bell path (`screen.bell()`), so it obeys the user's `window_alert_on_bell` / `enable_audio_bell`. Only for needs-you. Off with the `bell` switch;
    skipped when it would steal focus. Returns what it did, for the decision log."""
    try:
        if getattr(window, "is_focused", False):
            return "skipped: you are looking at it"
        if not _switch("bell"):
            return "skipped: switched off (bell-off)"
        quiet = _quiet_reason(window)
        if quiet:
            return "skipped: " + quiet.split(": ", 1)[1]
        allowed, why = _attention_allowed()
        if not allowed:
            return "skipped: " + why
        now = time.monotonic()
        alerted = vars(_RT).setdefault("alerted", {})      # (an _RT made by an older version lacks it)
        wid = str(window.id)
        if now - alerted.get(wid, -1e9) < NOTIFY_EVERY:
            return "skipped: this window rang less than %d s ago" % int(NOTIFY_EVERY)
        alerted[wid] = now
        window.screen.bell()
        return "rang"
    except Exception:
        return "error"


NOTIFY_BURST, NOTIFY_WINDOW = 5, 10.0        # at most this many notifications per this many seconds, in total


def _icon(agent: str) -> str:
    """The notification icon: the agent's own mark (assets/notify/<agent>.png, see tools/build-notify-icons.py),
    else kittymux's, else the kitty icon from the icon theme. Always chosen from OUR table, never from output."""
    root = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "assets", "notify")
    for name in (agent, "kittymux"):
        path = os.path.join(root, f"{name}.png")
        if name and re.fullmatch(r"[A-Za-z0-9._-]{1,64}", name) and os.path.isfile(path):
            return path
    return "kitty"


def _private() -> bool:
    """Notifications hold text from the agent's screen; in private mode they carry only "<agent> needs you"."""
    return _switch("notify-private")


def _within_budget(now: float) -> bool:
    """A global cap on top of the per-window one: output that flips many windows' states cannot flood the desktop."""
    log = vars(_RT).setdefault("notify_log", [])
    log[:] = [t for t in log if now - t < NOTIFY_WINDOW]
    if len(log) >= NOTIFY_BURST:
        return False
    log.append(now)
    return True


def _notify(window, state: str, detail: str, agent: str = "", event_id: str = "", origin: str = "agent") -> str:
    """Desktop notification when an agent you are not looking at starts needing you or finishes.
    bin/mux-notify shows it and, if you invoke its action, jumps to this window. Returns "sent" or why not (for the decision log)."""
    try:
        kind = "done" if state == "done" else "needs"
        if getattr(window, "is_focused", False):
            return "suppressed: you are looking at it"
        if not _notify_enabled(kind):
            return "suppressed: notifications are switched off"
        quiet = _quiet_reason(window)
        if quiet:
            return quiet
        if not shutil.which("notify-send"):
            return "suppressed: notify-send is not installed"
        now = time.monotonic()
        wid = str(window.id)
        # A new error report is a different occurrence. The 10 s cooldown is for a repeated needs-you, not a second failure.
        if state != "error" and now - _RT.notified.get(wid, -1e9) < NOTIFY_EVERY:
            return f"suppressed: this window was notified less than {int(NOTIFY_EVERY)} s ago"
        if not _within_budget(now):
            return "suppressed: global notification rate limit"
        _RT.notified[wid] = now
        suffix, default_body, urgency, category = _TEXT[state]
        private = _private()
        agents = _mods()[0]
        shown = agents.strip_agent_prefix(agents.strip_title_prefix(window.title or ""), agent) or agent or "agent"
        title = _plain(agent if private and agent else shown, 60)
        body = _plain(default_body if private else (detail or default_body), 120)
        try:
            from kitty.fast_data_types import get_boss
            socket = getattr(get_boss(), "listening_on", "") or ""
        except Exception:
            socket = ""
        brand = ""
        try:
            brand = agents.brand_of(agent)
        except Exception:
            brand = ""
        track_child(subprocess.Popen(
            [_helper(), socket, wid, str(os.getpid()), urgency, category, _icon(agent), f"{title} {suffix}", body,
             event_id or "", agent or "", brand, state or "", origin if origin in ("agent", "tool") else "agent"],
            stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
            start_new_session=True))
        return "sent"
    except Exception:
        return "error: could not start the notifier"


# ── lifecycle ────────────────────────────────────────────────────────────────
def _retime(interval: float) -> None:
    if _RT.scan_timer is not None and interval == _RT.interval:
        return
    try:
        from kitty.fast_data_types import remove_timer
        if _RT.scan_timer is not None:
            remove_timer(_RT.scan_timer)
        _RT.scan_timer = _timers().add(__name__, "scan_all", interval, True)       # a STABLE callable: see kittymux_timers (a freed one crashed kitty)
        _RT.interval = interval
    except Exception:
        _RT.scan_timer = None
    if _RT.scan_timer is None:
        _let_sleep()


def _let_sleep() -> None:
    """Without scans nothing would ever let go of the hold on sleep. The next one that runs takes it again when it is still wanted."""
    if "kittymux_hold" in sys.modules:
        sys.modules["kittymux_hold"].release()


def _socket_link() -> None:
    """Once per kitty process: keep /tmp/mykitty-<pid> pointing at kitty's real control socket when that lives elsewhere ($XDG_RUNTIME_DIR). Scripts written
    for `listen_on unix:/tmp/mykitty` look nowhere else, and silently stopped working the day the socket moved (the user's own quick-config chords did).
    Never replaces anything that exists, only ever acts on kitty's own socket, and never raises. Switch: `socketlink`."""
    try:
        rt = vars(_RT)
        if rt.get("socklink_done"):
            return
        from kitty.fast_data_types import get_boss
        listening = getattr(get_boss(), "listening_on", "") or ""
        if not listening:
            return                                           # kitty is not listening (yet): ask again on the next call
        rt["socklink_done"] = True
        _ensure_path()
        import kittymux_features
        import kittymux_sockets
        if not kittymux_features.enabled("socketlink", state_dir()):
            _record("socketlink", "-", "", outcome="switched off")
            return
        override = os.environ.get("KITTYMUX_LEGACY_SOCKET_DIR")                  # a test hook: the rigs point the "old place" at a private directory
        legacy = override or "/tmp"
        if not override and os.path.dirname(listening[5:]) != f"/run/user/{os.getuid()}":
            _record("socketlink", "-", "", outcome="not needed: the socket is not in the user's runtime directory")      # a private test kitty leaves /tmp alone
            return
        pruned = kittymux_sockets.prune_links(legacy)
        _record("socketlink", "-", "", outcome=kittymux_sockets.legacy_link(listening, legacy), pruned=len(pruned))
    except Exception:
        _debug()


def _maybe_autoreattach_rex() -> None:
    """When `rex-autoreattach` is on, restore live local Rex workspaces once per Kitty process on THIS Kitty's socket."""
    try:
        rt = vars(_RT)
        if rt.get("rex_autoreattached"):
            return
        child = rt.get("rex_restore_child")
        if child is not None:
            code = child.poll()
            if code is None:
                return
            rt.pop("rex_restore_child")
            if code == 0:
                rt["rex_autoreattached"] = True
                rt.pop("rex_restore_attempts", None)
                rt.pop("rex_retry_at", None)
                return
        attempts = rt.get("rex_restore_attempts", 0)
        if attempts >= 3 or time.monotonic() < rt.get("rex_retry_at", 0):
            return
        from kitty.fast_data_types import get_boss
        boss = get_boss()
        if boss is None:
            return
        listening = getattr(boss, "listening_on", "") or ""
        if not listening:
            return
        _ensure_path()
        import kittymux_switches
        if not kittymux_switches.enabled("rex-autoreattach", state_dir()):
            return
        import kittymux_rexclient
        if not kittymux_rexclient.is_local_rex_ready():
            return
        # After a partial failure, retry even with attached blocks. Restore reuses them.
        if not attempts and any((getattr(w, "user_vars", None) or {}).get(kittymux_rexclient.VAR_BLOCK)
                                for w in getattr(boss, "all_windows", ())):
            rt["rex_autoreattached"] = True
            return
        here = os.path.dirname(os.path.realpath(globals().get("__file__") or __file__))
        bin_path = os.path.join(os.path.dirname(here), "bin", "kittymux")
        if not os.path.isfile(bin_path):
            return
        env = dict(os.environ, KITTY_LISTEN_ON=listening)
        rt["rex_restore_attempts"] = attempts + 1
        rt["rex_retry_at"] = time.monotonic() + 2 ** (attempts + 1)
        rt["rex_restore_child"] = subprocess.Popen(
            [bin_path, "rex", "restore"], env=env, stdin=subprocess.DEVNULL,
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except Exception:
        _debug()


def ensure_started() -> bool:
    """Start the scanner if it is not running. Idempotent and cheap — the tab bar calls it on
    every draw, so a freshly (re)loaded kitty config brings it up without a restart."""
    _install_notification_tap()        # cheap when current; after a hot reload it upgrades an older wrapper
    _install_focus_history()           # Back / Forward / Reopen Closed Pane: cheap when current
    if _RT.scan_timer is not None:
        return True
    try:
        from kitty.fast_data_types import get_boss
        if get_boss() is None:
            return False
    except Exception:
        return False
    _socket_link()
    _maybe_autoreattach_rex()
    _retime(SCAN_FAST)
    try:
        import kittymux_start
        if vars(kittymux_start._RT).get("shaders"):
            kittymux_start.begin()                           # what a starting kitty left for later
    except Exception:
        _debug()
    try:
        from kitty.fast_data_types import get_boss
        boss = get_boss()
        if boss is not None:
            _publish_agents(boss)
    except Exception:
        _debug()
    return _RT.scan_timer is not None


def restart() -> None:
    """Drop the timers and start fresh — used after this file was reloaded so the timer runs the
    NEW code rather than the function objects of the previous version."""
    stop()
    vars(_RT).pop("socklink_done", None)                     # a reload re-checks the link (cheap): the user may have removed it, or a kitty may have exited
    vars(_RT).pop("agents_had_rows", None)
    vars(_RT).pop("agents_idle_sig", None)
    vars(_RT).pop("mutes", None)
    if not vars(_RT).get("rex_restore_child"):
        vars(_RT).pop("rex_restore_attempts", None)
        vars(_RT).pop("rex_retry_at", None)
    vars(_RT).pop("rex_autoreattached", None)                # a reload re-checks rex-autoreattach if the user just turned it on
    _install_quit_capture()
    if not ensure_started():
        _let_sleep()                                         # a reload that works keeps the hold: a gap could be enough to sleep


def stop() -> None:
    """Remove the scan timer (tests, shutdown)."""
    try:
        from kitty.fast_data_types import remove_timer
        if _RT.scan_timer is not None:
            remove_timer(_RT.scan_timer)
    except Exception:
        pass
    _RT.scan_timer = None
    _RT.interval = 0.0
