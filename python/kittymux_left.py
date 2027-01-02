"""Programs still running after their pane was closed: detached on purpose, so kirX did not end them, or it could not (kittymux_ending). The
list is a small file in the state folder; who is gone drops out when it is read. `kirx left` and the palette show it and can end one for good.
Every process is in the file; what was started by another one of the list shows under it, and by itself once that one is gone.

Still running, the card's page, is the one place for everything without a window: these, what is kept in Rex here (kittymux_kept), and
the other terminals of the Rex server."""
from __future__ import annotations

import json
import os
import time

KEEP = 256                       # processes; those that show under another one go first
SERVERS = ("tmux", "screen", "zellij", "dtach", "abduco", "rex", "ssh-agent", "gpg-agent", "dbus-", "systemd", "dirmngr", "keyboxd", "ssh")
# made to outlive a terminal: found by searching, never put in front of you


def path(sdir: str) -> str:
    return os.path.join(sdir, "left-running.json")


def load(sdir: str) -> list[dict]:
    """Who still runs, the newest first, without what another one of them started."""
    rows = _alive(sdir)
    have = {r["pid"] for r in rows}
    return [r for r in rows if r.get("under") not in have]


def _alive(sdir: str) -> list[dict]:
    import kittymux_procs as P
    try:
        with open(path(sdir), encoding="utf-8") as f:
            rows = json.load(f)["left"]
        return [r for r in rows if P.alive(int(r["pid"]), int(r["start"]))]
    except (OSError, ValueError, KeyError, TypeError):
        return []


def add(sdir: str, spared, refused=()) -> None:
    import fcntl
    import kittymux_procs as P
    if not spared and not refused:
        return
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path(sdir) + ".lock", os.O_RDWR | os.O_CREAT, 0o600), "w") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        rows = _alive(sdir)
        have = {r["pid"] for r in rows}
        all_of_them = have | {p.pid for p, _where in [*spared, *refused]}
        new = [{"pid": p.pid, "start": p.start, "name": name_of(p), "where": where, "t": round(time.time()),
                **({"under": p.ppid} if p.ppid in all_of_them else {}), **({"refused": True} if (p, where) in refused else {})}
               for p, where in [*spared, *refused] if not _link(p) and p.pid not in have]
        tmp = f"{path(sdir)}.{os.getpid()}"
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w", encoding="utf-8") as f:
            json.dump({"v": 1, "left": sorted(new + rows, key=lambda r: "under" in r)[:KEEP]}, f)
        os.replace(tmp, path(sdir))


def _link(p) -> bool:
    """The connection to another machine (kittymux_rexssh). The first pane there started it, all of them use it, and it ends by itself."""
    import kittymux_procs as P
    return any(word.endswith("/kittymux_rexkeep.py") or word.startswith("-oControlPath=") and "/kirx-rex/" in word for word in P.command(p.pid))


def name_of(p) -> str:
    """"vite", "tmux": the program, never its arguments (they may hold a secret)."""
    import kittymux_ask
    import kittymux_procs as P
    name = kittymux_ask.program(P.command(p.pid) or [p.name])
    return p.name if name in ("a program", "") else name


def server(row: dict) -> bool:
    return str(row.get("name", "")).startswith(SERVERS)


def _family(roots: set) -> dict:
    """`roots`, each a (pid, start), and what they started, by the same pair. Never somebody who only has the number one of them had."""
    import kittymux_procs as P
    ours, pids = {}, set()
    for p in P.family([pid for pid, _start in roots]).values():                  # parents come first
        if (p.pid, p.start) in roots or p.ppid in pids:
            ours[p.pid, p.start] = p
            pids.add(p.pid)
    return ours


