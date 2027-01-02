"""Memory and CPU of one pane, on Linux, when Activity or its JSON asks. The scanner never samples.

CPU is the work done since the previous reading, which another process took (each refresh is a new `kirx activity --json`), so the last
counters of each pane wait in `resources.json` in the state folder: numbers only, mode 0600. A first reading has memory and no CPU."""
from __future__ import annotations

import json
import os
import re
import time

PROC, CGROUP = "/proc", "/sys/fs/cgroup"
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")
NAME = "resources.json"
AGAIN_S = 1.0         # a second reader inside this time gets the last answer: a shorter interval only shows noise
KEEP_S = 60.0         # an older reading says what the pane did back then, not now
KEEP_PANES = 512
MAX_STATE_BYTES = 1_000_000
# Clients whose real workload lives in another server or nested terminal: naming the client is more honest than tiny or doubled numbers.
CLIENTS = frozenset({"tmux", "screen", "zellij"})
CLIENT_LABELS = {
    "kitty": "nested kitty",
    "tmux": "tmux client",
    "rex": "Rex client",
    "screen": "screen client",
    "zellij": "zellij client",
}


def _clock() -> float:
    """Monotonic seconds since boot, matching /proc/<pid>/stat starttime even across system suspend."""
    return time.clock_gettime(time.CLOCK_BOOTTIME) if hasattr(time, "CLOCK_BOOTTIME") else time.monotonic()


def attached(argv) -> str | None:
    """Name of the multiplexer or nested terminal client in `argv`, or None."""
    words = [str(a) for a in argv or ()]
    i = 0
    if words and os.path.basename(words[0]) == "env":
        i = 1
        while i < len(words):
            if words[i] in ("-u", "-C"):
                i += 2
            elif words[i].startswith("-") or "=" in words[i]:
                i += 1
            else:
                break
    words = words[i:]
    if not words:
        return None
    first = os.path.basename(words[0]).split(":")[0]
    if first in CLIENTS:
        return first
    if first == "kitty" and (len(words) == 1 or (words[1] != "@" and not words[1].startswith("+"))):
        return "kitty"
    if first == "kirx-rex-attach":
        return "rex"
    idx = 1 if first.startswith("python") and len(words) > 1 else 0
    exe = os.path.basename(words[idx])
    if exe in ("rex", "kirx", "kittymux") and "attach" in words[idx + 1:]:
        if exe == "rex" or (idx + 1 < len(words) and words[idx + 1] == "rex"):
            return "rex"
    return None


def _read(path, limit=0):
    with open(path, "rb") as f:
        return f.read(limit) if limit else f.read()


def _stat(pid):
    """(parent, start, own CPU seconds, waited children's CPU seconds, resident bytes, is_zombie)"""
    # comm can contain spaces, closing parentheses and even newlines.
    f = _read(f"{PROC}/{pid}/stat").rsplit(b") ", 1)[1].split()
    return int(f[1]), int(f[19]), (int(f[11]) + int(f[12])) / HZ, (int(f[13]) + int(f[14])) / HZ, int(f[21]) * PAGE, f[0] == b"Z"


def _pss(pid, rss, zombie) -> int:
    """Proportional set size in bytes so shared memory is never counted twice; falls back to RSS when unreadable."""
    if zombie:
        return 0
    try:
        for line in _read(f"{PROC}/{pid}/smaps_rollup").splitlines():
            if line.startswith(b"Pss:"):
                return int(line.split()[1]) * 1024
        return 0
    except ProcessLookupError:
        return 0
    except FileNotFoundError:
        return rss if os.path.exists(f"{PROC}/{pid}") else 0
    except (OSError, ValueError, IndexError):
        return rss


def _scope_path(kitty_pid, root) -> str | None:
    """Path to the pane's systemd scope in CGROUP, or None."""
    try:
        lines = _read(f"{PROC}/{root}/cgroup").decode("utf-8", "replace").splitlines()
    except OSError:
        return None
    for line in lines:
        parts = line[4:].split("/") if line.startswith("0::/") else []
        if ".." in parts:
            return None
        for n in range(len(parts), 0, -1):
            if re.fullmatch(rf"kitty-{kitty_pid}-[0-9]+\.scope", parts[n - 1]):
                return "/".join([CGROUP, *parts[:n]])
    return None


