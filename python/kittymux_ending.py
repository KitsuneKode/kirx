"""Closing a pane really ends what ran in it. kitty sends one hangup and looks no further; a program that ignores it runs on unseen.

In kitty: every close passes `Boss.mark_window_for_close` or `on_os_window_closed`. Just before, what the pane is made of is written down
(kittymux_procs). Panes closed together are looked at once, a moment later; usually all of it is gone and that was the end of it. When
something is left, or kitty quits first, one helper program takes the list over. kitty never waits for it, and it does not need kitty: a
reload or a quit in the middle changes nothing. No timer runs when nothing was closed.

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
            pid, view = getattr(getattr(w, "child", None), "pid", None), kittymux_kept.of(w)
            if view is not None:
                if kept_goes_on or w.id in _RT.panes:
                    continue
                pid = view["pid"]
            if not pid or w.id in _RT.panes or getattr(w, "_kirx_above", False):       # a card's stand-in has nothing to end
                continue
            snap = P.snapshot(pid, os.getpid())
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
    left = [p for p in panes.values() if any(P.alive(q[0], q[1]) for q in p["procs"]) or P.in_scope(p["scope"])]
    if left:
        hand_over(left)


def quitting() -> None:
    """kitty is going away: the helper takes what is open and what was just closed."""
    if _RT.panes:
        panes, _RT.panes = _RT.panes, {}
        hand_over(list(panes.values()), alone=True)


def hand_over(panes, alone: bool = False) -> None:
    """Start the helper. `alone`: it must outlive kitty's own control group."""
    import shutil
    import subprocess
    from kitty.constants import kitty_exe
    python = shutil.which("python3")
    code = f"import sys; sys.path.insert(0, {os.path.dirname(os.path.realpath(__file__))!r}); import kittymux_ending; kittymux_ending.main()"
    import kittymux_switches
    job = {"panes": panes, "since": _RT.since, "state": kittymux_switches.state_dir()}
    p = subprocess.Popen([python, "-I", "-S", "-c", code] if python else [kitty_exe(), "+runpy", code], stdin=subprocess.PIPE,
                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True, cwd="/")
    if alone:
        try:
            from kitty.fast_data_types import systemd_move_pid_into_new_scope
            systemd_move_pid_into_new_scope(p.pid, f"kirx-ending-{p.pid}.scope", "kirX: ends the programs of closed panes")
        except (ImportError, NotImplementedError, OSError):
            pass
    try:
        p.stdin.write(json.dumps(job).encode())
        p.stdin.close()
    except OSError:
        pass
    import kittymux_scan
    kittymux_scan.track_child(p)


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
    """End what belongs to the closed `panes`. (what was spared and still runs, what could not be ended), each (Proc, pane's place)."""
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
    spared, refused = end(job["panes"], job["since"])
    import kittymux_left
    kittymux_left.add(job["state"], spared, refused)
