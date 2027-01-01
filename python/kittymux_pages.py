"""The palette's pages that are not commands: usage, inbox, one request, settings, keys. Pure: data in, palette items out
(kittymux_palette's shape). Beside a title and a right-hand text an item may carry `meter` (0-100, with `tone`), `toggle` (on or
off) and `help` (one line shown at the foot while the row is picked)."""
from __future__ import annotations

from collections import Counter
import time
from typing import NamedTuple

import kittymux_agents
import kittymux_answer
import kittymux_meters as M
import kittymux_palette as P
import kittymux_switches as SW
from kittymux_modal import ALIAS  # noqa: F401 (the card reads it here)

PERIOD = {"5h": "5 hours", "day": "Today", "today": "Today", "wk": "Week", "week": "Week", "mo": "Month", "cap": "Limit"}
SHOW_AGE_S = 300


class Page(NamedTuple):
    title: str                 # beside the search field; "" on the palette itself
    hint: str                  # the empty field's words
    keys: str = "Enter opens it"      # at the foot, right
    empty: str = "Nothing here."


PAGES = {
    "palette": Page("", "Search tabs, agents and actions", ""),
    "activity": Page("Activity", "Search", "Enter goes there", "No agent is running."),
    "request": Page("Request", "", "", "This request is gone."),
    "usage": Page("Usage", "Search", "", "No usage data yet."),
    "settings": Page("Settings", "Search", "Enter switches it"),
    "keys": Page("Keys", "Search", ""),
    "themes": Page("Themes", "Search", "Tab dark, light · Enter uses it"),
    "projects": Page("Projects", "Search", ""),
    "project": Page("", "", ""),
    "folders": Page("Open a folder", "Search", "→ opens · ← goes up · Enter starts"),
    "goto": Page("Go to folder", "Search", "→ opens · ← goes up · Enter goes there"),
    "running": Page("Still running", "Search", "Enter opens it", "Every Rex pane is open here."),
    "forwards": Page("Port forwards", "Type a port", "Enter Open    Delete Stop    Esc Close", "No ports are forwarded."),
    "tab": Page("", "Search", "", "This tab is gone."),
    "session": Page("Rex session", "Search", "Enter opens it"),
}


