"""kittymux journal — a continuous record of every agent session you run, so nothing is lost between saves and the history is queryable (pure: no kitty
imports; unit-tested).

One record per agent session (`claude:<uuid>`; `agent:w<kitty pid>.<window>` while no session id is exposed): which agent, where (cwd), what the tab was called, the
command it was started with (sensitive values masked), when it was first/last seen, its last state, how many runs it finished and how long it spent working. It is updated
by the scanner on state changes and at most once a minute otherwise — not per tick — and stored in `agent-sessions.json` (0600), bounded to RECORD_MAX records /
MAX_AGE_S, merged under a lock so several kitty processes can share it. `kittymux sessions history` reads it; `kittymux sessions recover` rebuilds a session from it
after a crash; the resume prompt uses it to say when a conversation was last active.
"""

from __future__ import annotations

import json
import os
import re
import stat
import tempfile
import time

import kittymux_mask

RECORD_MAX = 300
MAX_AGE_S = 90 * 86400
HEARTBEAT_S = 60.0
SETTLE_AFTER_S = 3 * 86400          # a closed conversation untouched this long drops out of the default picker ("settled"); pinned ones never do
FLAG_FIELDS = ("pinned", "settled", "flags_ts")          # set by the user (pin / settle), not by the scanner: merged by their OWN timestamp


def key_for(agent: str, sid: str | None, kitty_pid: int, window: int | str) -> str:
    return f"{agent}:{sid}" if sid else f"{agent}:w{kitty_pid}.{window}"


def observe(records: dict, obs: dict, now: float) -> bool:
    """Fold one observation of a live agent window into `records`. `obs`: agent, sid, cwd, tab, argv, state, kitty_pid, wid, mode (all strings/ints; sid may be
    None). Returns True when something worth writing changed (a heartbeat alone is not: the caller decides when to write `last`)."""
    agent, sid = obs["agent"], obs.get("sid") or None
    key = key_for(agent, sid, obs["kitty_pid"], obs["wid"])
    rec = records.get(key)
    changed = False
    if rec is None:
        # a window-bound record becomes the session's record once its id is known: carry the history over
        old_key = key_for(agent, None, obs["kitty_pid"], obs["wid"])
        rec = records.pop(old_key, None) if sid and old_key in records else None
        if rec is None:
            rec = {"agent": agent, "first": round(now), "turns": 0, "work_s": 0, "state": "", "work_since": 0}
        records[key] = rec
        changed = True
    state = obs.get("state") or ""
    prev = rec.get("state", "")
    if state != prev:
        if prev == "working" and rec.get("work_since"):
            rec["work_s"] = int(rec.get("work_s", 0) + max(0, now - rec["work_since"]))
            rec["work_since"] = 0
        if state == "working":
            rec["work_since"] = round(now)
        if state == "done":
            rec["turns"] = rec.get("turns", 0) + 1
        rec["state"] = state
        changed = True
    for field in ("cwd", "tab", "argv", "mode", "sid"):
        value = obs.get(field)
        if field == "argv" and value:
            value = kittymux_mask.command(value)
        if field == "tab" and value:
            value = kittymux_mask.text(value)
        if value and rec.get(field) != value:
            rec[field] = value
            changed = True
    if rec.get("kitty_pid") != obs["kitty_pid"] or rec.get("wid") != obs["wid"]:
        rec["kitty_pid"], rec["wid"] = obs["kitty_pid"], obs["wid"]
        changed = True
    rec["last"] = round(now)
    rec["open"] = True
    rec.pop("closed", None)
    return changed


def close_missing(records: dict, kitty_pid: int, running_keys: set, now: float) -> bool:
    """Records this kitty owned whose window is gone: finalise their working time and mark them closed."""
    changed = False
    for key, rec in records.items():
        if rec.get("kitty_pid") == kitty_pid and rec.get("open") and key not in running_keys:
            if rec.get("work_since"):
                rec["work_s"] = int(rec.get("work_s", 0) + max(0, now - rec["work_since"]))
                rec["work_since"] = 0
            rec["open"], rec["state"] = False, ""
            rec.setdefault("closed", now)                        # there already when it ran on out of sight for a while (kittymux_undo)
            changed = True
    return changed


