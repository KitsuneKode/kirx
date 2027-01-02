"""agents.json — one live list of every agent, for a shell that must not parse menu text.

The scanner (one pass per kitty) calls `publish` with that kitty's windows. The file is shared:
this process replaces only its own rows and keeps rows whose kitty is still alive. A write is the
whole document, mode 0600, and it is skipped when nothing but `t` would change. Schema version 1
is docs/inbox.md. Pure: no kitty imports.
"""
from __future__ import annotations

import json
import os
import re

import kittymux_agents
import kittymux_git
import kittymux_palette
import kittymux_place
import kittymux_titles

VERSION = 1
NAME = "agents.json"
# Contract order, most important first. `limited` is the status-contract name (an older note said `limit`).
RANK = ("limited", "waiting", "error", "working", "done", "idle")
COUNTS = ("working", "waiting", "done", "idle", "limited", "error")
_AGENT = re.compile(r"[a-z][a-z0-9-]{0,30}")
_FIELDS = ("key", "kitty_pid", "window_id", "agent", "brand", "source", "state", "since", "revision",
           "title", "tab_title", "cwd", "project", "session", "question", "progress",
           "limit_reset", "error", "action", "muted", "account", "reply_id", "menu_id", "menu_fp", "published_at")
HEARTBEAT_S = 10.0     # a kitty with rows rewrites at least this often, so its rows' published_at stays fresh
STALE_S = 30.0         # another kitty's rows this long unpublished are dropped, even while its PID lives (a frozen scanner)
# The variable that picks an agent's config dir, and that dir's default (relative to home): another dir is another account.
_ACCOUNT_VARS = {"claude": ("CLAUDE_CONFIG_DIR", ".claude"), "codex": ("CODEX_HOME", ".codex")}
_LABEL_CHARS = re.compile(r"[^A-Za-z0-9_-]")


def account_label(agent: str, env: dict, home: str) -> str:
    """The account an agent runs under: "" for its default config dir (or none set), else a short label from the dir's
    name ("~/.claude_personal" -> "personal"). Only the agent's own variable counts; the value itself is never kept."""
    var, default = _ACCOUNT_VARS.get(agent, ("", ""))
    raw = str((env or {}).get(var) or "").strip() if var else ""
    if not raw:
        return ""
    path = os.path.normpath(raw)
    if path == os.path.normpath(os.path.join(home, default)):
        return ""
    name = _LABEL_CHARS.sub("", os.path.basename(path)).lstrip("._-")
    for prefix in (agent + "_", agent + "-"):
        if name.lower().startswith(prefix):
            name = name[len(prefix):]
    return name[:32]


def path_for(state_dir: str) -> str:
    return os.path.join(state_dir, NAME)


def _pid(value) -> int | None:
    if isinstance(value, bool) or not isinstance(value, int) or not 0 <= value < 2 ** 40:
        return None
    return value


def _wid(value) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, int) and value >= 0:
        return value
    if isinstance(value, str) and value.isdigit():
        return int(value)
    return None


def _text(value, limit: int) -> str:
    return kittymux_place.clean(str(value or ""))[:limit]


def _short_cwd(cwd: str, home: str) -> str:
    if not cwd:
        return ""
    path = os.path.abspath(cwd)
    root = os.path.abspath(home) if home else ""
    if root and (path == root or path.startswith(root + os.sep)):
        return "~" + path[len(root):]
    return path


