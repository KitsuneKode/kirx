"""kittymux inbox — typed events for everything that deserves your attention, one shared store (pure: no kitty imports; unit-tested).

Where events come from (most authoritative first): what the AGENT itself announced (its own OSC 9/99 notification, captured natively from
kitty's notification pipeline), the agent's hooks, then what we read off its screen. All of them become the same typed event:

    kind      permission | question | limit | done | error | info
    severity  needs-you | warn | info            (derived from kind)
    sources   agent | hook | screen              (who said so)
    source    agent | tool                        (what it is about: an agent, or a tool prompt such as sudo. Old events omit it)
    confidence  high | low                        (a "done" read only off a screen is low: shown in the inbox and the bar, never a popup on its own)

The store is `inbox.jsonl` in the state dir (0600): append-only operations — {"op":"add",…} / {"op":"ack",…} / {"op":"clear"} — so several kitty
processes can write it with O_APPEND and nobody rewrites anyone's data; readers fold it. `inbox-snapshot.json` is the folded newest-first view,
rewritten atomically after every change: the single file a shell widget (Quickshell, eww, waybar) watches. See docs/inbox.md for the contract.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import tempfile

import kittymux_files

KINDS = ("permission", "question", "limit", "done", "error", "info")
SEVERITY = {"permission": "needs-you", "question": "needs-you", "limit": "warn", "error": "warn", "done": "info", "info": "info"}
STATUSES = ("unread", "read", "dismissed")

STORE_MAX_BYTES = 256 * 1024     # compact the log past this size
KEEP_EVENTS = 200                # events kept after compaction (and in the snapshot's backing view)
SNAPSHOT_EVENTS = 60             # events in inbox-snapshot.json
MERGE_WINDOW_S = 45.0            # the same thing reported again inside this window (by another source, or twice) is one event
BODY_MAX = 160
TITLE_MAX = 80

_I = re.IGNORECASE
_CTRL = {c: " " for c in list(range(0, 32)) + [127] + list(range(0x80, 0xA0)) + [0x61c, 0x200e, 0x200f] + list(range(0x202a, 0x202f)) + list(range(0x2066, 0x206a))}


REQUEST_MAX = 2000   # kittymux_state.REQUEST_MAX: a bound request's rows are kept whole up to this, or the event is Jump-only


def clean_rows(text, limit: int = REQUEST_MAX) -> str:
    """A bound request's rows as its card shows them (kittymux_state.request_card): each row kept as drawn, one per line, no control
    characters (a request with any is Jump-only already), bounded (a longer one is Jump-only already)."""
    return "\n".join(row.translate(_CTRL) for row in str(text or "").split("\n"))[:limit]


def clean(text, limit: int) -> str:
    """One line, no control characters, bounded (what an agent sends is untrusted text)."""
    return " ".join(str(text or "").translate(_CTRL).split())[:limit]


# ── classification of what an agent said ──────────────────────────────────────
_LIMIT = re.compile(r"(?:usage|rate|weekly|daily|monthly|5-?hour|session)\s+limit|quota|out\s+of\s+(?:credits|acus?)|credits?\s+(?:exhausted|depleted)"
                    r"|resource\s+has\s+been\s+exhausted|too\s+many\s+requests", _I)
_PERMISSION = re.compile(r"permission|approv|authori[sz]|\ballow\b|confirm|\bproceed\b|\(y/n\)|\bapply\b|\boverwrite\b|make\s+this\s+edit|\brun\s+(?:this|the\s+following)", _I)
_QUESTION = re.compile(r"\?\s*$|\bquestion\b|asks?\s+you|needs?\s+your\s+(?:input|answer|attention|decision|response)|"
                       r"(?:waiting|waits)\s+for\s+(?:your\s+)?(?:answer|response|decision|reply)", _I)
_ERROR = re.compile(r"\b(?:error|failed|failure|crash(?:ed)?|exception|could\s+not|cannot|unable\s+to)\b", _I)
_DONE = re.compile(r"\b(?:turn|task|run|job|agent|session)\s+(?:is\s+)?(?:complete|completed|finished|done)\b|\bfinished\b|\bcompleted\b|\bdone\b"
                   r"|ready\s+for\s+(?:your\s+)?(?:next|review)", _I)
# The whole message says "cancelled", or its subject is a sub-agent. A completion that only mentions either ("Cancelled orders are now hidden") is one.
_NOT_THE_TURN = re.compile(
    r"\W*(?:(?:the\s+)?(?:agent|turn|task|run|job|session|request|response)\s+)*(?:(?:is|was|were|has\s+been|got|finished|complete|completed|done|ended|stopped)\W+)*"
    r"(?:cancelled|canceled|aborted|interrupted)(?:\s+by\s+(?:the\s+)?(?:user|you))?\W*$"
    r"|\W*(?:(?:the|a|one)\s+)?sub[- ]?agent(?:\s+(?:task|run|turn))?\s+(?:is\s+|has\s+)?(?:complete|completed|finished|done|stopped)\b", _I)
_IDLE = re.compile(r"waiting\s+for\s+your\s+input|is\s+idle|awaiting\s+(?:your\s+)?(?:next\s+)?(?:prompt|input)", _I)


def classify_text(title: str, body: str = "", urgency: int | None = None) -> tuple[str, str]:
    """(kind, tag) for a notification an agent sent. Conservative: only specific, documented-looking phrasings are anything but "info" —
    an unrecognised message is recorded as info, never guessed into a completion. `tag` is a short machine label ("idle-notice", …).
    Order: limit > permission > question > error > done > info. `urgency` is kitty's (0 low, 1 normal, 2 critical)."""
    text = f"{title or ''} {body or ''}"
    if _LIMIT.search(text):
        return "limit", ""
    if _IDLE.search(text):
        return "info", "idle-notice"          # "waiting for your input": the agent has been idle since it finished — not a new completion
    if _PERMISSION.search(text):
        return "permission", ""
    if _QUESTION.search(text):
        return "question", ""
    if _ERROR.search(text):
        return "error", ""
    if _DONE.search(text):
        if _NOT_THE_TURN.match(title or "") or _NOT_THE_TURN.match(body or ""):
            return "info", ""                 # you stopped it, or only an agent inside the turn finished
        return "done", ""
    return "info", ""


