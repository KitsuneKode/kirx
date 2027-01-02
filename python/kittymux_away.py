"""Since you last looked — a short command-palette group built strictly from data kirX already records.

Sources (all local, no new scanner, timer, daemon or network call):
  - `inbox.jsonl` (kittymux_inbox): unread events (permission, question, error, limit, done) and user ack / away-seen times
  - `agents.json` (kittymux_agentsnap): live state, muted flag, question/error/reset text, and liveness
  - `tabs.json` (kittymux_tabsnap) + current kitty tabs: open panes so closed panes are never offered as broken jumps
  - `changes-<pid>.json` (kittymux_changes): cached diff summary ("3 files +42 −7") for finished runs

When it appears (it never claims you were away: nothing recorded can prove that):
  kitty does not persist focus or keystroke timestamps to disk. Rather than adding a background tracker or guessing from
  silence alone, this module looks at the inbox's own timeline:
    1. `last_seen` is the newest non-automatic user acknowledgement (`ack_t` where not `ack_auto`) or previous
       `away_seen_t` across the inbox. Automatic settlements (an agent answering itself) and dead-kitty retirements do not
       advance `last_seen`.
    2. Candidate events are unread `permission`/`question`/`error`/`limit`/`done` events not yet marked `away_seen_t`,
       arriving at or after `last_seen`, whose pane is still open, whose agent is not muted, and whose prompt/limit is
       still live.
    3. The group appears ONLY when at least one candidate exists, the oldest candidate has waited at least `AWAY_MIN_S`
       (5 minutes), and `last_seen` (if any) is also at least `AWAY_MIN_S` old. Silence alone never shows the group.

Once the group is on screen the card marks the candidate events with `away_seen` in `inbox.jsonl` so the group does not repeat on the next
open, while leaving their `status` unread so every event and bound request stays in Activity. Acting on a row jumps to its
pane and acknowledges it with the inbox's own rule. Pure: no kitty imports.
"""
from __future__ import annotations

import math
import re
from typing import NamedTuple

import kittymux_agents
import kittymux_agentsnap as AS
import kittymux_changes as CH
import kittymux_inbox as I
import kittymux_logos as L
import kittymux_pages as PG
import kittymux_palette as P
import kittymux_place
import kittymux_quiet as Q
import kittymux_switches as SW
import kittymux_tabsnap as TS

GROUP = "Since you last looked"
MAX_ROWS = 5
AWAY_MIN_S = 300.0
KINDS = ("permission", "question", "error", "limit", "done")
RANK = {"permission": 0, "question": 0, "error": 1, "limit": 2, "done": 3}
STATE_FOR_KIND = {"permission": "waiting", "question": "waiting", "error": "error", "limit": "limited", "done": "done"}
_OPTION_LINE = re.compile(r"^\s*(?:[❯>]\s*)?\d+[.)]\s")


class AwaySummary(NamedTuple):
    items: list             # palette items under GROUP (at most MAX_ROWS + optional "N more in Activity")
    seen_ids: list          # all candidate event ids to mark away_seen on palette open
    covered: set            # {(pid, w)} of all agents represented here (never repeated under Needs you)


