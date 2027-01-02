"""The processes of a closed pane: which still belong to it, and which the user detached on purpose. Reads /proc; no kitty imports.

kitty starts a pane's program as the leader of its own session and, where systemd runs for the user, in its own scope
(kitty-<pid>-<n>.scope). Everything the pane started is found by any of the three: in that scope, in that session, or a child of either.

To end: the pane's program, the job in the foreground, the shells between them, and whatever those started, unless it was detached.
Spared, always: another session (setsid, a tmux or Rex server, a daemon), `nohup` (it ignores the hangup, its parent does not, and none of
its three files is a terminal; under a shell that ignores the hangup itself the two look alike and it ends, so use `setsid` there), and a job the user's shell runs in the background. After a close, such a job is either gone already (shells
hang up their own jobs) or was let go with `disown`; the two cannot be told apart afterwards, so a survivor is never ended, only listed.
A job that is stopped is no exception to the first rule: suspended is not detached, and nobody could ever continue it."""
from __future__ import annotations

from itertools import islice
import os
import re
import signal
from typing import NamedTuple

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "mksh", "nu", "xonsh", "elvish", "tcsh", "csh", "pwsh", "ash"}
CGROUP = "/sys/fs/cgroup"
FIRST = 800                      # files read before the close, two for a plain process: 20 ms of kitty's time at most. The helper finds the rest
ALL = 1 << 16


class Proc(NamedTuple):
    pid: int
    start: int                   # clock ticks since the machine started: with the pid, one process and never another
    ppid: int
    pgrp: int
    sid: int
    fg: int                      # the group in the foreground of its terminal, -1 for none
    state: str
    name: str


def read(pid: int) -> Proc | None:
    try:
        with open(f"/proc/{pid}/stat", "rb") as f:
            head, _, tail = f.read(2048).decode("utf-8", "replace").rpartition(")")
        v = tail.split()
        return Proc(int(pid), int(v[19]), int(v[1]), int(v[2]), int(v[3]), int(v[5]), v[0], head.partition("(")[2])
    except (OSError, ValueError, IndexError):
        return None


def alive(pid: int, start: int) -> bool:
    p = read(pid)
    return p is not None and p.start == start and p.state not in "ZX"


def _numbers(path: str, most: int) -> list[int]:
    """The first `most` of the numbers in a file of the kernel's, without reading the rest."""
    try:
        with open(path, "rb") as f:
            text = f.read(size := 8 * (most + 1))                  # a pid has seven digits at most
    except OSError:
        return []
    return [int(n) for n in (text.split() if len(text) < size else text.split()[:-1])[:most]]


def children(pid: int, most: int = ALL):
    """What each of its threads started, one file at a time."""
    try:
        with os.scandir(f"/proc/{pid}/task") as tasks:
            for task in tasks:
                yield _numbers(task.path + "/children", most)
    except OSError:
        pass


def scope_of(pid: int, kitty: int) -> str:
    """The cgroup folder kitty made for this pane, or "": none, or it is another kitty's (this one may itself run in a pane)."""
    try:
        with open(f"/proc/{pid}/cgroup", encoding="utf-8") as f:
            path = next((line[3:].rstrip("\n") for line in f if line.startswith("0::/")), "")
    except OSError:
        return ""
    return CGROUP + path if re.fullmatch(rf"kitty-{kitty}-\d+\.scope", os.path.basename(path)) else ""


def in_scope(path: str, most: int = ALL) -> list[int]:
    """The processes in the scope, and in the groups a program made inside it: `most` of them, from as many groups."""
    out: list[int] = []
    for folder, _dirs, _files in islice(os.walk(path), most) if path else ():
        out += _numbers(os.path.join(folder, "cgroup.procs"), most - len(out))
        if len(out) >= most:
            break
    return out


def in_session(sid: int) -> list[int]:
    """A walk over every process: for the helper, never for kitty's own thread."""
    return [p.pid for n in os.listdir("/proc") if n.isdigit() and (p := read(int(n))) is not None and p.sid == sid]


def family(pids, most: int = ALL) -> dict[int, Proc]:
    """The processes `pids`, and all their descendants, parents first. `most`: files it may read."""
    out: dict[int, Proc] = {}
    todo = list(pids)
    while todo and most > 0:
        pid = todo.pop()
        if pid in out:
            continue
        most -= 1
        if (p := read(pid)) is not None:
            out[pid] = p
            for some in islice(children(pid, most), most):
                todo += some
                most -= 1
    return out


def snapshot(root: int, kitty: int, start: int | None = None) -> dict | None:
    """What a pane is made of, just before it is closed. None when its program is gone already, also when another one has its number (`start`)."""
    first = read(root)
    if first is None or start not in (None, first.start):
        return None
    scope = scope_of(root, kitty)
    found = {**family([*in_scope(scope, FIRST), root], FIRST), root: first}        # it may end while the others are read, and they belong to it
    return {"root": root, "start": first.start, "fg": first.fg, "scope": scope, "procs": [tuple(p) for p in found.values()],
            "deaf": [pid for pid in found if deaf(pid)], "quiet": [pid for pid in found if pid != root and not on_terminal(pid)]}


def deaf(pid: int) -> bool:
    """Does it ignore the hangup?"""
    try:
        with open(f"/proc/{pid}/status", "rb") as f:
            line = next(row for row in f if row.startswith(b"SigIgn:"))
        return bool(int(line.split()[1], 16) >> (signal.SIGHUP - 1) & 1)
    except (OSError, ValueError, StopIteration):
        return False