def _scope_clean(path, root, exclude) -> bool:
    """True only when every live process in `path/cgroup.procs` descends from `root` and none belongs to `exclude`. The counters hold the
    groups inside the scope as well, and cgroup.procs does not list what runs in those: with any, the tree is the reading."""
    try:
        pids = [int(tok) for tok in _read(path + "/cgroup.procs").split()]
        groups = _read(path + "/cgroup.stat").split()
    except (OSError, ValueError):
        return False
    if root not in pids or groups[:2] != [b"nr_descendants", b"0"]:
        return False
    inside = {root}
    for pid in pids:
        if pid in exclude:
            return False
        cur, chain = pid, set()
        while cur not in inside:
            if cur <= 1 or cur in exclude or cur in chain:
                return False
            chain.add(cur)
            try:
                cur = _stat(cur)[0]
            except (FileNotFoundError, ProcessLookupError):
                chain.clear()
                break
            except (OSError, IndexError, ValueError):
                return False
        inside.update(chain)
    return True


def _scope(path, root, exclude):
    """(memory, CPU seconds) of a verified pane-only systemd scope, or None."""
    if not path or not _scope_clean(path, root, exclude):
        return None
    try:
        stat = dict(row.split()[:2] for row in _read(path + "/memory.stat").decode().splitlines() if len(row.split()) >= 2)
        cpu = dict(row.split()[:2] for row in _read(path + "/cpu.stat").decode().splitlines() if len(row.split()) >= 2)
        # Files read once and not needed since are not the pane's: the kernel drops them first.
        memory = int(_read(path + "/memory.current")) - int(stat["inactive_file"])
        return max(0, memory), int(cpu["usage_usec"]) / 1e6
    except (OSError, ValueError, KeyError):
        return None


def _tree(root, root_stat, exclude=()):
    """(PSS memory, {pid: [start, own seconds, waited children's seconds]}) of the pane's process and everything below it."""
    memory, cpu = 0, {}
    todo, seen = [(root, root_stat)], {root}
    while todo:
        pid, (_, start, own, kids, rss, zombie) = todo.pop()
        cpu[str(pid)] = [start, own, kids]
        memory += _pss(pid, rss, zombie)
        if zombie:
            continue
        try:
            tasks = os.listdir(f"{PROC}/{pid}/task")
        except OSError:
            continue
        for task in tasks:
            try:
                children = [int(tok) for tok in _read(f"{PROC}/{pid}/task/{task}/children").split()]
            except (OSError, ValueError):
                continue
            for child in children:
                if child in seen or child in exclude:
                    continue
                seen.add(child)
                try:
                    stat = _stat(child)
                except (OSError, IndexError, ValueError):
                    continue
                if stat[0] == pid:
                    todo.append((child, stat))
    return memory, cpu


def snapshot(kitty_pid, root, *, exclude=(), scope_path=None, kept=None) -> dict | None:
    """The counters now. `root` is the pane's child PID in kitty @ ls, or the program of a tab kept in Rex, which is Rex's child and began
    at `kept`. Never charge kitty's own scope or shared helpers."""
    if not all(type(n) is int and n > 0 for n in (kitty_pid, root)):
        return None
    try:
        stat = _stat(root)
        if stat[1] != kept if kept else stat[0] != kitty_pid:
            return None
        path = _scope_path(kitty_pid, root) if scope_path is None else scope_path
        t = _clock()                    # before the walk: whatever starts while it runs is new to the next reading
        scoped = _scope(path, root, exclude) if path else None
        memory, cpu = scoped or _tree(root, stat, exclude)
        return {"t": t, "start": stat[1], "memory": memory, "cpu": cpu}
    except (OSError, IndexError, ValueError):
        return None


def percent(first, last) -> float | None:
    """CPU between two readings of one pane, 100 for one full core; None when they do not belong together."""
    elapsed = last["t"] - first["t"]
    a, b = first["cpu"], last["cpu"]
    if first["start"] != last["start"] or type(a) is not type(b) or elapsed <= 0:
        return None
    if isinstance(a, dict):
        # A finished child's time moves to the parent that waited for it, so the tree's total keeps it. What left the tree without a wait
        # takes its time along: then the processes that are there still say what they did. An older process that joined the tree brings no work.
        since = int(first["t"] * HZ)                            # a start is a whole tick, rounded down
        twice = {pid for pid, (start, _, _) in b.items() if a.get(pid, [None])[0] == start}
        new = sum(own + kids for pid, (start, own, kids) in b.items() if pid not in twice and start >= since)
        total = new + sum(b[pid][1] + b[pid][2] for pid in twice) - sum(own + kids for _, own, kids in a.values())
        stayed = new + sum(max(0.0, b[pid][1] - a[pid][1]) for pid in twice)
        seconds = max(total, stayed)
    else:
        seconds = b - a
        if seconds < 0:
            return None
    return round(min(100 * seconds / elapsed, 100.0 * (os.cpu_count() or 1)), 1)