def finish(sdir: str, pid: int, start: int, wait: float = 1.0) -> bool:
    """End one of the list for good, with everything it started. True when all of it is gone; what is not stays in the list."""
    import signal
    import kittymux_procs as P
    row = next((r for r in _alive(sdir) if r["pid"] == pid and r["start"] == start), None)
    if row is None:
        return not P.alive(pid, start)                       # only what is on the list: never a process somebody names
    family = _family({(pid, start)})

    def still() -> set:
        until = time.monotonic() + wait
        while (left := {who for who in family if P.alive(*who)}) and time.monotonic() < until:
            time.sleep(.02)
        return left
    for p in family.values():
        P.send(p, signal.SIGTERM)
        P.send(p, signal.SIGCONT)
    if left := still():
        family.update(_family(left))
        for p in family.values():
            P.send(p, signal.SIGKILL)
        left = still()
        add(sdir, (), [(family[who], row.get("where", "")) for who in left])
    return not left


def items(sdir: str) -> list:
    """The palette's rows."""
    import kittymux_palette as palette
    from kittymux_activity import _age
    out = []
    for r in load(sdir):
        since = _age(max(0, time.time() - r.get("t", 0)))
        it = palette._item("Left running", f"End {r['name']} for good", f"from {r['where']}" if r.get("where") else "", right=since,
                     action={"op": "left-end", "pid": r["pid"], "start": r["start"]})
        it["words"] = "still running background detached kill stop"
        out.append({**it, "extra": True} if server(r) else it)
    return out


def offer(sdir: str) -> list:
    """kirX asks once whether tabs go on when kitty closes: while Rex is there to keep them, and nobody has said yes or no."""
    import kittymux_kept as K
    import kittymux_palette as palette
    import kittymux_switches
    if not kittymux_switches.unanswered("rex-persist", sdir) or K.lacking():
        return []
    group = "Keep tabs running when kitty closes?"
    return [dict(palette._item(group, title, right=right, action={"op": op}), words="rex persist keep", icon=icon) for title, right, op, icon in (
        ("Keep running", "from the next tab on", "kept-on", "start"), ("Not now", "Settings has it too", "kept-off", "remove"))]


def kept_items(views: list) -> list:
    """What runs in Rex without a window (kittymux_kept.alone), by what it runs now, how long it is there, and where: Enter opens it, Delete
    ends it. Whether a shell waits at its prompt is not said, because nobody who watches it could tell us now. Nothing is ended by itself."""
    import kittymux_ask
    import kittymux_kept as K
    import kittymux_palette as palette
    from kittymux_place import clean
    out = []
    for v in views:
        place = clean(K.cwd(v))
        it = palette._item("Kept running", kittymux_ask.program(K.command(v)), age(v), right=palette.middle(os.path.basename(place.rstrip("/")) or "/", 18),
                           action={"op": "rex-block", "session_id": v["session"], "window_id": v.get("window", ""), "block_id": v["block"]})
        it.update(words=f"{place} rex kept shell agent", help=palette.middle(place, 40), stop={"op": "kept-end", "pid": v["pid"], "start": v["start"], "block": v["block"]})
        out.append(it)
    return out


def age(view: dict) -> str:
    from kittymux_journal import human_span
    return human_span(max(0, time.time() - view["since"]))


def page(sdir: str, listing, origin: str) -> list:
    """Still running: what has no window here, kept in Rex, left behind by closed panes, or on the server for another reason.
    `listing()` is `kitty @ ls`."""
    import kittymux_kept as K
    import kittymux_palette as palette
    import kittymux_rexclient as RC
    rows = None
    try:
        data = listing()
        if data:
            rows = RC.running(RC.running_server(data, origin), data)
    except (OSError, ValueError, KeyError, RC.RA.ProtocolError):
        pass
    kept = K.alone(theirs=K.again(rows or []))
    mine = {v["block"] for v in K.views() + kept}
    left = kept_items(kept) + items(sdir) + palette.running_items([r for r in rows or [] if r["block_id"] not in mine])
    return left if left or rows is not None or K.lacking() else [palette._item("Still running", "Could not read the server. Check kirx rex status.")]