def prune(records: dict, now: float) -> None:
    """Age and size limits. A PINNED record is exempt from both: pinning means "keep this"."""
    for key in [k for k, r in records.items() if now - r.get("last", 0) > MAX_AGE_S and not r.get("pinned")]:
        del records[key]
    unpinned = [(k, r) for k, r in records.items() if not r.get("pinned")]
    if len(unpinned) > RECORD_MAX:
        for key, _ in sorted(unpinned, key=lambda kv: kv[1].get("last", 0))[: len(unpinned) - RECORD_MAX]:
            del records[key]


# ── the file ──────────────────────────────────────────────────────────────────
def path_for(state_dir: str) -> str:
    return os.path.join(state_dir, "agent-sessions.json")


NUMBERS = ("first", "last", "closed", "turns", "work_s", "work_since", "flags_ts")
MASKED = 2                            # the rule (kittymux_mask) the stored commands went through. An older kirX drops this mark when it writes, and so asks for another pass
COPY_KEEP_S = 86400.0
ASIDE_KEEP = 3


def _usable(record) -> bool:
    """A record everything here can read. Any other stays in the file, untouched and unseen."""
    return (isinstance(record, dict) and isinstance(record.get("agent"), str) and bool(record["agent"])
            and all(isinstance(record.get(f, 0), (int, float)) for f in NUMBERS)
            and all(isinstance(record.get(f) or "", str) for f in ("sid", "cwd", "tab", "state")))


def copy_path(state_dir: str) -> str:
    """The journal as it was before its commands were masked, kept for a day."""
    return os.path.join(state_dir, "agent-sessions.before-masking.json")


class Unreadable(ValueError):
    """The file is there and holds no journal (empty, cut off, something else)."""


def _bytes(state_dir: str) -> tuple[bytes, int] | None:
    """(the file, its mode), None when there is none. It may be a link (a state folder kept elsewhere); what it points at must be the user's own regular file."""
    try:
        fd = os.open(path_for(state_dir), os.O_RDONLY | os.O_NONBLOCK)
    except FileNotFoundError:
        return None
    with os.fdopen(fd, "rb") as f:
        st = os.fstat(fd)
        if not stat.S_ISREG(st.st_mode) or st.st_uid != os.getuid():
            raise OSError("the journal is not a file of this user")
        return f.read(), stat.S_IMODE(st.st_mode)


def _parse(raw: bytes) -> dict:
    try:
        data = json.loads(raw.decode("utf-8"))
    except (ValueError, RecursionError) as e:
        raise Unreadable(str(e)) from None
    if not isinstance(data, dict) or not isinstance(data.get("records"), dict):
        raise Unreadable("no records")
    return data


def _read(state_dir: str) -> tuple[dict, bool, bytes]:
    """(the document with every command masked, whether it needs a rewrite, the old file when a rewrite would lose words of it)."""
    found = _bytes(state_dir)
    if found is None:
        return {"version": 1, "records": {}, "masked": MASKED}, False, b""
    raw, mode = found
    data = _parse(raw)
    if data.get("masked") == MASKED:
        return data, mode != 0o600, b""
    changed = [kittymux_mask.record(rec) for rec in data["records"].values()]
    data["masked"] = MASKED
    return data, True, raw if any(changed) else b""


def load(state_dir: str) -> dict:
    try:
        data, dirty, _ = _read(state_dir)
    except (OSError, ValueError):
        return {}
    if dirty:
        # Another writer may have added records since that read: rewrite what is there NOW, under the lock, without retention or pruning.
        try:
            lock = _lock(state_dir, 0)
            if lock is not None:
                try:
                    data, dirty, old = _read(state_dir)
                    if dirty:
                        _write(state_dir, data, old)
                finally:
                    _unlock(lock)
        except (OSError, ValueError):
            pass  # still return masked data, retry on the next access
    return {k: r for k, r in data["records"].items() if _usable(r)}