def _num(v) -> float | None:
    return float(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(v) else None


def _event_t(ev: dict) -> float | None:
    t = _num(ev.get("t0"))
    return _num(ev.get("t")) if t is None else t


def _pid_int(v) -> int | None:
    if isinstance(v, bool):
        return None
    if isinstance(v, int) and 0 <= v < 2 ** 40:
        return v
    if isinstance(v, str) and v.isdigit():
        return int(v)
    return None


def last_seen_time(events, now: float) -> float | None:
    """Newest non-automatic user inbox acknowledgement or previous away-summary view at or before `now`."""
    best: float | None = None
    for ev in events if isinstance(events, list) else []:
        if not isinstance(ev, dict):
            continue
        for field, ok in (("away_seen_t", True), ("ack_t", not ev.get("ack_auto"))):
            if not ok:
                continue
            t = _num(ev.get(field))
            if t is not None and t <= now + 60 and (best is None or t > best):
                best = t
    return best


def _agents_index(agents, now: float) -> tuple[dict, set]:
    """({(pid, w): row}, {pids present in agents.json}). Stale rows past STALE_S are ignored."""
    by_key: dict[tuple[int, str], dict] = {}
    pids: set[int] = set()
    for row in agents if isinstance(agents, list) else []:
        if not isinstance(row, dict):
            continue
        pid = _pid_int(row.get("kitty_pid"))
        wid = row.get("window_id")
        if pid is None or isinstance(wid, bool) or wid is None or not str(wid).isdigit():
            continue
        pub = _num(row.get("published_at"))
        if pub is not None and now - pub > AS.STALE_S:
            continue
        by_key[(pid, str(wid))] = row
        pids.add(pid)
    return by_key, pids


def _tabs_index(tabs) -> dict[tuple[int, str], dict]:
    by_key: dict[tuple[int, str], dict] = {}
    for t in tabs if isinstance(tabs, list) else []:
        if not isinstance(t, dict):
            continue
        pid = _pid_int(t.get("pid"))
        if pid is None:
            continue
        for w in t.get("windows") or ():
            if not isinstance(w, bool) and str(w).isdigit():
                by_key[(pid, str(w))] = t
    return by_key


def _is_closed(pid: int, w: str, live_windows, agents_by_key: dict, alive) -> bool:
    if isinstance(live_windows, dict):
        if pid in live_windows:
            return w not in live_windows[pid]
        if (pid, w) in agents_by_key:
            return False
        if alive is not None and pid > 0:
            try:
                return not alive(pid)
            except Exception:
                return False
        return False
    if isinstance(live_windows, (set, frozenset)):
        return (pid, w) not in live_windows
    if alive is not None and pid > 0:
        try:
            return not alive(pid)
        except Exception:
            return False
    return False


def _is_resolved(ev: dict, live_agent: dict | None, pid: int, agent_pids: set, now: float) -> bool:
    kind = ev.get("kind")
    if kind in ("permission", "question"):
        if live_agent is not None:
            return live_agent.get("state") != "waiting"
        if ev.get("source", "agent") == "agent" and pid in agent_pids:
            return True                                       # agent exited its pane while kitty still reports agents
        return False
    if kind == "limit":
        reset_at = _num((live_agent or {}).get("limit_reset")) or _num(ev.get("reset_at"))
        if reset_at is not None and now >= reset_at:
            return True
        if live_agent is not None and live_agent.get("state") != "limited":
            return True
        return False
    return False


def _is_muted(pid: int, w: str, live_agent: dict | None, muted_set: set) -> bool:
    if live_agent is not None and live_agent.get("muted"):
        return True
    return (pid, w) in muted_set


def _question_line(body: str) -> str:
    """Best single display line from a possibly multi-line prompt body."""
    lines = [kittymux_place.clean(ln) for ln in str(body or "").splitlines()]
    lines = [ln for ln in lines if ln]
    if not lines:
        return ""
    if len(lines) == 1:
        return lines[0][:100]
    for ln in lines:
        if ln.endswith("?") and not _OPTION_LINE.match(ln):
            return ln[:100]
    for ln in lines:
        if not _OPTION_LINE.match(ln) and not I.generic_body(ln):
            return ln[:100]
    return lines[0][:100]


def _detail(ev: dict, live_agent: dict | None, changes_entry: dict | None, now: float, *, private: bool = False) -> str:
    kind = ev.get("kind")
    if kind in ("permission", "question"):
        if private:
            return ""
        q = kittymux_place.clean(str((live_agent or {}).get("question") or ""))[:100]
        body = _question_line(str(ev.get("body") or ""))
        if body and not I.generic_body(body):
            return body
        if q and not I.generic_body(q):
            return q
        return body or q
    if kind == "error":
        if private:
            return ""
        err = kittymux_place.clean(str((live_agent or {}).get("error") or ""))[:100]
        first = _question_line(str(ev.get("body") or ""))
        return first or err
    if kind == "limit":
        reset_at = _num((live_agent or {}).get("limit_reset")) or _num(ev.get("reset_at"))
        if reset_at is not None and reset_at > now:
            span = PG.span(reset_at - now)
            return f"Resets in {span}" if span and span != "now" else "Resets soon"
        return "Usage limit reached"
    if kind == "done":
        summary = (changes_entry or {}).get("summary") if isinstance(changes_entry, dict) else None
        text = CH.format_summary(summary)
        if text == "no changes":
            return "No changes"
        return text
    return ""


def _right_label(kind: str, age_s: float) -> tuple[str, str, str]:
    """(right text, text-card glyph, tone name): blue needs you, red error, green done."""
    if kind in ("permission", "question"):
        return "Waiting", "●", "warm"
    if kind == "limit":
        return "Limit", "●", "warm"
    if kind == "error":
        return "Failed", "!", "hot"
    age = kittymux_agents.compact_age(age_s)
    return (f"Done · {age}" if age else "Done"), "•", "ok"


def _title_for(ev: dict, live_agent: dict | None, live_tab: dict | None, agent: str) -> str:
    if live_tab and live_tab.get("title"):
        return str(live_tab["title"])
    if live_agent:
        for field in ("title", "tab_title"):
            if live_agent.get(field):
                return str(live_agent[field])
    for field in ("tab", "title"):
        if ev.get(field):
            return str(ev[field])
    return kittymux_agents.product_label(agent) if agent in kittymux_agents.AGENTS else (agent or "agent")


def build(events, *, agents=(), changes: dict | None = None, tabs=(), live_windows=None, muted=(),
          now: float = 0.0, private: bool = False, alive=None, away_min_s: float = AWAY_MIN_S) -> AwaySummary:
    """Pure builder for the 'Since you last looked' palette group. Never touches files or kitty."""
    if not isinstance(events, list) or not events:
        return AwaySummary([], [], set())
    last_seen = last_seen_time(events, now)
    if last_seen is not None and now - last_seen < away_min_s:
        return AwaySummary([], [], set())

    agents_by_key, agent_pids = _agents_index(agents, now)
    tabs_by_key = _tabs_index(tabs)
    muted_set = {(int(p), str(w)) for p, w in (muted or ()) if not isinstance(p, bool) and str(w).isdigit()}
    changes_map = changes if isinstance(changes, dict) else {}

    candidates: list[tuple[tuple[int, str], dict, float]] = []
    for ev in events:
        if not isinstance(ev, dict):
            continue
        if ev.get("status") != "unread" or ev.get("away_seen_t") is not None:
            continue
        kind = ev.get("kind")
        if kind not in KINDS:
            continue
        pid = _pid_int(ev.get("pid"))
        w = str(ev.get("w") or "")
        if pid is None or not w.isdigit():
            continue
        t = _event_t(ev)
        if t is None or t > now + 60:
            continue
        if last_seen is not None and t < last_seen:
            continue
        live_agent = agents_by_key.get((pid, w))
        if _is_muted(pid, w, live_agent, muted_set):
            continue
        if _is_closed(pid, w, live_windows, agents_by_key, alive):
            continue
        if _is_resolved(ev, live_agent, pid, agent_pids, now):
            continue
        candidates.append(((pid, w), ev, t))

    if not candidates:
        return AwaySummary([], [], set())
    oldest_t = min(t for _k, _e, t in candidates)
    if now - oldest_t < away_min_s:
        return AwaySummary([], [], set())

    by_agent: dict[tuple[int, str], list[tuple[dict, float]]] = {}
    seen_ids: list[str] = []
    for key, ev, t in candidates:
        by_agent.setdefault(key, []).append((ev, t))
        eid = ev.get("id")
        if isinstance(eid, str) and eid:
            seen_ids.append(eid)

    winners: list[tuple[tuple[int, str], dict, float]] = []
    for key, group in by_agent.items():
        ev, t = min(group, key=lambda pair: (RANK[pair[0]["kind"]], -pair[1]))
        winners.append((key, ev, t))

    winners.sort(key=lambda row: (RANK[row[1]["kind"]], row[2] if RANK[row[1]["kind"]] == 0 else -row[2], row[0]))

    items: list[dict] = []
    for (pid, w), ev, t in winners[:MAX_ROWS]:
        live_agent = agents_by_key.get((pid, w))
        live_tab = tabs_by_key.get((pid, w))
        agent = str((live_agent or {}).get("agent") or ev.get("agent") or "").strip().lower()
        title = _title_for(ev, live_agent, live_tab, agent)
        project = str((live_tab or {}).get("project") or (live_agent or {}).get("project") or "")
        pid_changes = changes_map.get(pid) or changes_map.get(str(pid)) or {}
        ch_entry = pid_changes.get(w) if isinstance(pid_changes, dict) else None
        detail = _detail(ev, live_agent, ch_entry, now, private=private)
        right, glyph, tone = _right_label(ev["kind"], max(0.0, now - t))
        action: dict = {"op": "jump", "pid": pid, "w": w}
        if isinstance(ev.get("id"), str) and ev["id"]:
            action["ack"] = ev["id"]
        it = P._item(GROUP, title, detail, (glyph, tone), agent, right, action)
        marks = tuple(live_tab.get("marks") or ()) if live_tab else ()
        if not marks:
            if agent in kittymux_agents.AGENTS:
                marks = (L.key_for_agent(agent),)
            elif agent:
                marks = (L.key_for_tool(agent),)
            else:
                marks = ("",)
        it["marks"] = marks
        it["project"] = P._text(project, 40)
        it["away_state"] = STATE_FOR_KIND[ev["kind"]]
        it["event"] = ev
        it["words"] = " ".join(part for part in (project, agent, ev["kind"], right) if part)
        items.append(it)

    extra = len(winners) - len(items)
    if extra > 0:
        more = P._item(GROUP, f"{extra} more in Activity", "", ("▸", "muted"), "", "", {"op": "run", "id": "activity"})
        more["icon"] = "bell"
        more["sub"] = True
        more["away_more"] = True
        items.append(more)

    return AwaySummary(items, seen_ids, set(by_agent.keys()))


def _live_windows_for(state_dir: str, tabs: list, own_pid: int, listing=()) -> dict[int, set[str]]:
    live: dict[int, set[str]] = {}
    doc = TS._load(TS.path_for(state_dir))
    if isinstance(doc, dict):
        for ow in doc.get("windows") or ():
            if not isinstance(ow, dict):
                continue
            pid = _pid_int(ow.get("kitty_pid"))
            if pid is None or not AS._alive(pid):
                continue
            wset = live.setdefault(pid, set())
            for tab in ow.get("tabs") or ():
                for m in (tab.get("members") or ()) if isinstance(tab, dict) else ():
                    if isinstance(m, dict) and not isinstance(m.get("window_id"), bool) and str(m.get("window_id", "")).isdigit():
                        wset.add(str(m["window_id"]))
    own_set = {str(w["id"]) for ow in listing for t in ow.get("tabs") or () for w in t.get("windows") or () if "id" in w}
    for t in tabs if isinstance(tabs, list) else []:
        if not isinstance(t, dict):
            continue
        tpid = _pid_int(t.get("pid"))
        if tpid is None or tpid == own_pid:
            for w in t.get("windows") or ():
                if not isinstance(w, bool) and str(w).isdigit():
                    own_set.add(str(w))
    live[own_pid] = own_set
    return live


def for_palette(state_dir: str, tabs: list, own_pid: int, now: float, listing=()) -> AwaySummary:
    """Read local kirX state and build the summary. `listing`: this kitty's own `ls`, because `tabs` leaves the floating panes out. The card marks `seen_ids` once it is on screen, never before."""
    try:
        events = I.load(state_dir)
    except Exception:
        return AwaySummary([], [], set())
    if not events:
        return AwaySummary([], [], set())
    agents_doc = AS._read(AS.path_for(state_dir))
    agents = agents_doc.get("agents") if isinstance(agents_doc, dict) else []
    live_windows = _live_windows_for(state_dir, tabs, own_pid, listing)

    unread_pids: set[int] = set()
    done_pids: set[int] = set()
    for ev in events:
        if isinstance(ev, dict) and ev.get("status") == "unread" and ev.get("away_seen_t") is None:
            pid = _pid_int(ev.get("pid"))
            if pid is not None and pid > 0:
                unread_pids.add(pid)
                if ev.get("kind") == "done":
                    done_pids.add(pid)

    changes = {pid: CH.load(state_dir, pid) for pid in done_pids}
    muted: set[tuple[int, str]] = set()
    for pid in unread_pids:
        for wid in Q.load_mutes(state_dir, pid):
            muted.add((pid, str(wid)))

    private = SW.enabled("notify-private", state_dir)
    summary = build(events, agents=agents or (), changes=changes, tabs=tabs, live_windows=live_windows,
                    muted=muted, now=now, private=private, alive=AS._alive)
    return summary
