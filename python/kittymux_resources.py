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
# A client in front of a multiplexer: the programs belong to its server, so the pane's own numbers would be tiny and wrong.
CLIENTS = frozenset({"tmux", "screen", "zellij"})


def attached(argv) -> bool:
    """Is this foreground command a tmux, screen, zellij or Rex client?"""
    words = [str(a) for a in argv or ()]
    names = [os.path.basename(w) for w in words[:4]]
    return bool(words) and (names[0].split(":")[0] in CLIENTS or "kirx-rex-attach" in names[:1] or ("rex" in names and "attach" in words))


def _read(path):
    with open(path, "rb") as f:
        return f.read()


def _stat(pid):
    """(parent, start, own CPU seconds, CPU seconds of the children it has waited for, resident bytes)"""
    # comm can contain spaces, closing parentheses and even newlines.
    f = _read(f"{PROC}/{pid}/stat").rsplit(b") ", 1)[1].split()
    return int(f[1]), int(f[19]), (int(f[11]) + int(f[12])) / HZ, (int(f[13]) + int(f[14])) / HZ, int(f[21]) * PAGE


def _scope(kitty_pid, root):
    """(memory, CPU seconds) of the pane's own systemd scope, or None."""
    for line in _read(f"{PROC}/{root}/cgroup").decode().splitlines():
        parts = line[4:].split("/") if line.startswith("0::/") else []
        if ".." in parts:
            return None
        for n in range(len(parts), 0, -1):
            if re.fullmatch(rf"kitty-{kitty_pid}-[0-9]+\.scope", parts[n - 1]):
                path = "/".join([CGROUP, *parts[:n]])
                stat = dict(row.split() for row in _read(path + "/memory.stat").decode().splitlines())
                cpu = dict(row.split() for row in _read(path + "/cpu.stat").decode().splitlines())
                # Files read once and not needed since are not the pane's: the kernel drops them first.
                memory = int(_read(path + "/memory.current")) - int(stat["inactive_file"])
                return max(0, memory), int(cpu["usage_usec"]) / 1e6
    return None


def _tree(root, root_stat):
    """(resident memory, {pid: [start, own seconds, waited children's seconds]}) of the pane's process and everything below it."""
    memory, cpu = 0, {}
    todo, seen = [(root, root_stat)], {root}
    while todo:
        pid, (_, start, own, kids, rss) = todo.pop()
        cpu[str(pid)] = [start, own, kids]
        memory += rss
        try:
            tasks = os.listdir(f"{PROC}/{pid}/task")
        except OSError:
            continue
        for task in tasks:
            try:
                children = _read(f"{PROC}/{pid}/task/{task}/children").split()
            except OSError:
                continue
            for child in map(int, children):
                if child in seen:
                    continue
                seen.add(child)
                try:
                    stat = _stat(child)
                except (OSError, IndexError, ValueError):
                    continue
                if stat[0] == pid:
                    todo.append((child, stat))
    return memory, cpu


def snapshot(kitty_pid, root) -> dict | None:
    """The counters now. `root` is the pane's child PID in kitty @ ls. Never charge kitty's own scope."""
    if not all(type(n) is int and n > 0 for n in (kitty_pid, root)):
        return None
    try:
        stat = _stat(root)
        if stat[0] != kitty_pid:
            return None
        try:
            scoped = _scope(kitty_pid, root)
        except (OSError, ValueError, KeyError):
            scoped = None
        memory, cpu = scoped or _tree(root, stat)
        return {"t": time.monotonic(), "start": stat[1], "memory": memory, "cpu": cpu}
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
        # takes its time along: then the processes seen twice still say what they did. An older process that joined the tree brings no work.
        since = first["t"] * HZ
        total = sum(own + kids for pid, (start, own, kids) in b.items() if a.get(pid, [None])[0] == start or start >= since) \
            - sum(own + kids for _, own, kids in a.values())
        stayed = sum(max(0.0, own - a[pid][1]) for pid, (start, own, _) in b.items() if pid in a and a[pid][0] == start)
        seconds = max(total, stayed)
    else:
        seconds = b - a
        if seconds < 0:
            return None
    return round(min(100 * seconds / elapsed, 100.0 * (os.cpu_count() or 1)), 1)


def _load(path, now) -> dict:
    try:
        panes = json.loads(_read(path))["panes"]
        return {k: v for k, v in panes.items() if 0 <= now - v["t"] <= KEEP_S and type(v["start"]) is int and isinstance(v["cpu"], (dict, int, float))}
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        return {}


def _save(path, panes) -> None:
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        with os.fdopen(os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "w") as f:
            json.dump({"panes": panes}, f)
        os.replace(tmp, path)
    except OSError:
        pass


def sample(panes, state_dir) -> dict:
    """Map (kitty PID, window ID) -> child PID to readings. Never waits."""
    path = os.path.join(state_dir, NAME)
    known = _load(path, time.monotonic())
    result, changed = {}, False
    for key, root in panes.items():
        last = snapshot(key[0], root)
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
    """"1.2 GiB · 24%". Under 1% of a core is rest, not news: memory alone."""
    if not isinstance(value, dict):
        return ""
    size, cpu = value.get("memory_bytes"), value.get("cpu_percent")
    if type(size) is not int or not 0 <= size < 2**64:
        return ""
    memory = f"{size / 2**30:.1f} GiB" if size >= 2**30 else f"{size / 2**20:.0f} MiB"
    return f"{memory} · {int(cpu + .5)}%" if type(cpu) in (float, int) and 1 <= cpu < 1e8 else memory