def span(seconds) -> str:
    """4d 19h / 3h 50m / 9m / now."""
    s = M.num(seconds)
    if s is None:
        return ""
    m = int(s // 60)
    d, h, mm = m // 1440, m % 1440 // 60, m % 60
    if d:
        return f"{d}d {h}h" if h else f"{d}d"
    if h:
        return f"{h}h {mm}m" if mm else f"{h}h"
    return f"{mm}m" if mm else "now"


def _amount(meter: dict) -> str:
    v = M.num(meter.get("value"))
    if v is None:
        return ""
    n = M._short(v) if v >= 1000 else str(int(v))
    return f"{n} {'tokens' if meter.get('unit') == 'tok' else meter.get('unit') or ''}".strip()


def _duration(seconds):
    return "under 1m" if seconds < 60 else span(round(seconds / 60) * 60)


def _age(stamp, now):
    stamp = M.num(stamp)
    if not stamp or stamp < 0 or stamp > now:
        return "Age unknown"
    age = now - stamp
    return f"{span(age)} ago" if age >= SHOW_AGE_S else ""


def _limits(account, collected, now, live):
    """Time-to-reset is measured at collection. Sample age may be much older."""
    out = []
    sample = account.get("sample_ts", collected)
    rows = account.get("rows")
    for raw in rows[:M.MAX_ROWS] if isinstance(rows, list) else []:
        if not isinstance(raw, dict):
            continue
        live_rows = live.get("rows")
        is_live = isinstance(live_rows, list) and raw in live_rows
        stamp = live.get("ts") if is_live else None
        observed = M.num(stamp if is_live else sample)
        age = _age(observed, now)
        sample_age = now - observed if observed else None
        stale = sample_age is None or not 0 <= sample_age <= M.MAX_SAMPLE_AGE or bool(is_live and live.get("error"))
        if is_live and live.get("error") and not age:
            age = f"{_duration(max(0, now - stamp))} ago"
        measured = M.num(stamp if is_live else collected)
        elapsed = max(0, now - (measured or now))
        raw = dict(raw, label=M.display_name(raw.get("label")), text=M.display_name(raw.get("text")))
        for m in M.meters({"rows": [raw]}):
            key = m["label"].lower()
            title = PERIOD.get(key, M.display_name(m["label"]).capitalize() or "Limit")
            row = dict(P._item("", title), usage="info", age=age)
            if observed and 0 < observed <= now:
                row["sample_ts"] = observed
            if m["kind"] == "quota":
                rem = m["rem_s"]
                if rem is not None:
                    rem -= elapsed
                    if rem <= 0:
                        row.update(detail="Reset passed", right="Awaiting sample")
                        out.append(row)
                        continue
                reset = "Resets in " + _duration(rem) if rem else ""
                if m["clock"]:
                    row.update(detail=age or reset, right="Window open")
                else:
                    # Legacy text and inferred periods are fine for labels, never for projections.
                    window = M.num(raw.get("window_s"))
                    if stale or raw.get("inferred_window") or not measured or not 0 < measured <= now or not M.num(raw.get("rem_s")):
                        window = None
                    used = M.num(raw.get("pct"))
                    if used is None or used < 0:
                        continue
                    used = min(100, used)
                    left = 100 - used
                    tone, marker, end = M.pace(used, rem, window, sample_age)
                    if window and rem and sample_age and marker is None:
                        # A past projection is not proof of exhaustion.
                        _, _, prior = M.pace(used, rem + sample_age, window)
                        if prior is not None and prior <= sample_age:
                            stale = True
                            age = row["age"] = f"{_duration(sample_age)} ago"
                    value = "<1% left" if 0 < left < 1 else f"{int(left)}% left"
                    forecast = ("Used up" if not left else "Out in " + _duration(end) + " at average pace" if end is not None
                                else "Lasts at average pace" if marker is not None else "")
                    short = ("Back in " + _duration(rem) if not left and rem else "Used up" if not left
                             else "Out in " + _duration(end) if end is not None else value)
                    detail = " · ".join(filter(None, (age, reset)))
                    row.update(usage="limit", meter=left, marker=marker, tone=tone, end=end, stale=stale,
                               short=age if stale else short, right=value, detail=detail, forecast=forecast)
            elif m["kind"] == "counter":
                row.update(right=_amount(m), detail=age or " · ".join(m["chips"]))
            elif key == "plan" or (key == "cap" and m.get("tone") == "hot"):
                continue
            else:
                row.update(right=M.display_name(m.get("text")), detail=age)
            out.append(row)
    if not out:
        status = M.summary(account)["status"]
        text = {"error": "Could not be read", "pending": "Reading…"}.get(status, "Nothing used yet")
        out.append(dict(P._item("", text), usage="info", age=""))
    return out


def _risk(limit):
    left, end = limit["meter"], limit["end"]
    # A missing window must not bury the last few percent under a distant
    # weekly forecast. A known imminent exhaustion still takes precedence.
    priority = (0 if not left else 1 if end is not None and end <= 1800 else
                2 if left < 10 and limit["marker"] is None else 3 if end is not None else 4)
    return limit["stale"], priority, end or 0, left


def _headline(choices):
    if not choices:
        return "Usage", "No current quota available."
    current = [c for c in choices if not c[2]["stale"]]
    if not current:
        _, title, limit = max(choices, key=lambda c: c[2].get("sample_ts", 0))
        age = limit["age"] if limit.get("sample_ts") else "Sample time unknown"
        return f"{title} had {limit['right']}", f"{age}. No forecast from old data."
    provider, title, limit = min(current, key=lambda c: _risk(c[2]))
    end = limit["end"]
    if not limit["meter"]:
        first = f"{title} is used up"
    elif end is not None:
        first = f"{title} runs out in about {_duration(end)}"
    else:
        first = f"{title} has {limit['right']}"
    roomy = [(name == provider, other["meter"], who, other["right"]) for name, who, other in current
             if other is not limit and other["tone"] == "calm" and other["meter"] > limit["meter"]]
    second = ""
    if limit["tone"] == "calm":
        second = "At the average pace so far, it lasts until reset."
    elif roomy:
        _, _, who, value = max(roomy)
        second = f"{who} has {value}."
    elif limit["detail"]:
        second = limit["detail"] + "."
    return first, second


def usage(data, now: float | None = None, *, opened=None) -> list:
    """Provider rows and their optional children. None expands everything for plain output."""
    if not isinstance(data, dict) or not isinstance(data.get("providers"), list):
        return []
    now = time.time() if now is None else now
    live = data.get("live") if isinstance(data.get("live"), dict) else {}
    out, choices, samples = [], [], []
    providers = {}
    for p in data["providers"][:32]:
        if isinstance(p, dict) and (name := M.display_name(p.get("name"), 32).lower()):
            providers.setdefault(name, []).extend((p, a, label, plan) for a, label, plan in M.accounts(p))
    order = ["claude", "codex", "cursor"]
    for name in sorted(providers, key=lambda n: order.index(n) if n in order else len(order)):
        accounts = providers[name]
        if not accounts:
            continue
        title = kittymux_agents.product_label(name)
        expanded = opened is None or name in opened
        children, minis = [], []
        counts = Counter(a[2] for a in accounts)
        seen = Counter()
        for account_index, (p, account, label, plan) in enumerate(accounts):
            if counts[label] > 1:
                seen[label] += 1
                label = f"{label} {seen[label]}"
            stamp = account.get("collected_at", p.get("collected_at", p.get("cache_ts", data.get("ts"))))
            source = live.get(name) if account is p else None
            limits = _limits(account, stamp, now, source if isinstance(source, dict) else {})
            worst = min((r for r in limits if r["usage"] == "limit"), key=_risk, default=None)
            minis.append(worst)
            show_label = len(accounts) > 1 or bool(M.display_name(account.get("label")))
            if worst:
                choices.append((name, title + (" " + label if show_label else ""), worst))
            if show_label:
                children.append(dict(P._item("", label, plan if plan != label else ""), usage="account", divider=bool(children)))
            for limit in limits:
                limit["account"] = (account_index, label)
                if (expanded or limit is worst or not worst) and limit.get("sample_ts"):
                    samples.append(limit["sample_ts"])
            children.extend(limits)
        worst = minis[0] or next(filter(None, minis), None)
        info = next(r for r in children if r["usage"] != "account")
        right = worst["short"] if worst else info["age"] or info["right"] or info["title"]
        detail = f"{len(accounts)} accounts" if len(accounts) > 1 else accounts[0][-1]
        head = P._item("", title, detail, agent=name, right=right, action={"op": "usage-fold", "id": name})
        head.update(usage="provider", minis=minis, expanded=expanded, tone=worst["tone"] if worst else "muted",
                    words=" ".join(a[2] for a in accounts))
        out.append(head)
        if expanded:
            children[-1]["last"] = True
            for r in children:
                r["provider"] = name
            out.extend(children)
    if out:
        out[0]["headline"] = _headline(choices)
        if samples:
            age = now - max(samples)
            out[0]["footer"] = "Last sample " + ("just now" if age < 60 else span(age) + " ago")
        else:
            out[0]["footer"] = "Sample time unknown"
    return out


def changed_values(previous, rows):
    """Only roll real samples for the same account and window, never interpolated quotas."""
    def key(r):
        return r.get("provider"), r.get("account"), r["title"]

    old = {key(r): r["right"] for r in previous if r.get("usage") == "limit"}
    changed = False
    for row in rows:
        if row.get("usage") == "limit" and key(row) in old and row["right"] != old[key(row)]:
            row["previous"] = old[key(row)]
            changed = True
    return changed


def request(ev: dict, width: int = 56, room: int = 99) -> list:
    """One agent's whole request, then what you can do about it. Opening its pane is first: an answer is never one key away, and
    none is offered when the request does not fit `room` rows, so you never allow what you could not see."""
    lines = kittymux_answer.request_lines(str(ev.get("body") or ev.get("title") or ""), width, P.wide)
    out = [dict(P._item("", ""), title=(kittymux_answer.CONTINUED if more else "") + line, mono=True) for more, line in lines]      # as drawn: not one space changes
    go = {"op": "jump", "pid": int(ev.get("pid") or 0), "w": str(ev.get("w") or ""), "ack": str(ev.get("id") or "")}
    out.append(P._item("Answer", "Go to its pane", "", action=go))
    if kittymux_answer.can_allow_deny(ev) and len(out) + 2 <= room:
        out.append(P._item("Answer", "Allow", "", action={"op": "answer", "how": "allow"}))
        out.append(P._item("Answer", "Deny", "", action={"op": "answer", "how": "deny"}))
    else:
        out[-1]["help"] = kittymux_answer.jump_only_reason(ev)
    return out


def settings(sdir: str | None = None, env=None, asking: str = "") -> list:
    """Every switch as one row. `asking`: the id of a risky one just picked, which says what it does before a second Enter turns it on."""
    out = []
    for group, switches in SW.by_group():
        for sw in switches:
            on, where, what = SW.resolve(sw.id, sdir, env)
            it = P._item(group, sw.label, f"set by {what}" if where == "env" else "", action={"op": "toggle", "id": sw.id})
            it.update(toggle=on, help=(f"{sw.consequence} Enter again turns it on." if asking == sw.id else sw.help))
            out.append(it)
    return out


def keys(sections) -> list:
    """`sections`: [(heading, [(chord, what it does)])] (kittymux_keysheet)."""
    return [P._item(P._text(head, 40), desc[:1].upper() + desc[1:], "", right=chord) for head, rows in sections for chord, desc in rows]


def tab(got: dict) -> list:
    """What you can do with one tab: `{id, title, muted}`."""
    if not got:
        return []
    act = lambda title, do: P._item(got["title"], title, "", action={"op": "tab", "do": do, "tab": got["id"]})          # noqa: E731
    return [P._item(got["title"], "Go to it", "", action={"op": "focus-tab", "tab": got["id"]}), act("Rename", "rename"), act("Split right", "split"),
            act("Unmute" if got["muted"] else "Mute", "mute"), act("Close", "close")]