def _for_writing(state_dir: str, now: float) -> tuple[dict, bytes]:
    """The document to merge into, under the lock. A file that holds no journal is moved aside, never overwritten, and a new one starts. An error of the disk or of
    permissions is not that: it raises, and the next write tries again."""
    try:
        data, _, old = _read(state_dir)
        return data, old
    except Unreadable:
        real = os.path.realpath(path_for(state_dir))
        aside = os.path.join(os.path.dirname(real), f"agent-sessions.unreadable-{time.strftime('%Y%m%d-%H%M%S', time.localtime(now))}")
        while os.path.lexists(aside + ".json"):
            aside += "x"
        os.replace(real, aside + ".json")
        os.chmod(aside + ".json", 0o600)
        for path in _aside(state_dir)[:-ASIDE_KEEP]:
            os.unlink(path)
        return {"version": 1, "records": {}, "masked": MASKED}, b""


def _aside(state_dir: str) -> list[str]:
    """Files that were moved aside, oldest first."""
    folder = os.path.dirname(os.path.realpath(path_for(state_dir)))
    try:
        names = [n for n in os.listdir(folder) if re.fullmatch(r"agent-sessions\.unreadable-\d{8}-\d{6}x*\.json", n)]
    except OSError:
        return []
    return sorted((os.path.join(folder, n) for n in names), key=lambda p: (os.stat(p).st_mtime_ns, p))


def health(state_dir: str) -> list[str]:
    """What is wrong with the journal, for `kirx doctor`: one sentence each."""
    out = []
    try:
        found = _bytes(state_dir)
        odd = [k for k, r in _parse(found[0])["records"].items() if not _usable(r)] if found else []
        if odd:
            out.append(f"{len(odd)} damaged record{'s are' if len(odd) > 1 else ' is'} kept in the session history but not shown")
    except OSError as e:
        out.append(f"the session history cannot be read and nothing is recorded ({e.strerror or e}): {path_for(state_dir)}")
    except ValueError:
        out.append("the session history is damaged: the next recorded session moves it aside and starts a new one")
    for path in _aside(state_dir):
        size = os.stat(path).st_size
        out.append(f"a damaged session history was moved aside ({'it is empty' if not size else f'{size} bytes'}): {path}   delete it when you do not need it")
    return out


def _lock(state_dir: str, wait: float):
    """An exclusive lock on the journal (pass it to `_unlock`), or None if it stayed busy for `wait` seconds. Never blocks longer: the scanner calls this from kitty's
    main thread. Two locks when the journal is a link: the state folder's, which every release since the first journal takes, and one beside the file itself, so that
    two state folders with one journal exclude each other."""
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    deadline = time.monotonic() + wait
    while True:
        held: list = []
        try:
            target = os.path.realpath(path_for(state_dir))
            for folder in dict.fromkeys((os.path.realpath(state_dir), os.path.dirname(target))):
                held.append(_flock(os.path.join(folder, "agent-sessions.lock")))
            if None not in held and os.path.realpath(path_for(state_dir)) == target:
                return held
        except BaseException:
            _unlock(held)
            raise
        _unlock(held)
        if wait <= 0 or time.monotonic() >= deadline:
            return None
        time.sleep(0.01)


def _flock(path: str) -> int | None:
    import fcntl
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        # The file may have been removed or replaced between open and flock: a lock on a file that has no name excludes nobody.
        held, named = os.fstat(fd), os.stat(path, follow_symlinks=False)
        if (held.st_dev, held.st_ino) == (named.st_dev, named.st_ino):
            return fd
    except (BlockingIOError, FileNotFoundError):
        pass
    except BaseException:
        os.close(fd)
        raise
    os.close(fd)
    return None


def _unlock(held: list) -> None:
    for fd in held:
        if fd is not None:
            os.close(fd)