_RESET_IN = re.compile(r"(?:resets?|available|try\s+again)\s+in\s+((?:\d+\s*[dhms]\s*)+)", _I)
_RESET_AT = re.compile(r"(?:resets?|available|try\s+again)\s+(?:at\s+)?(\d{1,2})(?::(\d{2}))?\s*(am|pm)\b", _I)
_UNIT = {"d": 86400, "h": 3600, "m": 60, "s": 1}


def action(ev: dict) -> dict:
    """What opening this event does: to its pane, or, for an agent on another machine that has none here, to its Rex session."""
    eid = str(ev.get("id") or "")
    if isinstance(ev.get("rex"), dict):
        return {"op": "rex-event", "id": eid}
    return {"op": "jump", "pid": ev.get("pid"), "w": ev.get("w"), "ack": ev.get("id")}


def parse_reset(text: str, now: float, tz_offset_s: float = 0.0) -> float | None:
    """When a usage limit lifts, as epoch seconds, from phrasings like "resets in 10h 50m" or "resets at 5pm"; None if there is no such hint.
    Best effort by design: the result only labels the inbox entry and de-duplicates repeats, nothing depends on it being exact."""
    m = _RESET_IN.search(text or "")
    if m:
        total = sum(int(n) * _UNIT[u.lower()] for n, u in re.findall(r"(\d+)\s*([dhms])", m.group(1), _I))
        return now + total if total > 0 else None
    m = _RESET_AT.search(text or "")
    if m:
        hour = int(m.group(1)) % 12 + (12 if m.group(3).lower() == "pm" else 0)
        minute = int(m.group(2) or 0)
        if hour > 23 or minute > 59:
            return None
        local = now + tz_offset_s
        midnight = local - (local % 86400)
        target = midnight + hour * 3600 + minute * 60
        if target <= local:
            target += 86400
        return target - tz_offset_s
    return None


