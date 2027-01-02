"""The agents at work on this computer: ONE list for the line at the foot of the sidebar, the hold on sleep and the lid check.

It joins three sources: the panes of this kitty (the scanner's verdicts), the panes of every other kitty (their rows in agents.json)
and the terminals of the local Rex server, open somewhere or not. A terminal that shows in two places is one agent, by its block id.
An agent that runs on another computer is listed with that computer's name and never counts as work here.

`id` is the terminal, `run` the process in it: its number and when it started. What was asked for one run never goes to the next.
"""
from __future__ import annotations

import os
import sys
import time
import types
from typing import NamedTuple

_RT = sys.modules.setdefault("_kittymux_working_rt", types.SimpleNamespace())
if not hasattr(_RT, "file"):          # a reload keeps what is there
    _RT.file = None, ()
# kittymux_rexclient's VAR_WINDOW, VAR_SERVER and VAR_BLOCK. Importing that module takes 0.2 s, which kitty must not spend on a pane without Rex.
REX_WINDOW, REX_SERVER, REX_BLOCK = "kittymux_rex_window", "kittymux_rex_server", "kittymux_rex_block"
SOMEWHERE = "Another computer"
ORDER = ("working", "waiting", "error", "done")      # of several reports in one Rex terminal, the one that counts


class Agent(NamedTuple):
    id: str
    state: str
    title: str = ""
    folder: str = ""
    agent: str = ""
    machine: str = ""     # "" is this computer
    pid: int = 0          # the kitty and the pane to go to; 0 when no pane shows it
    w: int = 0
    run: str = ""         # "" when nobody can tell which process it is


def run_of(pid) -> str:
    """One process, and no later one that got its number: "<pid>.<when it started>". "" for none, or one that has ended."""
    try:
        with open(f"/proc/{int(pid)}/stat", "rb") as f:
            rest = f.read().rpartition(b")")[2].split()
        return "" if rest[0] in (b"Z", b"X") else f"{int(pid)}.{int(rest[19])}"
    except (OSError, ValueError, TypeError, IndexError):
        return ""


def alive(run: str) -> bool:
    return bool(run) and run_of(run.partition(".")[0]) == run


def elsewhere(server: str, hosts=()) -> bool:
    """Does this Rex server run on another computer?"""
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


def blocks_of(hosts) -> dict:
    """{block id: (block, the other computer it runs on or "")}. The block itself says where its program runs: a server can run one on
    any of its hosts. Without that, it is where the server is."""
    ours = next((h.machine for h in hosts if h.id == "local"), "")
    if not hosts:
        return {}
    import kittymux_rex
    names = {h.machine: kittymux_rex.machine(h.id, h.label) for h in hosts if h.machine}
    out = {}
    for h in hosts:
        if h.offline:
            continue                          # its last known rows are news from before
        for b in (b for s in h.sessions for b in s.terminals):
            here = b.machine == ours if ours and b.machine else h.id == "local"
            out[b.id] = b, "" if here else names.get(b.machine) or (kittymux_rex.machine(h.id, h.label) if h.id != "local" else SOMEWHERE)
    return out


def machine_of(uv: dict, hosts, blocks: dict | None = None) -> str:
    """The other computer this pane's program runs on, or ""."""
    if not uv.get(REX_SERVER):
        return ""
    known = (blocks_of(hosts) if blocks is None else blocks).get(uv.get(REX_BLOCK))
    if known is not None:
        return known[1]
    if not elsewhere(uv[REX_SERVER], hosts):
        return ""
    import kittymux_rex
    return next((kittymux_rex.machine(h.id, h.label) for h in hosts if h.endpoint and h.endpoint == uv[REX_SERVER]), SOMEWHERE)


def pane_run(window) -> str:
    """The process of the agent in this pane, as the last scan found it. "" in a pane that shows Rex: the terminal there knows."""
    return run_of(getattr(window, "_kirx_agent", 0))


