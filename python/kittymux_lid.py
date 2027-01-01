"""What closing the lid would do here, asked of the computer and never guessed.

logind decides: not at all with an outside display or a dock that is set to be ignored, and differently on mains power. It is asked
with one `busctl` at a time, started by one scan and read by a later one, so kitty never waits for it. A computer without a lid is
never asked. When another program (a desktop's power manager) has taken the lid over, the answer is "unknown" and nothing is said.
"""
import json
import os
import subprocess
import sys
import types

_RT = sys.modules.setdefault("_kittymux_lid_rt", types.SimpleNamespace(lid=None, proc=None, asked=0.0, plugged=None, answer=""))
EVERY_S = 15.0           # a cable or a display is rarely pulled, and never while nobody looks
KILL_S = 5.0
SLEEPS, STAYS, UNKNOWN, NO_LID = "sleeps", "stays", "unknown", "no lid"
ASK = ("busctl", "--json=short", "get-property", "org.freedesktop.login1", "/org/freedesktop/login1", "org.freedesktop.login1.Manager",
       "Docked", "HandleLidSwitch", "HandleLidSwitchDocked", "HandleLidSwitchExternalPower", "BlockInhibited")
SLEEPING = {"sleep", "suspend", "hibernate", "hybrid-sleep", "suspend-then-hibernate", "poweroff", "halt", "reboot", "kexec"}


def _has(root: str) -> bool:
    """A lid switch (SW_LID, bit 0, what logind listens to) and a battery: some desktop boards report a lid they do not have."""
    import kittymux_awake
    try:
        names = os.listdir(root)
    except OSError:
        return False
    for name in names:
        try:
            if name.startswith("input") and int(kittymux_awake._read(root, name, "capabilities", "sw").split()[-1], 16) & 1:
                return kittymux_awake.battery()
        except (IndexError, ValueError):
            pass
    return False


def has_lid() -> bool:
    if _RT.lid is None:                   # it does not grow one while kitty runs
        _RT.lid = _has(os.environ.get("KITTYMUX_INPUT") or "/sys/class/input")
    return _RT.lid


def verdict(text: str, plugged: bool) -> str:
    """logind's own order (button_lid_switch_handle_action): docked or an outside display, then mains, then the rest."""
    try:
        docked, lid, when_docked, on_mains, blocked = (json.loads(line)["data"] for line in text.splitlines())
    except (ValueError, KeyError, TypeError):
        return UNKNOWN
    if "handle-lid-switch" in str(blocked).split(":"):
        return UNKNOWN
    return SLEEPS if (when_docked if docked else on_mains if plugged and on_mains else lid) in SLEEPING else STAYS


def closes(now: float, plugged: bool) -> str:
    """The last answer, asking again when it is old or the plug moved. "" until the first one is in."""
    if not has_lid():
        return NO_LID
    p = _RT.proc
    if p is not None and p.poll() is not None:
        out = p.stdout.read()             # a few lines: they fit the pipe, and its writer is gone
        p.stdout.close()
        _RT.proc, _RT.answer = None, verdict(out, bool(_RT.plugged)) if p.returncode == 0 else UNKNOWN
    elif p is not None and now - _RT.asked > KILL_S:
        p.kill()
    if _RT.proc is None and (now - _RT.asked >= EVERY_S or plugged != _RT.plugged or not _RT.asked):
        _RT.asked, _RT.plugged = now, plugged
        try:
            _RT.proc = subprocess.Popen(ASK, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, text=True, cwd="/")
        except OSError:
            _RT.answer = UNKNOWN
    return _RT.answer


def ask_now(plugged: bool) -> str:
    """The same question, waited for: for a command line, never inside kitty."""
    if not has_lid():
        return NO_LID
    try:
        r = subprocess.run(ASK, stdin=subprocess.DEVNULL, capture_output=True, text=True, timeout=KILL_S, cwd="/")
    except (OSError, subprocess.SubprocessError):
        return UNKNOWN
    return verdict(r.stdout, plugged) if r.returncode == 0 else UNKNOWN


def line(n: int) -> str:
    return f"{n} stop{'s' * (n == 1)} if the lid closes"


# ── the lid check ─────────────────────────────────────────────────────────────