def on_terminal(pid: int) -> bool:
    """Is one of its input, output and errors a terminal (one that closed counts too)?"""
    for fd in range(3):
        try:
            if os.readlink(f"/proc/{pid}/fd/{fd}").startswith(("/dev/pts/", "/dev/tty")):
                return True
        except OSError:
            continue
    return False


class Pane:
    """One closed pane, followed until nothing of it is left to end."""

    def __init__(self, snap: dict):
        self.root, self.start, self.scope = snap["root"], snap["start"], snap["scope"]
        self.known = {p[0]: Proc(*p) for p in snap["procs"]}
        self.deaf, self.quiet = set(snap["deaf"]), set(snap["quiet"])
        self.groups = {self.known[self.root].pgrp, snap["fg"]}
        self.ends: dict[int, bool] = {}            # pid -> is it ended with the pane? Decided once, from what was there before the close
        for p in list(self.known.values()):        # the shells between the pane and its foreground job are in the background, and not jobs
            if p.pgrp == snap["fg"]:
                for up in self._line(p):
                    self.ends.setdefault(up.pid, not self._let_go(up))
        for p in list(self.known.values()):
            self._decide(p)

    def _line(self, p: Proc) -> list[Proc]:
        """It, its parent, and so on, as far as the pane goes."""
        out = []
        while p is not None and p not in out:
            out.append(p)
            p = self.known.get(p.ppid)
        return out

    def _let_go(self, p: Proc) -> bool:
        """Detached for good: itself or something above it has its own session, or was started with `nohup`."""
        return any(q.sid != self.root or q.pid in self.deaf and q.pid in self.quiet and q.ppid not in self.deaf for q in self._line(p))

    def _decide(self, p: Proc) -> bool:
        """True when `p` ends with the pane."""
        for q in reversed(self._line(p)):                      # from the top: what it belongs to decides
            if q.pid in self.ends:
                continue
            up = self.known.get(q.ppid)
            if self._let_go(q):
                ends = False
            elif q.pid == self.root or q.state == "T" or q.pgrp in self.groups:
                ends = True
            elif up is None or up.name in SHELLS and q.pgrp != up.pgrp:
                ends = False                                   # its parent is gone, or it is a background job of a shell with job control
            else:
                ends = self.ends.get(up.pid, False)
            self.ends[q.pid] = ends
        return self.ends[p.pid]

    def jobs(self) -> list[Proc]:
        """One process of each job in the background, stopped ones too: not what is in front, the shells that lead to it, or what was detached."""
        front = {up.pgrp for p in self.known.values() if p.pgrp in self.groups for up in self._line(p)}
        out: dict[int, Proc] = {}
        for p in sorted(self.known.values(), key=lambda p: (p.pid != p.pgrp, p.pid)):
            if p.pgrp not in front and p.state not in "ZX" and not self._let_go(p):
                out.setdefault(p.pgrp, p)
        return sorted(out.values(), key=lambda p: (p.start, p.pid))

    def look(self, everywhere: bool) -> tuple[list[Proc], list[Proc]]:
        """(still to end, still there and spared). `everywhere` also walks the whole process table for the session."""
        pids = {*in_scope(self.scope), *self.known}
        scoped = set(pids)
        pids.update(in_session(self.root) if everywhere else ())
        now = family(p for p in pids if self._same(p))
        # After all of that: the number of a session is free for another one only when nobody is left in it. So one that we know and that is
        # still there says that it was ours all the time. Without one, whoever has that number may be a stranger.
        if not any(p.sid == self.root and self._same(pid) for pid, p in self.known.items()):
            now = {pid: p for pid, p in now.items() if pid in scoped or p.sid != self.root}
        for pid, p in now.items():
            if pid not in self.known:
                self.known[pid] = p
                if deaf(pid):
                    self.deaf.add(pid)
                if not on_terminal(pid):
                    self.quiet.add(pid)
        end, spare = [], []
        for pid, p in now.items():
            if p.state not in "ZX" and self._same(pid, p):
                (end if self._decide(self.known[pid]) and p.sid == self.root else spare).append(p)
        return end, spare

    def _same(self, pid: int, p: Proc | None = None) -> bool:
        """Is the process with this number the one we know by it? A number that is used again belongs to somebody else."""
        was = self.known.get(pid)
        if was is None:
            return True
        p = p or read(pid)
        return p is not None and p.start == was.start


def send(p: Proc, sig: int) -> bool:
    """Signal exactly this process, not one that got its number since. False when it may not be touched."""
    try:
        fd = os.pidfd_open(p.pid)
    except ProcessLookupError:
        return True
    except (OSError, AttributeError):
        fd = -1
    try:
        now = read(p.pid)
        if now is None or now.start != p.start:
            return True
        if fd >= 0:
            signal.pidfd_send_signal(fd, sig)
        else:
            os.kill(p.pid, sig)
        return True
    except ProcessLookupError:
        return True
    except OSError:
        return False
    finally:
        if fd >= 0:
            os.close(fd)


def command(pid: int) -> list[str]:
    try:
        with open(f"/proc/{pid}/cmdline", "rb") as f:
            return [a.decode("utf-8", "replace") for a in f.read(8192).split(b"\0") if a]
    except OSError:
        return []