def place(window) -> dict:
    """What this pane's row in agents.json says of the run and of where it is, for the other kitties' list."""
    import kittymux_pxbar
    uv, feed = getattr(window, "user_vars", None) or {}, getattr(kittymux_pxbar._S, "rex_feed", None)
    return {"run": pane_run(window), "block": uv.get(REX_BLOCK) or "", "machine": machine_of(uv, feed.hosts() if feed is not None else ())}


def others(sdir: str, now: float | None = None) -> tuple:
    """The rows of every other kitty that is alive and still scanning. The file is read only when it changed."""
    import kittymux_agentsnap as snap
    path, me = snap.path_for(sdir), os.getpid()
    try:
        sig = snap.file_signature(path, os.stat(path))
    except OSError:
        return ()
    if _RT.file[0] != sig:
        rows = snap._read(path).get("agents")
        _RT.file = sig, tuple(r for r in rows if isinstance(r, dict)) if isinstance(rows, list) else ()
    now, alive = time.time() if now is None else now, {}
    out = []
    for r in _RT.file[1]:
        pid = snap._pid(r.get("kitty_pid"))
        if pid is None or pid == me or not isinstance(r.get("window_id"), int) or not snap._keep(r, me, lambda p: alive.setdefault(p, snap._alive(p)), now):
            continue
        folder = os.path.basename(str(r.get("cwd") or "").rstrip("/"))
        out.append(Agent(str(r.get("block") or "") or f"w{pid}.{r['window_id']}", str(r.get("state") or ""), str(r.get("tab_title") or r.get("title") or ""),
                         folder, str(r.get("agent") or ""), str(r.get("machine") or ""), pid, r["window_id"], str(r.get("run") or "")))
    return tuple(out)


def _own(boss, verdicts, hosts, blocks) -> list:
    out, pid = [], os.getpid()
    for w in boss.all_windows:
        v = verdicts.get(str(w.id)) or {}
        if not (v.get("state") or v.get("agent")):
            continue
        uv = getattr(w, "user_vars", None) or {}
        out.append(Agent(uv.get(REX_BLOCK) or f"w{pid}.{w.id}", v.get("state") or "", "", "", v.get("agent") or "", machine_of(uv, hosts, blocks), pid, w.id, pane_run(w)))
    return out


def join(*lists) -> list:
    """One agent once. Work seen anywhere is work; a pane to go to is kept."""
    out: dict[str, Agent] = {}
    for a in (a for some in lists for a in some if a.state or a.agent):
        was = out.get(a.id)
        if was is None:
            out[a.id] = a
            continue
        state = "working" if "working" in (was.state, a.state) else was.state or a.state
        keep = was if was.pid or not a.pid else a
        rest = a if keep is was else was
        out[a.id] = keep._replace(state=state, title=keep.title or rest.title, folder=keep.folder or rest.folder, agent=keep.agent or rest.agent, run=keep.run or rest.run)
    return list(out.values())


def of_block(b, machine: str) -> Agent:
    """What a Rex terminal (kittymux_rex.Block) comes to: its most pressing report, of two the one that runs longer. A report whose
    process on this computer has ended says nothing any more."""
    best = None
    for state, app, pid in b.records:
        run = "" if machine else run_of(pid)
        if state in ORDER and (run or machine or not pid):
            rank = ORDER.index(state), int(run.partition(".")[2] or 0)
            best = min(best or (rank, state, app, run), (rank, state, app, run))
    _rank, state, app, run = best or (None, "", "", "")
    return Agent(b.id, state, b.title, b.folder, app, machine, run=run)


def everyone(boss, verdicts, hosts=(), sdir: str = "") -> list:
    """Every agent any kitty or Rex here knows of, on whichever computer it runs."""
    blocks = blocks_of(hosts)
    return join(_own(boss, verdicts, hosts, blocks), others(sdir) if sdir else (), (of_block(b, m) for b, m in blocks.values()))


def here(agents) -> list:
    """Those that would stop if this computer slept."""
    return [a for a in agents if a.state == "working" and not a.machine]
