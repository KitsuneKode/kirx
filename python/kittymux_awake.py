"""Stay awake while agents work: when to hold off idle sleep, and the line at the foot of the sidebar that says so.

Off until the `awake` switch is turned on. Then the hold (kittymux_hold) is taken only while an agent on THIS computer is seen
working and the computer is on mains power, and let go a few seconds after the last one stopped. An agent that waits for you,
is out of quota or has finished holds nothing: nothing is running then. Pressing the line lets go until every agent has
stopped once, so it does not come back by itself a second later.
"""
import os
import sys
import types
from typing import NamedTuple

import kittymux_hold as hold

_RT = sys.modules.setdefault("_kittymux_awake_rt", types.SimpleNamespace(since=None, seen=0.0, off=False, power=(0.0, False), lines=()))
TAKE_AFTER_S = 5.0        # idle sleep is minutes away: a quick reply does not need a process of its own
LINGER_S = 10.0           # between two turns an agent looks finished for a moment. After hours without a key such a gap is enough to fall asleep
POWER_EVERY_S = 5.0
LET_GO = "let-go"
# kittymux_rexREX_WINDOW and VAR_SERVER. Importing that module takes 0.2 s, which kitty must not spend on a pane without Rex.
REX_WINDOW, REX_SERVER = "kittymux_rex_window", "kittymux_rex_server"


class Line(NamedTuple):
    """One line at the foot of the sidebar. On the compact bar it is the icon, and the words show on hover."""
    icon: str             # "cup" | "laptop"
    text: str
    action: str = ""      # what a click does; "" is not a button
    hint: str = ""        # what the click does, in words, for the compact bar


def _read(*path) -> str:
    try:
        with open(os.path.join(*path), encoding="ascii", errors="replace") as f:
            return f.read(64).strip()
    except OSError:
        return ""


def plugged_in(root: str = "") -> bool:
    """On mains power? The kernel's own files, as logind reads them. A computer with no battery always is."""
    root = root or os.environ.get("KITTYMUX_POWER_SUPPLY") or "/sys/class/power_supply"
    try:
        names = os.listdir(root)
    except OSError:
        return True
    battery = charger = discharging = False
    for name in names:
        if _read(root, name, "scope") == "Device":        # a mouse's battery
            continue
        kind = _read(root, name, "type")
        if kind in ("Mains", "USB"):
            charger = True
            if _read(root, name, "online") == "1":
                return True
        elif kind == "Battery":
            battery = True
            discharging = discharging or _read(root, name, "status") == "Discharging"
    return not battery or not (charger or discharging)


def elsewhere(server: str, hosts=()) -> bool:
    """Does this pane show a program of another computer? It goes on there whatever this one does."""
    if not server:
        return False
    import kittymux_rexclient as client
    sock = client._norm_socket(server)
    for h in hosts:
        if h.endpoint and client._norm_socket(h.endpoint) == sock:
            return h.id != "local"
    import kittymux_ports
    try:
        return kittymux_ports.remote(client.RA.Endpoint.parse(server))
    except ValueError:
        return True


def working_here(boss, verdicts, hosts=()) -> int:
    """Agents at work on this computer: in this kitty's panes, and in local Rex tabs nobody has open."""
    n, shown = 0, set()
    for w in boss.all_windows:
        uv = getattr(w, "user_vars", None) or {}
        if uv.get(REX_WINDOW):
            shown.add(uv[REX_WINDOW])
        if (verdicts.get(str(w.id)) or {}).get("state") == "working":
            n += not elsewhere(uv.get(REX_SERVER) or "", hosts)
    for h in hosts:
        if h.id == "local" and not h.offline:
            n += sum(r.state == "working" and r.id not in shown for s in h.sessions for r in s.rows)
    return n


def words(n: int) -> str:
    return f"Awake until {n} finish" if n != 1 else "Awake until 1 finishes"


def decide(n: int, on: bool, off: bool, plugged: bool, worked_s: float) -> bool:
    """Hold now?"""
    return bool(n and on and not off and plugged and worked_s >= TAKE_AFTER_S)


def lines() -> tuple:
    return _RT.lines


def tick(boss, verdicts, now: float) -> dict:
    """One scan: take or let go, and say so. The tab managers to redraw ({id: manager}), empty while the line stays the same.
    Never raises, and a bug lets go: the scan that carries every agent's state must go on, and a hold must not outlive its reason."""
    try:
        return _tick(boss, verdicts, now)
    except Exception:
        import kittymux_scan
        kittymux_scan._debug()
        hold.release()
        return _show(boss, ())


def _tick(boss, verdicts, now: float) -> dict:
    import kittymux_pxbar
    import kittymux_switches
    on = kittymux_switches.enabled("awake")
    if not on and _RT.since is None and not _RT.lines:
        return {}
    feed = getattr(kittymux_pxbar._S, "rex_feed", None)
    n = working_here(boss, verdicts, feed.hosts() if feed is not None else ()) if on else 0
    if n:
        _RT.seen = now
    elif on and not _RT.off and hold.held(now) and now - _RT.seen < LINGER_S and _RT.power[1]:
        return {}                         # the line stays too: this is still awake
    if not n:
        _RT.since, _RT.off = None, False
    elif _RT.since is None:
        _RT.since = now
    if n and now - _RT.power[0] >= POWER_EVERY_S:
        _RT.power = now, plugged_in()
    plugged = _RT.power[1]
    if decide(n, on, _RT.off, plugged, now - _RT.since if n else 0.0):
        hold.take("idle", now)
    else:
        hold.release()
    line = None
    if n and not _RT.off:
        if not plugged:
            line = Line("laptop", "On battery, sleeps as usual")
        elif hold.held(now):
            line = Line("cup", words(n), LET_GO, "Click to let it sleep")
        elif hold._RT.failed:
            line = Line("laptop", "Cannot stay awake here")
    return _show(boss, (line,) if line else ())


def _show(boss, now_lines) -> dict:
    if now_lines == _RT.lines:
        return {}
    _RT.lines = now_lines
    return {id(tm): tm for tm in boss.os_window_map.values()}


def press(boss, action: str) -> None:
    """A click on the line."""
    if action == LET_GO:
        _RT.off = True
        hold.release()
        import kittymux_scan
        for tm in _show(boss, ()).values():
            kittymux_scan.refresh_bar(tm)