def _sweep(state_dir: str, target: str) -> None:
    """Drop the temporary files a killed writer left: ours by their whole name, beside the journal, and those of older releases (they could hold an unmasked command),
    which wrote only in the state folder itself. Only the lock holder makes them, so under the lock every one is dead. Nothing else there is ours."""
    for folder, ours in ((os.path.dirname(target), r"\.agent-sessions\.\d+\.[a-z0-9_]{8}\.tmp"), (os.path.realpath(state_dir), r"agent-sessions\.json\.\d+\.tmp")):
        for name in os.listdir(folder):
            path = os.path.join(folder, name)
            try:
                if re.fullmatch(ours, name) and path != target and stat.S_ISREG((st := os.lstat(path)).st_mode) and st.st_uid == os.getuid():
                    os.unlink(path)
            except OSError:
                pass


def _replace(path: str, raw: bytes, sync: bool) -> None:
    """Put `raw` at `path`, private. What was there stays until the new file has been read back and is exactly what was meant."""
    fd, tmp = tempfile.mkstemp(dir=os.path.dirname(path), prefix=f".agent-sessions.{os.getpid()}.", suffix=".tmp")
    try:
        with os.fdopen(fd, "w+b") as f:
            os.fchmod(fd, 0o600)
            f.write(raw)
            f.flush()
            if sync:
                os.fsync(fd)
            f.seek(0)
            if f.read() != raw:
                raise OSError("the new file does not read back")
        os.replace(tmp, path)
    finally:
        try:
            os.unlink(tmp)
        except FileNotFoundError:
            pass


def _write(state_dir: str, data: dict, old: bytes = b"") -> None:
    """Replace the file, under the lock. `old` is the file before its commands were masked: it is kept beside the new one, on the disk before anything is replaced."""
    path = os.path.realpath(path_for(state_dir))             # a linked journal stays a link
    _sweep(state_dir, path)
    if old and not os.path.lexists(copy_path(state_dir)):
        try:
            os.link(path, copy_path(state_dir))              # the old file itself under a second name: it needs no room on a full disk, and no journal is ever edited in place
            os.utime(copy_path(state_dir))                   # its day starts now
            os.chmod(copy_path(state_dir), 0o600)
        except OSError:                                      # a linked journal on another disk, or a file system without second names
            _replace(copy_path(state_dir), old, True)
    _replace(path, json.dumps(data, separators=(",", ":")).encode("utf-8"), bool(old))


def _drop_copy(state_dir: str, data: dict, now: float) -> None:
    """Remove the unmasked copy a day later, once the file as read back from the disk still has every conversation of it that is not past the limits."""
    path = copy_path(state_dir)
    try:
        if path == os.path.realpath(path_for(state_dir)):
            return
        if now - os.stat(path, follow_symlinks=False).st_mtime < COPY_KEEP_S:
            return
        with open(path, "rb") as f:
            kept = {k: r for k, r in _parse(f.read())["records"].items() if _usable(r)}
    except (OSError, ValueError):
        return
    # The journal lets go of the oldest and of what is past its age, and never of a pinned one. Anything else of the copy it does not have, it lost.
    floor = max(now - MAX_AGE_S, min((r.get("last", 0) for r in data["records"].values() if _usable(r) and not r.get("pinned")), default=0))
    if all(k in data["records"] or not r.get("sid") or r.get("last", 0) <= floor and not r.get("pinned") for k, r in kept.items()):
        os.unlink(path)


