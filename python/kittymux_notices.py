"""kitty's side of the desktop notices: one helper process per kitty (`bin/mux-notify --serve`, kittymux_noticed) shows them all.

Everything here runs on kitty's main thread, so nothing waits: a packet goes out without blocking, and what the helper answered is read at
the next scan. kitty is the only writer and it alone ends the helper (EOF), so no notice can reach a helper that is on its way out.
The state lives in the scanner's `_RT.notices` and outlives a config reload.
"""
import json
import socket
import subprocess
import sys
import time
import types

LINGER_S = 5.0                      # the helper stays this long after the last notice: the next one is often close
HANDED = "handed to the notice helper"
ASKS = ("waiting", "limited")
BUSY_S = 5.0                        # a busy line this long after a request was drawn after it, not before
# At most this many new notices in 10 s, for one pane and for all of them. A notice that replaces the pane's own is free.
WINDOW_S, PANE_BURST, BURST = 10.0, 2, 5


def _hub(rt):
    return vars(rt).setdefault("notices", types.SimpleNamespace(channel=None, n=0, panes={}, used=0.0, told=[]))


def within_budget(rt, wid, now):
    log = vars(rt).setdefault("notify_log", [])
    log[:] = [e for e in log if isinstance(e, tuple) and now - e[0] < WINDOW_S]      # (a log of an older version holds plain times)
    pane = _hub(rt).panes.get(wid)
    if pane and not pane["gone"]:
        return ""
    if sum(w == wid for _, w in log) >= PANE_BURST:
        return f"suppressed: this pane already had {PANE_BURST} notices in {int(WINDOW_S)} s"
    if len(log) >= BURST:
        return "suppressed: global notification rate limit"
    log.append((now, wid))
    return ""


def show(rt, argv):
    """Hand one notice over. Returns (outcome, the new helper process or None)."""
    hub, wid, now = _hub(rt), argv[2], time.monotonic()
    hub.n, hub.used = hub.n + 1, now
    packet = json.dumps({"n": hub.n, "show": argv}).encode()
    pane = {"n": hub.n, "state": argv[12], "agent": argv[10], "at": now, "shown": False, "gone": False}
    if hub.channel is not None:
        try:
            hub.channel.send(packet, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
            hub.panes[wid] = pane
            return HANDED, None
        except BlockingIOError:
            return "suppressed: the notice helper is busy", None
        except OSError:
            _lost(hub)
    ours, theirs = socket.socketpair(type=socket.SOCK_SEQPACKET)
    try:
        with theirs:
            ours.send(packet, socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
            proc = subprocess.Popen([argv[0], "--serve"], stdin=theirs, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
    except Exception:
        ours.close()
        raise
    hub.channel, hub.panes[wid] = ours, pane
    return HANDED, proc


def _lost(hub):
    """The helper is gone (a crash, a kill): what it never confirmed was not shown."""
    hub.channel.close()
    hub.channel = None
    for wid, pane in hub.panes.items():
        if not (pane["shown"] or pane["gone"]):
            hub.told.append((wid, pane, "error: the notice helper stopped before it was shown"))
        pane["gone"] = True


def poll(rt, live):
    """Read the helper's answers, forget closed windows and let an unused helper go. Returns [(window, state, agent, outcome)] to log."""
    hub = vars(rt).get("notices")
    if hub is None:
        return []
    for wid in hub.panes.keys() - live:
        clear(rt, wid)
    while hub.channel is not None:
        try:
            packet = hub.channel.recv(65536, socket.MSG_DONTWAIT)
        except BlockingIOError:
            break
        except OSError:
            packet = b""
        if not packet:
            _lost(hub)
            break
        said = json.loads(packet)
        pane = hub.panes.get(said["w"])
        if pane is None or pane["n"] != said["n"]:
            continue                                                  # a newer notice took its place
        if said.get("shown"):
            pane["shown"] = True
            hub.told.append((said["w"], pane, "sent"))
        elif "why" in said:
            pane["gone"] = True
            hub.told.append((said["w"], pane, "failed: " + said["why"]))
        else:
            pane["gone"] = True
    if hub.channel is not None and all(p["gone"] for p in hub.panes.values()) and time.monotonic() - hub.used > LINGER_S:
        hub.channel.close()
        hub.channel = None
    told, hub.told = hub.told, []
    return [(wid, pane["state"], pane["agent"], outcome) for wid, pane, outcome in told]


def clear(rt, wid):
    """You looked, answered, or the pane closed: its notice goes, whatever it said."""
    hub, wid = vars(rt).get("notices"), str(wid)
    pane = hub.panes.pop(wid, None) if hub else None
    if pane and not pane["gone"] and hub.channel is not None:
        hub.used = time.monotonic()
        try:
            hub.channel.send(json.dumps({"clear": wid}).encode(), socket.MSG_DONTWAIT | socket.MSG_NOSIGNAL)
        except OSError:                                               # also a full queue: EOF makes a stuck helper withdraw everything
            _lost(hub)


def light(window, kind, sure):
    """An agent's news also lights its row once, in the picture that brings the mark (kittymux_motion.news)."""
    motion = sys.modules.get("kittymux_motion") if sure else None
    if motion is not None:
        import kittymux_scan
        motion.news(window, kind, kittymux_scan._quiet_reason(window))


def guard_request(book, view, marker, now):
    """Keep a quiet screen from completing a request, even when its popup was suppressed or dismissed."""
    asked = book.get("asked_at")
    if asked is None:
        return
    if ((marker == "working" and now - asked > BUSY_S) or marker == "error"
            or (view.get("status") in ("done", "working", "error") and float(view.get("ts_status") or 0) >= asked)):
        book.pop("asked_at", None)
    else:
        view["seen_working"] = view["unseen"] = False


def moved_on(rt, wid, old, state, marker, view):
    """Did the agent itself show that what its notice said is over? A busy line that comes back on its screen, or its own report from after
    the notice, that it works or has finished. A screen kirX cannot read, a quiet one and a changing title prove nothing."""
    hub = vars(rt).get("notices")
    pane = hub.panes.get(wid) if hub else None
    if pane is None or not old or state == pane["state"]:
        return False
    if state in ("working", "done") and view.get("status") == state and float(view.get("ts_status") or 0) >= pane["at"]:
        return True                     # also when the scanner saw no change: a notification can ask while the screen still says busy
    return state != old and state == marker == "working"


def address():
    try:
        from kitty.fast_data_types import get_boss
        return getattr(get_boss(), "listening_on", "") or ""
    except Exception:
        return ""