# ── events ────────────────────────────────────────────────────────────────────
_SEQ = [0]


def prompt_fp(text) -> str:
    """A fingerprint of a request exactly as the scanner read it off the screen (kittymux_state.request_text); '' for none. It binds an
    inline Allow / Deny to that request (kittymux_answer) and holds no words, so private mode keeps it."""
    text = str(text or "")
    return hashlib.sha256(text.encode("utf-8", "replace")).hexdigest()[:16] if text.strip() else ""


def _bound(prompt, prompt_cols) -> bool:
    return bool(prompt_fp(prompt)) and isinstance(prompt_cols, int) and 0 < prompt_cols < 10000


def make_event(kind: str, agent: str, window: int | str, source: str, now: float, *, pid: int = 0, tab: str = "", title: str = "",
               body: str = "", confidence: str = "high", reset_at: float | None = None, private: bool = False, tag: str = "",
               origin: str = "agent", prompt: str = "", prompt_cols: int = 0, prompt_jump: str = "") -> dict:
    """A new event dict. `source` is who reported it (agent, hook, screen). `origin` is what it is about (`source` on the event: agent or tool).
    `private` drops the body (the agent's own words may contain a command or a path). `prompt` is the prompt the scanner read off the
    screen for this moment, `prompt_cols` the pane's width then: only the fingerprint and the width are kept (`prompt_fp`, `prompt_cols`),
    and only together."""
    if kind not in KINDS:
        kind = "info"
    _SEQ[0] += 1
    ev = {"op": "add", "id": f"{int(now * 1000):x}-{pid}-{_SEQ[0]}", "t": round(now, 1), "pid": pid, "w": str(window), "kind": kind,
          "severity": SEVERITY[kind], "agent": clean(agent, 24), "tab": clean(tab, TITLE_MAX), "title": clean(title, TITLE_MAX),
          "body": "" if private else clean_rows(body) if _bound(prompt, prompt_cols) else clean(body, BODY_MAX), "sources": [source], "source": origin if origin in ("agent", "tool") else "agent",
          "confidence": confidence, "status": "unread", "count": 1}
    if tag:
        ev["tag"] = clean(tag, 24)
    if _bound(prompt, prompt_cols):
        ev["prompt_fp"], ev["prompt_cols"] = prompt_fp(prompt), prompt_cols
        if prompt_jump in PROMPT_JUMPS:
            ev["prompt_jump"] = prompt_jump     # bound, but its card cannot show it as drawn: Jump-only (kittymux_answer.jump_only_reason)
    if reset_at:
        ev["reset_at"] = round(reset_at)
    return ev


_GENERIC = re.compile(r"^(?:\w[\w .-]{0,30}\s)?(?:needs your (?:permission|attention|input|approval)|is waiting for your (?:input|answer|response))\.?$", _I)


def generic_body(text: str) -> bool:
    """An agent's stock line for a moment ("Claude needs your permission"), not what it actually asks."""
    return bool(_GENERIC.match(str(text or "").strip()))