def flush(state_dir: str, mine: dict, now: float, wait: float = 0.0) -> bool:
    """Merge `mine` into the shared file (a record from another process wins when it is newer; pin/settle flags win by their own timestamp), prune, write atomically 0600.
    Never raises, never waits longer than `wait`."""
    try:
        lock = _lock(state_dir, wait)
        if lock is None:
            return False
        try:
            data, old = _for_writing(state_dir, now)
            _drop_copy(state_dir, data, now)
            merged = {k: r for k, r in data["records"].items() if _usable(r)}
            odd = {k: r for k, r in data["records"].items() if not _usable(r)}      # not ours to judge: kept, never merged or pruned
            for key, rec in mine.items():
                other = merged.get(key)
                if other is None or any(rec.get(f) != other.get(f) for f in ("argv", "tab")):
                    rec = dict(rec)
                    kittymux_mask.record(rec)                    # one a kitty still holds from before a reload
                if other is None or rec.get("last", 0) >= other.get("last", 0):
                    merged[key] = dict(rec)
                    newer_flags = other if other is not None and other.get("flags_ts", 0) > rec.get("flags_ts", 0) else None
                else:
                    merged[key] = other
                    newer_flags = rec if rec.get("flags_ts", 0) > other.get("flags_ts", 0) else None
                if newer_flags is not None:                      # a pin / settle made elsewhere (the CLI) must not be undone by a stale copy of the record
                    for f in FLAG_FIELDS:
                        if f in newer_flags:
                            merged[key][f] = newer_flags[f]
            prune(merged, now)
            data["records"] = {**odd, **merged}
            _write(state_dir, data, old)
            return True
        finally:
            _unlock(lock)
    except Exception:
        return False


def save(scanner: dict, state_dir: str, now: float, wait: float = 0.0) -> None:
    """Write a scanner's records (`recs`) when something changed (`dirty`). A refused write stays dirty, so a later pass tries again."""
    if scanner["dirty"]:
        scanner["flushed"] = now
        scanner["dirty"] = not flush(state_dir, scanner["recs"], now, wait)


def set_flag(state_dir: str, key: str, field: str, value: bool, now: float | None = None, wait: float = 1.0) -> bool:
    """Set `pinned` / `settled` on the record `key` (False when there is no such record or the lock stayed busy). Under the same lock as flush; stamped with `flags_ts` so the
    scanner's own, staler copy of the record cannot undo it on its next write."""
    if field not in ("pinned", "settled"):
        raise ValueError(field)
    now = time.time() if now is None else now
    try:
        lock = _lock(state_dir, wait)
        if lock is None:
            return False
        try:
            data, _, old = _read(state_dir)
            records = data["records"]
            if not _usable(records.get(key)):
                return False
            records[key][field] = bool(value)
            if field == "pinned" and value:
                records[key]["settled"] = False                      # pinning brings a settled conversation back
            records[key]["flags_ts"] = now
            _write(state_dir, data, old)
            return True
        finally:
            _unlock(lock)
    except Exception:
        return False


def lifecycle(entry: dict, now: float, settle_after: float = SETTLE_AFTER_S) -> str:
    """pinned | running | recent | settled. A pinned conversation is always shown; a running one is live; a closed one is `settled` when you settled it or it has not been touched for
    `settle_after` (3 days by default) — settled ones leave the default picker but stay reachable (`pick --all`) and are never deleted by this."""
    if entry.get("pinned"):
        return "pinned"
    if entry.get("running"):
        return "running"
    if entry.get("settled") or now - entry.get("last", now) > settle_after:
        return "settled"
    return "recent"


def key_for_window(records: dict, kitty_pid: int, window_id) -> str | None:
    """The record of the agent session running in that window (the newest one the scanner bound to it), or None."""
    best = None
    for key, rec in records.items():
        if rec.get("kitty_pid") == kitty_pid and str(rec.get("wid")) == str(window_id) and rec.get("open"):
            if best is None or rec.get("last", 0) > records[best].get("last", 0):
                best = key
    return best


# ── reading it back ───────────────────────────────────────────────────────────
def _alive(pid: int, proc: str = "/proc") -> bool:
    return isinstance(pid, int) and pid > 0 and (not os.path.isdir(proc) or os.path.isdir(f"{proc}/{pid}"))


def is_running(rec: dict, proc: str = "/proc") -> bool:
    return bool(rec.get("open")) and _alive(rec.get("kitty_pid", 0), proc)


def parse_span(text: str, default: float) -> float:
    """"90m", "6h", "7d" → seconds (default when unparseable)."""
    try:
        return float(text[:-1]) * {"s": 1, "m": 60, "h": 3600, "d": 86400}[text[-1].lower()]
    except (ValueError, KeyError, IndexError):
        return default


