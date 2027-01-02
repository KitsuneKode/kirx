"""Closing a pane really ends what ran in it. kitty sends one hangup and looks no further; a program that ignores it runs on unseen.

In kitty: every close by a person or a script passes `Boss.mark_window_for_close` or `on_os_window_closed`. Just before, what the pane is made
of is written down (kittymux_procs). A pane whose own program ends by itself passes neither: what that program left behind is not looked at.
Panes closed together are looked at once, a moment later; usually all of it is gone and that was the end of it. When something is left, or
kitty quits first, one helper program takes the list over. kitty's own thread never waits for it, but for the moment of taking over when kitty
quits, and it does not need kitty: a reload or a quit in the middle changes nothing. No timer runs when nothing was closed. A helper that
fails is started once more; then a line in kitty's log says so, and what still runs is in the list of kittymux_left.

The helper gives all of them one shared second from the first close: a second signal (TERM) at half of it, and at the end of it a kill for what
belongs to the pane and is still there. What was detached on purpose is never touched, only listed (kittymux_left).

A pane kept in Rex (kittymux_kept) ends the same way when it, or its tab, is closed: the hangup goes to its program from here, since
kitty's only reaches the viewer. When its window or kitty goes, it keeps running.

Linux only: elsewhere kitty's own hangup is all there is."""
from __future__ import annotations

import json
import os
import sys
import time
import types

GRACE_S = 1.0                    # from the first close to the kill, for the whole set
TERM_AT_S = 0.5
LOOK_S = 0.15                    # when kitty looks whether anything is left: a polite program is gone after 0.03
GIVE_UP_S = 4.0                  # a process the kernel does not let go of
POLL_S = 0.03
QUIT_S = 1.0                     # how long a kitty that quits waits for the helper to take over, at most
WATCH_S = 0.5                    # when kitty looks how the helper is doing, only while one is out
HELPER_S = GIVE_UP_S + 2         # a helper that takes longer is stuck
TAKEN, DONE = b"taken\n", b"done\n"         # what the helper says
LINUX = sys.platform.startswith("linux") and os.path.exists("/proc/self/stat")
_RT = sys.modules.setdefault("_kittymux_ending_rt", types.SimpleNamespace(panes={}, since=0.0, timer=None))


# ── inside kitty ──────────────────────────────────────────────────────────────
def closing(windows, kept_goes_on: bool = False) -> None:
    """These panes are about to be closed. Never raises, never waits."""
    if not LINUX:
        return
    try:
        import kittymux_kept
        import kittymux_procs as P
        for w in windows:
            pid, start, view = getattr(getattr(w, "child", None), "pid", None), None, kittymux_kept.of(w)
            if view is not None:
                if kept_goes_on or w.id in _RT.panes:
                    continue
                pid, start = view["pid"], view["start"]
            if not pid or w.id in _RT.panes or getattr(w, "_kirx_above", False):       # a card's stand-in has nothing to end
                continue
            snap = P.snapshot(pid, os.getpid(), start)
            if view is not None:
                kittymux_kept.hang_up(view)
            if snap is not None:
                if not _RT.panes:
                    _RT.since = time.monotonic()
                _RT.panes[w.id] = {**snap, "where": _where(w)}
        if _RT.panes and _RT.timer is None:
            import kittymux_timers
            _RT.timer = kittymux_timers.add(__name__, "look", LOOK_S, False)
    except Exception:
        _log()


def _where(window) -> str:
    """What the list calls the place: the tab's name."""
    try:
        tab = window.tabref()
        return str((tab.name or tab.title) if tab is not None else "")[:60]
    except Exception:
        return ""


def look(timer_id=None) -> None:
    """A moment after the close: hand over what is left."""
    import kittymux_procs as P
    _RT.timer = None
    panes, _RT.panes = _RT.panes, {}
    left = [p for p in panes.values() if any(P.alive(q[0], q[1]) for q in p["procs"]) or P.in_scope(p["scope"], 1)]
    if left:
        hand_over(left)


def quitting() -> None:
    """kitty is going away: the helper takes what is open and what was just closed."""
    if _RT.panes:
        panes, _RT.panes = _RT.panes, {}
        hand_over(list(panes.values()), alone=True)