def _load(path, now) -> dict:
    try:
        raw = _read(path, MAX_STATE_BYTES + 1)
        if len(raw) > MAX_STATE_BYTES:
            return {}
        panes = json.loads(raw)["panes"]
        return {k: v for k, v in panes.items()
                if 0 <= now - v["t"] <= KEEP_S and type(v["start"]) is int
                and isinstance(v["cpu"], (dict, int, float)) and not isinstance(v["cpu"], bool)}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _save(path, panes) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({"panes": panes}, f)
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def sample(panes, state_dir, others=()) -> dict:
    """Map (kitty PID, window ID) -> child PID or client name to readings. Never waits. `others`: kitties that are open too; one may run
    inside one of these panes, and what it runs is not that pane's."""
    path = os.path.join(state_dir, NAME)
    result, changed = {}, False
    live = {}
    for key, root in panes.items():
        if isinstance(root, str) and root in CLIENT_LABELS:
            result[key] = {"source": "client", "client": root, "memory_bytes": None, "cpu_percent": None}
        elif type(root) is int and root > 0 and isinstance(key, tuple) and len(key) == 2 and type(key[0]) is int and key[0] > 0:
            live[key] = root
    if not live:
        return result
    import kittymux_kept
    views = [v for v in kittymux_kept.views() if v["alive"]]
    kept = {(v["kitty"], int(v["env"].get("KITTY_WINDOW_ID") or 0)): v for v in views if v["shown"]}
    live.update({key: kept[key]["pid"] for key in live if key in kept})
    known = _load(path, _clock())
    all_pids = {*others, *(k[0] for k in live), *(v["pid"] for v in views)} | set(live.values())      # Rex may run in one of these panes
    scopes = {key: "" if key in kept else _scope_path(key[0], root) for key, root in live.items()}    # a kept one is in the server's
    counts: dict[str, int] = {}
    for sp in scopes.values():
        if sp:
            counts[sp] = counts.get(sp, 0) + 1
    for key, root in live.items():
        sp = scopes[key]
        last = snapshot(key[0], root, exclude=all_pids - {root}, scope_path="" if (not sp or counts.get(sp, 0) > 1) else sp,
                        kept=kept[key]["start"] if key in kept else None)
        if last is None:
            continue
        name = f"{key[0]}:{key[1]}"
        first = known.get(name)
        if first and first["start"] == last["start"] and last["t"] - first["t"] < AGAIN_S:
            cpu = first.get("percent")
        else:
            try:
                cpu = percent(first, last) if first else None
            except (TypeError, ValueError, IndexError):
                cpu = None                                    # a file from another version
            known[name] = {"t": last["t"], "start": last["start"], "cpu": last["cpu"], "percent": cpu}
            changed = True
        result[key] = {"source": "tree" if isinstance(last["cpu"], dict) else "scope", "memory_bytes": last["memory"], "cpu_percent": cpu}
    if changed:
        _save(path, dict(sorted(known.items(), key=lambda kv: -kv[1]["t"])[:KEEP_PANES]))
    return result


def label(value) -> str:
    """"1.2 GiB · 24%", or the client name for nested kitty/tmux/Rex. Under 1% of a core is rest: memory alone."""
    if not isinstance(value, dict):
        return ""
    if value.get("source") == "client":
        return CLIENT_LABELS.get(value.get("client"), "")
    size, cpu = value.get("memory_bytes"), value.get("cpu_percent")
    if type(size) is not int or not 0 <= size < 2**64:
        return ""
    if size >= 1023.5 * 2**20:
        memory = f"{size / 2**30:.1f} GiB"
    elif size == 0 or size >= 1000 * 1024:
        memory = f"{size / 2**20:.0f} MiB"
    else:
        memory = f"{max(1, round(size / 1024))} KiB"
    return f"{memory} · {int(cpu + .5)}%" if type(cpu) in (float, int) and 1 <= cpu < 1e8 else memory