def _progress(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = float(value)
    if number < 0 or number > 1:
        return None
    return round(number, 4)


def _epoch(value):
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        return None
    number = int(value)
    if number <= 0 or number >= 2 ** 40:
        return None
    return number


def _alive(pid: int) -> bool:
    """A kitty still runs as `pid`. The pid must name a kitty, not only exist: after a kitty exits, an unrelated process can be
    given its pid, and its rows would then never be pruned."""
    try:
        with open(f"/proc/{pid}/comm", encoding="utf-8", errors="replace") as f:
            return f.read().strip().startswith("kitty")
    except OSError:
        return False


def _row(kitty_pid: int, spec: dict, home: str) -> dict | None:
    if not isinstance(spec, dict):
        return None
    wid = _wid(spec.get("window_id"))
    agent = str(spec.get("agent") or "").strip().lower()
    state = spec.get("state")
    if wid is None or not _AGENT.fullmatch(agent) or state not in kittymux_agents.STATES:
        return None
    action = kittymux_palette.validate_action({"op": "jump", "pid": kitty_pid, "w": str(wid)})
    if action is None:
        return None
    cwd_raw = str(spec.get("cwd") or "")
    cwd = _text(_short_cwd(cwd_raw, home), 240)
    try:
        info = kittymux_git.info(cwd_raw) if cwd_raw else None
    except Exception:
        info = None
    project = ""
    if cwd_raw:
        try:
            project = _text(kittymux_place.facts(cwd_raw, info, home).project, 80)
        except Exception:
            project = ""
    title = _text(kittymux_titles.tidy(spec.get("title") or "", agent, project).text, 200)
    reason = _text(spec.get("reason") or "", 160)
    waiting = state == "waiting" and bool(reason)
    failed = state == "error" and bool(reason)
    row = {
        "key": f"w{kitty_pid}.{wid}",
        "kitty_pid": kitty_pid,
        "window_id": wid,
        "agent": agent,
        "brand": kittymux_agents.brand_of(agent),
        "source": "agent",
        "state": state,
        "since": None,
        "revision": None,
        "title": title,
        "tab_title": _text(spec.get("tab_title") or "", 80),
        "cwd": cwd,
        "project": project,
        "session": _text(spec.get("session") or "", 80),
        "question": reason if waiting else None,
        "progress": _progress(spec.get("progress")),
        "limit_reset": _epoch(spec.get("limit_reset")) if state == "limited" else None,
        "error": reason if failed else None,
        "action": action,
        "muted": bool(spec.get("muted")),     # `kittymux mute`: still listed, never "needs you", no popup or bell
        "account": _LABEL_CHARS.sub("", str(spec.get("account") or ""))[:32],   # account_label: "" is the default config dir
        "reply_id": str(spec.get("reply_id") or ""),       # kittymux_reply: what a reply to this pane must name; "" when its agent is not at its normal prompt
        "menu_id": str(spec.get("menu_id") or ""),         # what a no to the menu on its screen must name, good once
        "menu_fp": str(spec.get("menu_fp") or ""),         # and that request's words, as its inbox event has them (prompt_fp)
        "published_at": None,                 # set by publish: when this kitty last wrote its rows (readers drop stale ones)
    }
    return {k: row[k] for k in _FIELDS}


def _signature(doc: dict) -> str:
    """What the file says, minus the clocks (t and each row's published_at): an equal signature needs no rewrite."""
    body = {k: v for k, v in doc.items() if k != "t"}
    if isinstance(body.get("agents"), list):
        body["agents"] = [{k: v for k, v in r.items() if k != "published_at"} if isinstance(r, dict) else r for r in body["agents"]]
    return json.dumps(body, sort_keys=True, ensure_ascii=False, separators=(",", ":"))


def _beat_due(current: dict, kitty_pid: int, now: float) -> bool:
    """This kitty has rows in the file whose published_at is older than HEARTBEAT_S (or missing)."""
    for r in current.get("agents") or []:
        if isinstance(r, dict) and r.get("kitty_pid") == kitty_pid:
            t = r.get("published_at")
            if not isinstance(t, (int, float)) or isinstance(t, bool) or now - t >= HEARTBEAT_S:
                return True
    return False


def _read(path: str) -> dict:
    try:
        with open(path, encoding="utf-8") as f:
            doc = json.load(f)
    except (OSError, ValueError, UnicodeError):
        return {}
    return doc if isinstance(doc, dict) else {}


def _keep(row: dict, kitty_pid: int, alive, now: float | None = None) -> bool:
    other = _pid(row.get("kitty_pid"))
    if other is None or other == kitty_pid:
        return False
    t = row.get("published_at")
    if now is not None and isinstance(t, (int, float)) and not isinstance(t, bool) and now - t > STALE_S:
        return False                         # that kitty lives but has said nothing for too long: its rows are not news
    try:
        return bool(alive(other))
    except Exception:
        return False


def _numbers(values) -> list[int]:
    return [n for n in values if type(n) is int and n > 0]


def _apply_since(row: dict, previous: dict, now: float, top: int) -> int:
    """When this state began and its number. `top` is the highest number given to any pane so far, and the new highest is returned: every
    change gets a higher one, so one number says what a reader has seen of all panes (kittymux_events)."""
    old = previous.get(row["key"], {})
    same = old.get("state") == row["state"]
    if same and _numbers([old.get("revision")]):
        row["revision"] = old["revision"]
    else:
        top = row["revision"] = max(top + 1, int(now * 1_000_000))
    since = old.get("since") if same else None
    if isinstance(since, (int, float)) and not isinstance(since, bool):
        row["since"] = since
    else:
        row["since"] = round(float(now), 1)
    return top


def _counts(rows: list) -> dict:
    counts = {name: 0 for name in COUNTS}
    for row in rows:
        state = row.get("state")
        if state in counts:
            counts[state] += 1
    return counts


def _write(path: str, text: str) -> None:
    """Replace the file in one step, without waiting for the disk: this runs on kitty's main thread, and an fsync there held
    typing for 5 to 60 ms. Each kitty writes its rows again, and a reader takes a damaged file for an empty one."""
    tmp = f"{path}.{os.getpid()}.tmp"
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(text)
        os.replace(tmp, path)
    except Exception:
        try:
            os.unlink(tmp)
        except OSError:
            pass
        raise


def file_signature(path: str, st: os.stat_result) -> tuple:
    return (path, st.st_ino, st.st_mtime_ns, st.st_size)


def publish(state_dir: str, kitty_pid: int, specs, now: float, alive=None, home: str | None = None,
            report: list | None = None) -> bool:
    """Replace this kitty's rows. True only when the file was replaced. Never raises."""
    try:
        pid = _pid(kitty_pid)
        if pid is None:
            return False
        home = home if home is not None else os.path.expanduser("~")
        fresh = []
        for spec in specs or []:
            row = _row(pid, spec, home)
            if row is not None:
                fresh.append(row)
        check = alive or _alive
        import fcntl
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        lock = os.open(os.path.join(state_dir, "agents.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            dest = path_for(state_dir)
            current = _read(dest)
            old = [r for r in current["agents"] if isinstance(r, dict)] if isinstance(current.get("agents"), list) else []
            previous = {r.get("key"): r for r in old if r.get("kitty_pid") == pid}
            top = max(_numbers([current.get("revision"), *(r.get("revision") for r in old)]), default=0)
            for row in fresh:
                top = _apply_since(row, previous, now, top)
                row["published_at"] = round(float(now), 1)
            rows = [r for r in old if _keep(r, pid, check, now)] + fresh
            rows.sort(key=lambda r: (RANK.index(r["state"]) if r.get("state") in RANK else len(RANK), str(r.get("key") or "")))
            doc = {"version": VERSION, "t": round(float(now), 1), "revision": top, "agents": rows, "counts": _counts(rows),
                   "needs_you": sum(1 for r in rows if r.get("state") in kittymux_agents.NEEDS_YOU and not r.get("muted"))}
            changed = _signature(current) != _signature(doc) or _beat_due(current, pid, now)
            if changed:
                _write(dest, json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n")
            if report is not None:
                # Only this lock ties the empty result to the file we actually checked.
                report.append((len(rows), None if rows else file_signature(dest, os.stat(dest))))
            return changed
        finally:
            os.close(lock)
    except Exception:
        return False