def hand_over(panes, alone: bool = False) -> None:
    """Start the helper and see it through (`watch`). `alone`: kitty quits, and the helper must outlive its control group."""
    import shutil
    from kitty.constants import kitty_exe
    import kittymux_switches
    python = shutil.which("python3")
    code = f"import sys; sys.path.insert(0, {os.path.dirname(os.path.realpath(__file__))!r}); import kittymux_ending; kittymux_ending.main()"
    command = [python, "-I", "-S", "-c", code] if python else [kitty_exe(), "+runpy", code]
    _start(command, {"panes": panes, "since": _RT.since, "state": kittymux_switches.state_dir()}, alone)
    if not alone:
        return _later()
    until = time.monotonic() + QUIT_S
    while (mine := [h for h in _jobs() if h.alone]) and TAKEN not in _said(mine[0]) and time.monotonic() < until:
        time.sleep(.01)
        watch(-1)


def _jobs() -> list:
    return _RT.__dict__.setdefault("jobs", [])          # a running kitty made _RT before there was a list


def _later() -> None:
    if _jobs() and not getattr(_RT, "watching", None):
        import kittymux_timers
        _RT.watching = kittymux_timers.add(__name__, "watch", WATCH_S, False)


def _start(command: list, job: dict, alone: bool, tries: int = 1) -> None:
    """One helper. It reads the list from a file in memory and answers into another: a list of any length, and no wait for it. (A thread for
    this hardly ever runs: kitty's main loop keeps Python's lock while it waits for events.)"""
    import subprocess
    import kittymux_procs as P
    h = types.SimpleNamespace(command=command, job=job, alone=alone, tries=tries, at=time.monotonic(), said=os.memfd_create("kirx-said"), who=None, why="it ended too early")
    try:
        with os.fdopen(os.memfd_create("kirx-closed"), "w+b") as f:
            f.write(json.dumps(job).encode())
            f.seek(0)
            p = subprocess.Popen(command, stdin=f, stdout=h.said, stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")
        h.who = (p.pid, getattr(P.read(p.pid), "start", -1))
        if alone:
            _own_scope(p.pid)
        import kittymux_scan
        kittymux_scan.track_child(p)
    except OSError as e:
        h.why = str(e)
    _jobs().append(h)


def _said(h) -> bytes:
    return os.pread(h.said, 64, 0)


def watch(timer_id=None) -> None:
    """Every helper that is out: done, still at it, or to be started once more. After that the log and the list say what still runs."""
    import kittymux_left
    import kittymux_procs as P
    if timer_id != -1:
        _RT.watching = None
    for h in list(_jobs()):
        over = h.who is None or not P.alive(*h.who) or time.monotonic() - h.at > HELPER_S
        done = DONE in _said(h)
        if not done and not over:
            continue
        _jobs().remove(h)
        os.close(h.said)
        if not done and h.tries < 2:
            _start(h.command, h.job, h.alone, h.tries + 1)
        elif not done:
            left = {q[:2]: (q, pane["where"]) for pane in h.job["panes"] for q in (P.Proc(*q) for q in pane["procs"]) if P.alive(*q[:2])}
            sys.stderr.write(f"kirx closing: the helper failed twice ({h.why}). Still running: {len(left)}, see `kirx left`\n")
            kittymux_left.add(h.job["state"], (), list(left.values()))
    if timer_id != -1:
        _later()


def _own_scope(pid: int) -> None:
    try:
        from kitty.fast_data_types import systemd_move_pid_into_new_scope
        systemd_move_pid_into_new_scope(pid, f"kirx-ending-{pid}.scope", "kirX: ends the programs of closed panes")
    except (ImportError, NotImplementedError, OSError):
        pass


def leaving(boss, os_window_id=0) -> None:
    """Whole-window destruction skips kitty's per-child removal callbacks, including the ones that release input."""
    import kittymux_undo
    windows = [w for w in boss.window_id_map.values() if not os_window_id or w.os_window_id == os_window_id]
    for w in windows:
        if layer := getattr(w, "_kirx_layer", None):
            try:
                layer.finish()
            except Exception:
                _log()
    if peek := sys.modules.get("kittymux_peek"):
        peek.cancel()                            # kitty frees a card's screen after its graphics are gone, and crashes
    hidden = kittymux_undo.windows()             # closed on purpose: that ends now. What is open goes on in Rex, if it is kept there
    closing([w for w in windows if str(w.id) in hidden])
    closing([w for w in windows if str(w.id) not in hidden], kept_goes_on=True)
    kittymux_undo.leaving(boss, os_window_id)


def install() -> None:
    import kittymux_undo
    from kitty.boss import Boss
    from kittymux_barsize import _hook

    def mark(original):
        def mark_window_for_close(boss, q=None):
            window = boss.window_id_map.get(q) if isinstance(q, int) else q or boss.active_window
            if window is not None:
                if kittymux_undo.took(boss, window):
                    return None                             # out of sight for now: it comes by here again when its time is up
                closing([window])
            return original(boss, q)
        return mark_window_for_close

    def os_window(original):
        def on_os_window_closed(boss, os_window_id, *args):
            leaving(boss, os_window_id)
            return original(boss, os_window_id, *args)
        return on_os_window_closed

    def destroy(original):
        def gone(boss):
            try:
                leaving(boss)
                quitting()
            except Exception:
                _log()
            return original(boss)
        return gone
    _hook(Boss, "mark_window_for_close", mark)
    _hook(Boss, "on_os_window_closed", os_window)
    _hook(Boss, "destroy", destroy)


def _log() -> None:
    import traceback
    sys.stderr.write("kirx closing: " + traceback.format_exc())


# ── the helper ────────────────────────────────────────────────────────────────
def end(panes: list, since: float, clock=time.monotonic, sleep=time.sleep) -> tuple[list, list]:
    """End what belongs to the closed `panes`. (what was spared and still runs, what could not be ended in time), each (Proc, pane's place)."""
    import signal
    import kittymux_procs as P
    todo = [(P.Pane(snap), snap.get("where", "")) for snap in panes]
    termed, refused, spared = set(), set(), {}
    everywhere = True                                   # the walk over all processes costs more than the rest: at the start and at each signal
    while todo:
        now = clock() - since
        left = []
        for pane, where in todo:
            ending, spare = pane.look(everywhere)
            spared.update({(p.pid, p.start): (p, where) for p in spare})
            ending = [p for p in ending if (p.pid, p.start) not in refused]
            for p in ending:
                who = p.pid, p.start
                if now >= GRACE_S:
                    if not P.send(p, signal.SIGKILL):
                        refused.add(who)
                        spared[who] = p, where
                elif now >= TERM_AT_S and who not in termed:
                    termed.add(who)
                    if P.send(p, signal.SIGTERM):
                        P.send(p, signal.SIGCONT)              # a stopped program cannot end itself
            if ending:
                left.append((pane, where))
            if now > GIVE_UP_S:
                refused.update((p.pid, p.start) for p in ending)
                spared.update({(p.pid, p.start): (p, where) for p in ending})
        if not left and not everywhere:                 # nothing in the scope and the family: one look at the whole session before believing it
            everywhere = True
            continue
        todo = left
        if not todo or now > GIVE_UP_S:
            break
        everywhere = now < TERM_AT_S <= now + POLL_S or now + POLL_S >= GRACE_S
        sleep(POLL_S)
    while clock() - since < GRACE_S and any(P.alive(*who) for who in spared):       # a polite job in the background takes its moment to go
        sleep(POLL_S)
    still = [(p, where) for who, (p, where) in spared.items() if P.alive(*who)]
    return [s for s in still if (s[0].pid, s[0].start) not in refused], [s for s in still if (s[0].pid, s[0].start) in refused]


def main() -> None:
    import signal
    signal.signal(signal.SIGHUP, signal.SIG_IGN)
    job = json.loads(sys.stdin.buffer.read())
    _say(TAKEN)
    spared, refused = end(job["panes"], job["since"])
    import kittymux_left
    kittymux_left.add(job["state"], spared, refused)
    _say(DONE)


def _say(word: bytes) -> None:
    try:
        os.write(1, word)
    except OSError:
        pass                                            # that kitty is gone
