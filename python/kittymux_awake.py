"""Stay awake while agents work: when to hold off idle sleep, and the lines at the foot of the sidebar that say so.

Off until the `awake` switch is turned on. Then the hold (kittymux_hold) is taken only while an agent on THIS computer works
(kittymux_working: every kitty's panes and the local Rex, one list) and the computer is on mains power, and let go a few seconds
after the last one stopped. An agent that waits for you, is out of quota or has finished holds nothing: nothing is running then.

Pressing the line lets go in every kitty (a small file in the state folder) until every agent has stopped once, so it does not
come back by itself a second later. The lid is held only when somebody asked for it in the lid check, for the agents that worked
then (`enrolled`): another one that starts meanwhile is not among them.
"""
import json
import os
import sys
import types
from typing import NamedTuple

import kittymux_hold as hold
import kittymux_working as working

_RT = sys.modules.setdefault("_kittymux_awake_rt", types.SimpleNamespace())
for _name, _value in (("since", None), ("seen", float("-inf")), ("n", 0), ("enrolled", {}), ("at_work", frozenset()), ("power", (0.0, False)), ("rex", (0.0, False)), ("lines", ())):
    if not hasattr(_RT, _name):          # an older version's state survives a reload, without the fields it did not know
        setattr(_RT, _name, _value)
TAKE_AFTER_S = 5.0        # idle sleep is minutes away: a quick reply does not need a process of its own
LINGER_S = 10.0           # between two turns an agent looks finished for a moment. After hours without a key such a gap is enough to fall asleep
POWER_EVERY_S = 5.0
REX_EVERY_S = 30.0
LET_GO, LID, LID_ON = "let-go", "lid", "lid-on"


class Line(NamedTuple):
    """One line at the foot of the sidebar. On the compact bar it is the icon, and the words show on hover."""
    icon: str             # "cup" | "laptop" | "battery"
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


def battery(root: str = "") -> bool:
    """Does this computer run on a battery of its own?"""
    root = root or os.environ.get("KITTYMUX_POWER_SUPPLY") or "/sys/class/power_supply"
    try:
        return any(_read(root, name, "type") == "Battery" and _read(root, name, "scope") != "Device" for name in os.listdir(root))
    except OSError:
        return False


def _off_path() -> str:
    import kittymux_scan
    return os.path.join(kittymux_scan.state_dir(), "awake-let-go.json")


def let_go() -> None:
    """Every kitty here lets go, until no agent works any more. The file names the agents, so one left behind by kitties that are
    gone means nothing."""
    path = _off_path()
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    tmp = f"{path}.{os.getpid()}"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(sorted(_RT.at_work), f)
    os.replace(tmp, path)


def told_to_let_go(present: set) -> bool:
    try:
        with open(_off_path(), encoding="utf-8") as f:
            return not present.isdisjoint(json.load(f))
    except OSError:
        return False
    except (ValueError, TypeError):
        return True


def may_hold_again() -> None:
    try:
        os.unlink(_off_path())
    except OSError:
        pass


def rex_hosts(now: float) -> tuple:
    """What runs in Rex, when there is a Rex. The feed is the sidebar picture's own, or starts here when there is no picture."""
    import kittymux_pxbar
    feed = getattr(kittymux_pxbar._S, "rex_feed", None)
    if not _RT.rex[0] or now - _RT.rex[0] >= REX_EVERY_S:
        import shutil
        _RT.rex = now, os.environ.get("KITTYMUX_REX") != "0" and shutil.which("rex") is not None
    kittymux_pxbar.want_rex(_RT.rex[1])
    return kittymux_pxbar.rex_hosts() if feed is not None or _RT.rex[1] else ()


def words(n: int) -> str:
    return f"Awake until {n} finish" if n != 1 else "Awake until 1 finishes"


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
    import kittymux_lid
    import kittymux_pxbar
    import kittymux_switches
    kittymux_lid.tend(now)
    working.watch(boss, verdicts)
    switch, lid = kittymux_switches.enabled("awake"), kittymux_lid.has_lid()
    if not (switch or lid or _RT.enrolled):
        kittymux_pxbar.want_rex(False)
        hold.release()
        _RT.since, _RT.n, _RT.at_work = None, 0, frozenset()
        return _show(boss, ())
    import kittymux_scan
    hosts = rex_hosts(now)
    agents = working.everyone(boss, verdicts, hosts, kittymux_scan.state_dir())
    here, present = working.here(agents), {a.id for a in agents}
    _RT.at_work = frozenset(a.id for a in here)
    _enrolled(present, any(h.id == "local" for h in hosts), now)
    if here:
        _RT.seen, _RT.n = now, len(here)
        _RT.since = now if _RT.since is None else _RT.since
    between = not here and now - _RT.seen < LINGER_S                # one more turn may come: nothing changes yet
    off = bool(here or between) and told_to_let_go(present)
    if not (here or between) and _RT.since is not None:             # a kitty that saw them work, and now sees them all stopped
        _RT.since = None
        may_hold_again()
    wanted = switch or _RT.enrolled
    if here and now - _RT.power[0] >= POWER_EVERY_S:
        _RT.power = now, plugged_in()
    plugged = _RT.power[1]
    if off:
        _RT.enrolled = {}
    if wanted and plugged and not off and (here and (_RT.enrolled or now - _RT.since >= TAKE_AFTER_S) or between and hold.asked(now)):
        hold.take(hold.LID if _RT.enrolled else hold.IDLE, now)
    else:
        hold.release()
    said, held = [], hold.held(now)
    if wanted and not off and (here or held):
        if not plugged:
            said.append(Line("battery", "On battery, may sleep"))
        elif held:
            said.append(Line("cup", "On with the lid closed" if _RT.enrolled else words(_RT.n), LET_GO, "Click to let it sleep"))
        elif hold._RT.failed:
            said.append(Line("laptop", "Cannot stay awake here"))
    if here and lid and not (held and _RT.enrolled) and kittymux_lid.closes(now, plugged) == kittymux_lid.SLEEPS:
        said.append(Line("laptop", kittymux_lid.line(len(here)), LID, "Click to see what stops"))
    return _show(boss, tuple(said))


def _enrolled(present: set, rex: bool, now: float) -> None:
    """Who the lid is still held for: an agent that works, or stopped only a moment ago and is still there. While Rex does not
    answer (`rex`), one of its terminals gets that moment too."""
    for who, seen in list(_RT.enrolled.items()):
        if who in _RT.at_work:
            _RT.enrolled[who] = now
        elif now - seen >= LINGER_S or who not in present and (rex or not who.startswith("block:")):
            del _RT.enrolled[who]


def _show(boss, now_lines) -> dict:
    if now_lines == _RT.lines:
        return {}
    _RT.lines = now_lines
    return {id(tm): tm for tm in boss.os_window_map.values()}


def press(boss, action: str, who=()) -> None:
    """A click on the line, or on a row of the lid check. `who`: the agents the check listed when it was asked to stay on."""
    import kittymux_scan
    if action == LID:
        window = boss.active_window
        if window is not None:
            boss.run_kitten_with_metadata(os.path.join(os.path.dirname(os.path.realpath(__file__)), "modal-kit.py"), args=("lid",), window=window)
    elif action == LID_ON:
        _RT.enrolled = {str(x): _RT.seen for x in who if str(x) in _RT.at_work}       # the next scan takes the hold
        if _RT.enrolled:
            may_hold_again()
    elif action == LET_GO:
        _RT.enrolled = {}
        try:
            let_go()
        finally:
            hold.release()
            for tm in _show(boss, ()).values():
                kittymux_scan.refresh_bar(tm)