def merge_key(ev: dict) -> tuple:
    """Two events with the same key inside MERGE_WINDOW_S are the same occurrence reported twice (by the agent's own notification AND the
    screen scan, say). A limit is one occurrence per agent per reset, whichever window noticed it."""
    if ev.get("kind") == "limit":
        return ("limit", ev.get("pid"), ev.get("agent"), ev.get("reset_at", 0) // 3600)
    if isinstance(remote := ev.get("rex"), dict):
        return (ev.get("kind"), str(remote.get("server")), str(remote.get("session")), ev.get("w"))
    if isinstance(ev.get("hook_id"), str):
        return (ev.get("kind"), ev.get("pid"), ev.get("w"), ev["hook_id"])
    return (ev.get("kind"), ev.get("pid"), ev.get("w"))


PROMPT_JUMPS = ("spacing", "chars", "long")   # why a bound event is still Jump-only (kittymux_state.request_card, same screen read)
SHOWN = ("title", "body", "tag")   # what an event's card shows of the request (the header's agent and tab are the pane, not the request)


def fold(ops: list[dict]) -> list[dict]:
    """Replay the append-only log into the current events in append order. Unknown/damaged operations are ignored."""
    events: dict[str, dict] = {}
    order: list[str] = []
    recent: dict[tuple, str] = {}                 # merge key -> id of the newest event with it
    for op in ops:
        if not isinstance(op, dict):
            continue
        kind = op.get("op")
        if kind == "add" and isinstance(op.get("id"), str) and op.get("kind") in KINDS:
            key = merge_key(op)
            prev = events.get(recent.get(key, ""))
            # the window is symmetric: a report appended out of order (two kitty processes, a skewed clock) must not merge into an event it is hours away from
            if not op.get('_folded') and prev is not None and abs(op.get("t", 0) - prev.get("t", 0)) <= MERGE_WINDOW_S and prev.get("status") == "unread":
                prev["count"] = prev.get("count", 1) + 1
                prev["t0"] = min(prev.get("t0", prev.get("t", 0)), op.get("t", 0))
                prev["t"] = max(prev.get("t", 0), op.get("t", 0))             # the newest report; it never moves backwards
                prev["sources"] = sorted(set(prev.get("sources", [])) | set(op.get("sources", [])))
                if op.get("confidence") == "high":
                    prev["confidence"] = "high"                      # any authoritative source upgrades it
                # one subject: the agent travels with the source. The prompt binding is the request the card was made for, and the
                # card shows only what that binding was made with: the report that binds it sets the card's words (an earlier report,
                # about whatever, never stays on a bound card); after that only a report carrying the same pair may change them, any
                # other report adds to the count but cannot change the card, and another request (a different pair) makes the
                # event Jump-only. So Allow / Deny always answer the request the card shows.
                bound = (prev.get("prompt_fp"), prev.get("prompt_cols")) if prev.get("prompt_fp") else None
                same = bound is not None and (op.get("prompt_fp"), op.get("prompt_cols")) == bound
                fields = ("body", "title", "tab", "reset_at", "tag", "source", "agent")
                if op.get("prompt_fp") and bound is None:
                    prev["prompt_fp"], prev["prompt_cols"] = op["prompt_fp"], op.get("prompt_cols")   # a pair, never mixed
                    if op.get("prompt_jump"):
                        prev["prompt_jump"] = op["prompt_jump"]
                    for field in SHOWN:
                        prev[field] = op.get(field) or ""
                    if not prev["tag"]:
                        del prev["tag"]
                    fields = ("tab", "reset_at", "source", "agent")
                elif bound is not None and not same:
                    if op.get("prompt_fp"):
                        prev["prompt_changed"] = True
                    fields = ("tab", "reset_at", "source", "agent")      # it cannot change what a bound card shows
                for field in fields:
                    if op.get(field):
                        # the question read off the screen beats the agent's stock line for the same moment
                        if field == "body" and prev.get("body") and generic_body(op["body"]) and not generic_body(prev["body"]):
                            continue
                        prev[field] = op[field]
                continue
            ev = {k: v for k, v in op.items() if k not in ('op', '_folded')}
            ev.setdefault("t0", ev.get("t", 0))                      # when it FIRST appeared (`t` moves to the newest report of a merged event)
            events[ev["id"]] = ev
            order.append(ev["id"])
            recent[key] = ev["id"]
        elif kind == "ack":
            targets = op.get("ids") or []
            for eid in order:
                ev = events[eid]
                if eid in targets or (op.get("w") is not None and str(op["w"]) == ev.get("w") and str(op.get("pid", ev.get("pid"))) == str(ev.get("pid"))):
                    if ev.get("status") == "unread":
                        ev["status"] = op.get("status") if op.get("status") in STATUSES else "read"
                        ev["ack_t"] = op.get("t", 0)                    # when you first looked at it (focused its window, read or dismissed it)
                        if op.get("auto"):
                            ev["ack_auto"] = True                       # automatic settle / retire_gone, not a user action
        elif kind == "away_seen":
            targets = set(op.get("ids") or ())
            seen_t = op.get("t", 0)
            for eid in order:
                if eid in targets:
                    events[eid]["away_seen_t"] = seen_t
        elif kind == "restore":                                    # an undone dismissal: the event is unread again, as if it had never been looked at
            ids = op.get("ids")
            for eid in ids if isinstance(ids, list) else []:
                ev = events.get(eid) if isinstance(eid, str) else None
                if ev is not None and ev.get("status") == "dismissed":
                    ev["status"] = "unread"
                    ev.pop("ack_t", None)
                    ev.pop("ack_auto", None)
        elif kind == "clear":
            for ev in events.values():
                if ev.get("status") == "unread" or op.get("all"):
                    if ev.get("status") == "unread":
                        ev["ack_t"] = op.get("t", 0)
                    ev["status"] = "dismissed"
    return [events[i] for i in order]


def matching_unread(state_dir: str, ev: dict) -> dict | None:
    """The still-unread event `ev` would merge into, or None. Reads the log and does not write it."""
    try:
        existing = fold(read_ops(store_path(state_dir)))
    except Exception:
        return None
    key = merge_key(ev)
    for old in reversed(existing):
        if merge_key(old) == key and old.get("status") == "unread" and abs(ev.get("t", 0) - old.get("t", 0)) <= MERGE_WINDOW_S:
            return old
    return None


def _retained(events: list[dict], limit: int, keep_id: str | None = None) -> list[dict]:
    """Bound by attention, then recency; preserve folded replay order."""
    limit = max(0, limit)
    indexed = list(enumerate(events))

    def priority(item):
        index, event = item
        unread = event.get("status") == "unread"
        rank = 0 if unread and event.get("severity") == "needs-you" else 1 if unread else 2
        return rank, -event.get("t", 0), -index

    kept = [item for item in indexed if keep_id is not None and item[1].get("id") == keep_id][:limit]
    remaining = [item for item in indexed if keep_id is None or item[1].get("id") != keep_id]
    kept.extend(sorted(remaining, key=priority)[:limit - len(kept)])
    return [event for _, event in sorted(kept, key=lambda item: item[0])]


def snapshot(events: list[dict], now: float, limit: int = SNAPSHOT_EVENTS) -> dict:
    """Schema v1: full retained-store counts, attention before history, included events newest first."""
    newest = sorted(_retained(events, min(SNAPSHOT_EVENTS, limit)), key=lambda event: event.get('t', 0), reverse=True)
    unread = [e for e in events if e.get("status") == "unread"]
    return {"version": 1, "updated": round(now, 1), "unread": len(unread),
            "needs_you": sum(1 for e in unread if e.get("severity") == "needs-you"), "events": newest}


def compact(events: list[dict], keep_id: str | None = None) -> list[dict]:
    """Rebuild at most KEEP_EVENTS by attention then recency, preserving this write's canonical event if supplied."""
    out = []
    for ev in _retained(events, KEEP_EVENTS, keep_id):
        op = dict(ev)
        op["op"] = "add"
        # This is an already-folded occurrence, not a fresh report. Retention may
        # remove an intervening event with the same key; do not merge across it.
        op['_folded'] = True
        out.append(op)
    return out


# ── the store (files) ─────────────────────────────────────────────────────────
def store_path(state_dir: str) -> str:
    return os.path.join(state_dir, "inbox.jsonl")


def snapshot_path(state_dir: str) -> str:
    return os.path.join(state_dir, "inbox-snapshot.json")


def read_ops(path: str) -> list[dict]:
    try:
        with kittymux_files.open_state(path) as f:
            lines = f.read().decode("utf-8", "replace").split("\n")
    except OSError:
        return []
    out = []
    for line in lines:
        try:
            out.append(json.loads(line))
        except ValueError:
            continue
    return out


def _append(path: str, op: dict) -> int:
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_APPEND | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        os.write(fd, (json.dumps(op, separators=(",", ":")) + "\n").encode("utf-8"))
        return os.fstat(fd).st_size
    finally:
        os.close(fd)


def _write_atomic(path: str, data: str) -> None:
    with tempfile.NamedTemporaryFile(dir=os.path.dirname(path), mode="w", encoding="utf-8", delete=False) as f:
        try:
            f.write(data)
            f.flush()
            os.replace(f.name, path)
        except BaseException:
            os.unlink(f.name)
            raise


def _locked(state_dir: str, wait: bool = True):
    """The inbox lock's fd. wait=False: None when another process holds it (never block kitty's main thread on it)."""
    import fcntl
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    fd = os.open(os.path.join(state_dir, "inbox.lock"), os.O_WRONLY | os.O_CREAT | os.O_NOFOLLOW | os.O_NONBLOCK, 0o600)
    try:
        fcntl.flock(fd, fcntl.LOCK_EX if wait else fcntl.LOCK_EX | fcntl.LOCK_NB)
    except BlockingIOError:
        os.close(fd)
        return None
    return fd


def _refresh(state_dir: str, now: float, keep_id: str | None = None, events=None) -> list[dict]:
    """Fold the log, compact it if it grew past STORE_MAX_BYTES, rewrite the snapshot. Caller holds the lock."""
    path = store_path(state_dir)
    if events is None:
        events = fold(read_ops(path))
    try:
        if os.path.getsize(path) > STORE_MAX_BYTES:
            _write_atomic(path, "".join(json.dumps(op, separators=(",", ":")) + "\n" for op in compact(events, keep_id)))
            events = _retained(events, KEEP_EVENTS, keep_id)
    except OSError:
        pass
    _write_atomic(snapshot_path(state_dir), json.dumps(snapshot(events, now), separators=(",", ":")))
    return events


def store(state_dir: str, ev: dict, *, wait: bool = True) -> tuple[bool, dict] | None:
    """Return (is_new, canonical event), or None on contention when wait=False. Raises when it could not be written down."""
    fd = _locked(state_dir, wait)
    if fd is None:
        return None
    try:
        path = store_path(state_dir)
        _append(path, ev)
        events = fold(read_ops(path))
        # The last add either created the last occurrence of this key or merged into it.
        key = merge_key(ev)
        canonical = next(event for event in reversed(events) if merge_key(event) == key)
        try:
            _refresh(state_dir, ev["t"], canonical["id"], events)
        except Exception:
            pass                                         # it is in the log, and the next write brings the list up to date
        return canonical["id"] == ev["id"], canonical
    finally:
        os.close(fd)


def add(state_dir: str, ev: dict, *, wait: bool = True) -> tuple[bool, dict] | None:
    """The same for whoever shows the event now, written down or not."""
    try:
        return store(state_dir, ev, wait=wait)
    except Exception:
        return True, ev


def ack(state_dir: str, now: float, *, ids: list | None = None, window: str | int | None = None, pid: int | None = None,
        status: str = "read", wait: bool = True, auto: bool = False) -> bool:
    """Mark events read (or dismissed): by id, or everything of one window (when you focus it). wait=False skips (False)
    when the inbox is busy instead of blocking. `auto=True` marks automatic settlements/retirements so readers can tell
    them apart from user acknowledgements."""
    try:
        op = {"op": "ack", "t": round(now, 1), "status": status}
        if auto:
            op["auto"] = True
        if ids:
            op["ids"] = list(ids)
        if window is not None:
            op["w"] = str(window)
            if pid is not None:
                op["pid"] = pid
        fd = _locked(state_dir, wait)
        if fd is None:
            return False
        try:
            _append(store_path(state_dir), op)
            _refresh(state_dir, now)
        finally:
            os.close(fd)
        return True
    except Exception as e:
        try:
            import kittymux_diag
            kittymux_diag.log_failure(state_dir, "inbox ack", f"{type(e).__name__}: {e}")   # `kittymux doctor` shows it
        except Exception:
            pass
        return False


def mark_away_seen(state_dir: str, now: float, *, ids: list, wait: bool = False) -> bool:
    """Record that the "Since you last looked" palette summary showed these events, using the inbox's own locked log.
    Their `status` stays unread so they remain in Activity and their bound requests remain answerable."""
    clean_ids = [str(i) for i in (ids or ()) if isinstance(i, str) and i]
    if not clean_ids:
        return False
    try:
        fd = _locked(state_dir, wait)
        if fd is None:
            return False
        try:
            _append(store_path(state_dir), {"op": "away_seen", "t": round(now, 1), "ids": clean_ids})
            _refresh(state_dir, now)
        finally:
            os.close(fd)
        return True
    except Exception:
        return False


NEEDS_YOU_KINDS = tuple(k for k, sev in SEVERITY.items() if sev == "needs-you")


def settle(state_dir: str, now: float, *, window: str | int, pid: int | None = None, wait: bool = True) -> int | None:
    """The agent in this window stopped asking (its prompt was answered, or it exited): its unread prompts are read.
    Only the "needs you" kinds; a completion or an error it reported stays news. Returns how many were settled."""
    try:
        ids = [e["id"] for e in load(state_dir) if e.get("status") == "unread" and e.get("kind") in NEEDS_YOU_KINDS
               and str(e.get("w")) == str(window) and (pid is None or e.get("pid") == pid) and e.get("id")]
    except Exception:
        return 0
    if ids and not ack(state_dir, now, ids=ids, wait=wait, auto=True):
        return None
    return len(ids)


def retire_gone(state_dir: str, now: float, alive) -> int:
    """Unread events from a kitty that no longer runs are read: their windows are gone, nobody can look at them, and a
    shell must not show them as news forever. Returns how many (0 writes nothing). It runs on kitty's main thread, so a
    busy inbox is skipped (0), never waited for: the next round retires them."""
    try:
        ids = [e["id"] for e in load(state_dir) if e.get("status") == "unread" and e.get("id")
               and isinstance(e.get("pid"), int) and e.get("pid") > 0 and not alive(e["pid"])]
    except Exception:
        return 0
    if ids and not ack(state_dir, now, ids=ids, wait=False, auto=True):
        return 0
    return len(ids)


def restore(state_dir: str, now: float, ids: list) -> None:
    """Undo a dismissal (only events that are still dismissed come back; anything else is left alone)."""
    try:
        fd = _locked(state_dir)
        try:
            _append(store_path(state_dir), {"op": "restore", "t": round(now, 1), "ids": [i for i in ids if isinstance(i, str)]})
            _refresh(state_dir, now)
        finally:
            os.close(fd)
    except Exception:
        pass


def clear(state_dir: str, now: float, everything: bool = False) -> None:
    try:
        fd = _locked(state_dir)
        try:
            _append(store_path(state_dir), {"op": "clear", "t": round(now, 1), "all": bool(everything)})
            _refresh(state_dir, now)
        finally:
            os.close(fd)
    except Exception:
        pass


def load(state_dir: str) -> list[dict]:
    """The current events, oldest first."""
    return fold(read_ops(store_path(state_dir)))