def entries(records: dict, now: float, since_s: float, proc: str = "/proc") -> list[dict]:
    """Records seen within `since_s`, newest first, each with `key` and `running`."""
    out = []
    for key, rec in records.items():
        if now - rec.get("last", 0) <= since_s:
            e = dict(rec)
            e["key"], e["running"] = key, is_running(rec, proc)
            out.append(e)
    return sorted(out, key=lambda e: e.get("last", 0), reverse=True)


def insights(recs: list[dict]) -> dict:
    """Totals for a list of entries: sessions, running now, runs finished, time worked, by agent."""
    by_agent: dict = {}
    for e in recs:
        a = by_agent.setdefault(e["agent"], {"sessions": 0, "turns": 0, "work_s": 0})
        a["sessions"] += 1
        a["turns"] += e.get("turns", 0)
        a["work_s"] += e.get("work_s", 0)
    return {"sessions": len(recs), "running": sum(1 for e in recs if e["running"]), "turns": sum(e.get("turns", 0) for e in recs),
            "work_s": sum(e.get("work_s", 0) for e in recs), "by_agent": by_agent}


_SECRET_FLAG = ("token", "key", "secret", "password", "passwd", "auth", "credential", "bearer")
_SECRET_VALUE = re.compile(r"(?:glpat-|sk|pk|rk|sbp|ghp|gho|ghu|ghs|github_pat|xox[abprs]|AKIA|AIza|ya29|eyJ)[A-Za-z0-9_\-.]{12,}|[A-Za-z0-9+/_-]{40,}={0,2}")


def redact_argv(argv: list) -> list:
    """A command line safe to print or paste: the value of a secret-looking flag (`--api-key X`, `--token=X`) and anything shaped like a credential become `<redacted>`.
    It guesses widely, because nothing is lost by it. What is stored goes through kittymux_mask, which does not guess."""
    out, hide_next = [], False
    for tok in argv:
        tok = str(tok)
        if hide_next:
            out.append("<redacted>")
            hide_next = False
            continue
        flag, eq, val = tok.partition("=") if tok.startswith("-") else (tok, "", "")
        if tok.startswith("-") and any(w in flag.lower() for w in _SECRET_FLAG):
            if eq:
                out.append(f"{flag}=<redacted>")
            else:
                out.append(tok)
                hide_next = True
            continue
        out.append("<redacted>" if _SECRET_VALUE.fullmatch(tok) or (not tok.startswith("/") and _SECRET_VALUE.search(tok)) or re.search(r"://[^/\s]+@", tok) else tok)
    return out


def human_span(seconds: float) -> str:
    seconds = int(max(0, seconds))
    if seconds < 90:
        return f"{seconds}s"
    if seconds < 5400:
        return f"{seconds // 60}m"
    if seconds < 86400 * 2:
        return f"{seconds // 3600}h{seconds % 3600 // 60:02d}m"
    return f"{seconds // 86400}d"


def recoverable(recs: list[dict]) -> list[dict]:
    """Entries that were open work and are no longer running: what a crash or a closed kitty left behind. Needs a command to restart. `argv` is that command without what
    was masked, `left_out` names it, and `blocked` is the option that keeps it from being started (it held a secret and may also be a limit)."""
    out = []
    for e in recs:
        argv = e.get("argv")
        if e["running"] or not e.get("cwd") or not isinstance(argv, list) or not argv:
            continue
        argv, left_out, blocked = kittymux_mask.startable([str(a) for a in argv])
        if argv:
            out.append(dict(e, argv=argv, left_out=left_out, blocked=blocked))
    return out


def start_note(entry: dict) -> str:
    """What to tell the person about a command that is started again without some of its words, or is not started. "" when it is whole."""
    if entry.get("blocked"):
        return f"{entry['blocked']} held a secret that kirX does not keep, and it may also be a limit. Start {entry['agent']} yourself with it" + (
            f" and resume {entry['sid']}." if entry.get("sid") else ".")
    return f"started without {', '.join(entry['left_out'])}: it held a secret that kirX does not keep" if entry.get("left_out") else ""
