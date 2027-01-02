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

_RT = sys.modules.setdefault("_kittymux_lid_rt", types.SimpleNamespace())
for _name, _value in (("lid", None), ("proc", None), ("asked", 0.0), ("plugged", None), ("answer", "")):
    if not hasattr(_RT, _name):          # an older version's state survives a reload, without the fields it did not know
        setattr(_RT, _name, _value)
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


def tend(now: float) -> None:
    """Read and reap the question that is out, whether or not anybody still wants the answer."""
    p = _RT.proc
    if p is not None and p.poll() is not None:
        out = p.stdout.read()             # a few lines: they fit the pipe, and its writer is gone
        p.stdout.close()
        _RT.proc, _RT.answer = None, verdict(out, bool(_RT.plugged)) if p.returncode == 0 else UNKNOWN
    elif p is not None and now - _RT.asked > KILL_S:
        p.kill()


def closes(now: float, plugged: bool) -> str:
    """The last answer, asking again when it is old or the plug moved. "" until the first one is in."""
    if not has_lid():
        return NO_LID
    tend(now)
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
SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "nu", "xonsh", "elvish", "tcsh", "csh", "pwsh", "login", "sudo", "ssh", "mosh-client"}
REX_UNKNOWN, KITTY_UNKNOWN = "Rex on this computer", "A kitty window"


def look(boss, now: float) -> dict:
    """What this kitty knows, for the card and `kirx lid`: the agents (kittymux_working's list, as the hold sees it), and the other
    programs in its own panes. JSON."""
    import kittymux_agents as agents
    import kittymux_awake as awake
    import kittymux_cards
    import kittymux_hold as hold
    import kittymux_modal
    import kittymux_panecwd
    import kittymux_rex
    import kittymux_scan
    import kittymux_working as working
    hosts, verdicts = awake.rex_hosts(now), kittymux_scan._RT.verdicts
    found, blocks, programs, titles = working.everyone(boss, verdicts, hosts, kittymux_scan.state_dir()), working.blocks_of(hosts), [], {}
    for w in boss.all_windows:
        uv = getattr(w, "user_vars", None) or {}
        if (verdicts.get(str(w.id)) or {}).get("agent"):
            tab = w.tabref()
            titles[w.id] = str(getattr(tab, "title", "") or ""), os.path.basename(kittymux_panecwd.cwd(w.child).rstrip("/"))
        if not uv.get(working.REX_SERVER) and kittymux_modal.modal_kind_of(w) is None:      # a Rex pane's program is asked of Rex
            name = program(agents.command_argv(kittymux_cards.foreground(w.child)[0])[0])
            if name:
                programs.append(name)
        elif uv.get(working.REX_SERVER) and uv.get(working.REX_BLOCK) not in blocks and not working.machine_of(uv, hosts, blocks):
            programs.append("a Rex terminal")
    rows = [a._replace(title=titles[a.w][0] or a.title, folder=a.folder or titles[a.w][1]) if a.pid == os.getpid() and a.w in titles else a for a in found]
    return {"ours": hold.held(now) and hold._RT.what == hold.LID, "plugged": awake.plugged_in(), "agents": [a._asdict() for a in rows], "programs": programs,
            "lost": [kittymux_rex.machine(h.id, h.label) for h in hosts if h.offline and h.id != "local"]}


def program(argv) -> str:
    """The name to show for a program that would stop, "" for a shell or an agent (agents are counted from their state)."""
    import kittymux_agents
    name = os.path.basename(argv[0]).lstrip("-") if argv else ""
    return "" if not name or name in SHELLS or name in ("kitty", "kitten") or kittymux_agents.agent_in(list(argv), {}) else name


