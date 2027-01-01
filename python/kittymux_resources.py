"""On-demand Linux accounting. Nothing is sampled by the scanner or saved to disk."""
from __future__ import annotations

import os
from pathlib import Path
import re
import time
from typing import NamedTuple

PROC = Path("/proc")
CGROUP = Path("/sys/fs/cgroup")
HZ = os.sysconf("SC_CLK_TCK")
PAGE = os.sysconf("SC_PAGE_SIZE")


class Sample(NamedTuple):
    root_start: int
    source: str
    memory: int
    cpu: dict  # identity -> cumulative CPU seconds


def _stat(pid):
    # comm can contain spaces, closing parentheses and even newlines.
    fields = (PROC / str(pid) / "stat").read_bytes().rsplit(b") ", 1)[1].split()
    return int(fields[1]), int(fields[19]), (int(fields[11]) + int(fields[12])) / HZ, int(fields[21]) * PAGE


def _scope(kitty_pid, root, start):
    for line in (PROC / str(root) / "cgroup").read_text().splitlines():
        if not line.startswith("0::/"):
            continue
        group = Path(line[4:])
        if ".." in group.parts or group.is_absolute():
            return None
        for scope in (group, *group.parents):
            if re.fullmatch(rf"kitty-{kitty_pid}-[0-9]+\.scope", scope.name):
                path = CGROUP / scope
                memory = int((path / "memory.current").read_text())
                stats = dict(row.split() for row in (path / "cpu.stat").read_text().splitlines())
                return Sample(start, "scope", memory, {scope: int(stats["usage_usec"]) / 1e6})


def _tree(root, root_stat):
    memory, cpu = 0, {}
    todo = [(root, root_stat)]
    seen = {root}
    while todo:
        pid, (_, start, seconds, rss) = todo.pop()
        cpu[pid, start] = seconds
        memory += rss
        try:
            for task in (PROC / str(pid) / "task").iterdir():
                try:
                    children = (task / "children").read_bytes().split()
                except OSError:
                    continue
                for word in children:
                    child = int(word)
                    if child in seen:
                        continue
                    seen.add(child)
                    try:
                        stat = _stat(child)
                    except (OSError, IndexError, ValueError):
                        continue
                    if stat[0] == pid:
                        todo.append((child, stat))
        except OSError:
            continue
    return Sample(root_stat[1], "tree", memory, cpu)


def snapshot(kitty_pid: int, root: int) -> Sample | None:
    """root is the pane child PID in kitty @ ls. Never charge kitty's own scope."""
    if not all(type(n) is int and n > 0 for n in (kitty_pid, root)):
        return None
    try:
        stat = _stat(root)
        if stat[0] != kitty_pid:
            return None
        try:
            scoped = _scope(kitty_pid, root, stat[1])
        except (OSError, ValueError, KeyError):
            scoped = None
        return scoped or _tree(root, stat)
    except (OSError, IndexError, ValueError):
        return None


def usage(first, last, elapsed):
    if not first or not last or first[:2] != last[:2] or elapsed <= 0:
        return None
    shared = first.cpu.keys() & last.cpu.keys()
    if not shared or any(last.cpu[k] < first.cpu[k] for k in shared):
        return None
    seconds = sum(last.cpu[k] - first.cpu[k] for k in shared)
    return {"source": last.source, "memory_bytes": last.memory, "cpu_percent": round(100 * seconds / elapsed, 1)}


def sample(panes):
    """Map (kitty PID, window ID) -> child PID to readings, sharing one interval across panes."""
    first = {}
    for key, root in panes.items():
        reading = snapshot(key[0], root)
        if reading:
            first[key] = reading, time.monotonic()
    if not first:
        return {}
    time.sleep(.12)
    result = {}
    for key, (reading, started) in first.items():
        last = snapshot(key[0], panes[key])
        value = usage(reading, last, time.monotonic() - started)
        if value:
            result[key] = value
    return result


def label(value):
    if not isinstance(value, dict):
        return ""
    size, percent = value.get("memory_bytes"), value.get("cpu_percent")
    if type(size) is not int or type(percent) not in (float, int) or not (0 <= percent < 1e8 and 0 <= size < 2**64):
        return ""
    memory = f"{size / 2**30:.1f} GiB" if size >= 2**30 else f"{size / 2**20:.0f} MiB"
    return f"{memory}  {int(percent + .5)}%"