def look(boss, now: float) -> dict:
    """What only this kitty knows, for the card and `kirx lid`. JSON."""
    import kittymux_agents as agents
    import kittymux_awake as awake
    import kittymux_cards
    import kittymux_hold as hold
    import kittymux_modal
    import kittymux_pxbar
    import kittymux_rex
    import kittymux_scan
    plugged = awake.plugged_in()
    feed = getattr(kittymux_pxbar._S, "rex_feed", None)
    hosts = feed.hosts() if feed is not None else ()
    names = {h.id: kittymux_rex.machine(h.id, h.label) for h in hosts}
    away, shown, programs = {}, set(), []
    for w in boss.all_windows:
        uv = getattr(w, "user_vars", None) or {}
        if uv.get(awake.REX_WINDOW):
            shown.add(uv[awake.REX_WINDOW])
        if awake.elsewhere(uv.get(awake.REX_SERVER) or "", hosts):
            away[str(w.id)] = next((names[h.id] for h in hosts if h.endpoint and h.endpoint == uv[awake.REX_SERVER]), "")
        elif not uv.get(awake.REX_SERVER) and not (kittymux_scan._RT.verdicts.get(str(w.id)) or {}).get("agent") and kittymux_modal.modal_kind_of(w) is None:
            cmd, _shift = agents.command_argv(kittymux_cards.foreground(w.child)[0])
            name = os.path.basename(cmd[0]).lstrip("-") if cmd else ""
            if name and name not in SHELLS and name not in ("kitty", "kitten") and not agents.agent_in(cmd, uv):
                programs.append(name)
    rows = [{"title": r.title, "folder": r.folder, "state": r.state, "host": "" if h.id == "local" else names[h.id]}
            for h in hosts if not h.offline for s in h.sessions for r in s.rows if r.id not in shown and r.state in ("working", "waiting")]
    held = hold.held(now)
    return {"ours": held and hold._RT.what != "idle", "plugged": plugged, "away": away, "programs": programs, "rex": rows, "lost": [names[h.id] for h in hosts if h.offline and h.id != "local"]}


SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "nu", "xonsh", "elvish", "tcsh", "csh", "pwsh", "login", "sudo", "ssh", "mosh-client"}


def merge(here: dict, windows: list, pid: int, lid: str) -> dict:
    """`look`, every kitty's agents (kirx activity) and what the lid does: who stops, who carries on."""
    stop, on = [], []
    for w in windows:
        if w.get("state") not in ("working", "waiting", "limited"):
            continue
        row = {"title": w.get("tab") or w.get("agent") or "agent", "folder": os.path.basename(str(w.get("cwd") or "").rstrip("/")), "state": w["state"],
               "agent": w.get("agent") or "", "host": "", "pid": w.get("pid"), "w": w.get("w")}
        if w.get("pid") == pid and str(w.get("w")) in here["away"]:
            on.append(dict(row, host=here["away"][str(w["w"])]))
        elif w["state"] == "working":
            stop.append(row)
    for r in here["rex"]:
        if r["host"]:
            on.append(r)
        elif r["state"] == "working":
            stop.append(r)
    return {k: here[k] for k in ("ours", "plugged", "programs", "lost")} | {"lid": STAYS if here["ours"] else lid, "stop": stop, "on": on}


def headline(d: dict) -> str:
    """The whole answer in one sentence."""
    n, m = len(d["stop"]), len(d["programs"])
    what = f"{n} agent{'s' * (n != 1)}" if n else f"{m} program{'s' * (m != 1)}" if m else ""
    if d["lid"] == STAYS:
        return "Closing the lid stops nothing"
    when = "if you close the lid" if d["lid"] == SLEEPS else "if this computer sleeps"
    return f"{what} stop{'s' * ((n or m) == 1)} {when}" if what else f"Nothing here stops {when}"


def items(d: dict, sdir: str | None = None) -> list:
    """The page's rows."""
    import kittymux_pages as PG
    import kittymux_palette as P
    marks = {"working": ("…", "calm"), "waiting": ("●", "warm"), "limited": ("●", "warm")}
    go = lambda r: {"op": "jump", "pid": r["pid"], "w": str(r["w"])} if r.get("pid") else {}          # noqa: E731
    out = []
    for group, rows in (("Running here" if d["lid"] == STAYS else "Stop", d["stop"]), ("On another computer", d["on"])):
        for r in rows:
            out.append(dict(P._item(group, r["title"], " · ".join(x for x in (r["folder"], r["host"]) if x), marks[r["state"]], r.get("agent") or "", action=go(r)),
                            state=r["state"]))
        if rows is d["stop"] and d["programs"]:
            n, names = len(d["programs"]), list(dict.fromkeys(d["programs"]))
            out.append(P._item(group, f"{n} other program{'s' * (n != 1)}", ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")))
    out += [P._item("Cannot tell", name, "No link") for name in d["lost"]]
    out += [dict(it, group="This computer") for it in PG.settings(sdir) if it["action"]["id"] == "awake"]
    if d["ours"]:
        out.append(P._item("This computer", "Sleep again when the lid closes", action={"op": "awake", "do": "let-go"}))
    elif d["lid"] == SLEEPS and d["stop"]:
        it = P._item("This computer", "Stay on with the lid closed", "", right="" if d["plugged"] else "Plug it in first",
                     action={"op": "awake", "do": "lid-on"} if d["plugged"] else {})
        out.append(dict(it, help="Until these agents finish, and only while it is plugged in."))
    return out