def merge(looks: list, others: list, rex: tuple, lid: str, plugged: bool) -> dict:
    """Every kitty's `look` (None: it did not answer), the published rows of the kitties, this computer's Rex terminals
    (kittymux_rex.inventory) and what the lid does: who stops, who carries on, and what nobody could tell."""
    import kittymux_agents
    import kittymux_working as working
    answers, (terminals, whole) = [x for x in looks if x], rex
    away = {b.id for b, _argv, elsewhere in terminals if elsewhere}
    agents = working.join(*([working.Agent(**a) for a in x["agents"]] for x in answers), others, (working.of_block(b, working.SOMEWHERE * (b.id in away)) for b, *_ in terminals))
    agents = [a._replace(machine=a.machine or working.SOMEWHERE) if a.id in away else a for a in agents]
    programs = [name for x in answers for name in x["programs"] if whole is False or name != "a Rex terminal"]
    programs += [name for _b, argv, elsewhere in terminals if not elsewhere and (name := program(argv))]
    unknown = [KITTY_UNKNOWN] * (len(looks) - len(answers)) + ([] if whole else [REX_UNKNOWN])
    known = {a.id for a in agents if a.state}                # an agent in Rex that tells nobody how it is doing
    unknown += [f"{name} in Rex" for b, argv, elsewhere in terminals if not elsewhere and b.id not in known and (name := kittymux_agents.agent_in(argv))]
    return {"ours": (ours := any(x["ours"] for x in answers)), "plugged": plugged, "lid": STAYS if ours else lid, "programs": programs, "unknown": unknown,
            "lost": sorted({name for x in answers for name in x["lost"]}), "stop": [a._asdict() for a in working.here(agents)],
            "on": [a._asdict() for a in agents if a.machine and a.state in ("working", "waiting", "limited")]}


def headline(d: dict) -> str:
    """The whole answer in one sentence. What could not be asked is never counted as nothing, and a computer that did not answer is said."""
    n, m, lost = len(d["stop"]), len(d["programs"]), d["lost"]     # the rows name them; the title has to fit
    what = f"{n} agent{'s' * (n != 1)}" if n else f"{m} program{'s' * (m != 1)}" if m else ""
    when = "if you close the lid" if d["lid"] == SLEEPS else "if this computer sleeps"
    said = ("Closing the lid stops nothing" if d["lid"] == STAYS else
            f"{'At least ' * bool(d['unknown'])}{what} stop{'s' * ((n or m) == 1)} {when}" if what else
            f"Cannot tell what stops {when}" if d["unknown"] else f"Nothing here stops {when}")
    return f"{said}. {len(lost)} computer{'s' * (len(lost) != 1)} did not answer" if lost else said


def items(d: dict, sdir: str | None = None) -> list:
    """The page's rows."""
    import kittymux_pages as PG
    import kittymux_palette as P
    marks = {"working": ("…", "calm"), "waiting": ("●", "warm"), "limited": ("●", "warm")}
    go = lambda r: {"op": "jump", "pid": r["pid"], "w": str(r["w"])} if r["pid"] else {}          # noqa: E731
    out = []
    for group, rows in (("Running here" if d["lid"] == STAYS else "Stop", d["stop"]), ("On another computer", d["on"])):
        for r in rows:
            out.append(dict(P._item(group, r["title"] or "An agent", " · ".join(x for x in (r["folder"], r["machine"]) if x), marks[r["state"]], r["agent"], action=go(r)),
                            state=r["state"]))
        if rows is d["stop"] and d["programs"]:
            n, names = len(d["programs"]), list(dict.fromkeys(d["programs"]))
            out.append(P._item(group, f"{n} other program{'s' * (n != 1)}", ", ".join(names[:3]) + (f" and {len(names) - 3} more" if len(names) > 3 else "")))
    out += [P._item("Cannot tell", name, "No answer") for name in d["unknown"]] + [P._item("Cannot tell", name, "No link") for name in d["lost"]]
    out += [dict(it, group="This computer") for it in PG.settings(sdir) if it["action"]["id"] == "awake"]
    if d["ours"]:
        out.append(P._item("This computer", "Sleep again when the lid closes", action={"op": "awake", "do": "let-go"}))
    elif d["lid"] == SLEEPS and (runs := [r["run"] for r in d["stop"] if r["run"]]):
        it = P._item("This computer", "Stay on with the lid closed", "", right="" if d["plugged"] else "Plug it in first",
                     action={"op": "awake", "do": "lid-on", "for": runs} if d["plugged"] else {})
        which = "these agents finish" if len(runs) == len(d["stop"]) else f"{len(runs)} of these {len(d['stop'])} agents finish"
        out.append(dict(it, help=f"Until {which}, while it is plugged in and this kitty is open."))
    return out
