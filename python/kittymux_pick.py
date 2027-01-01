"""One set of picker rows for the CLI and the card. Window listings belong to the caller."""
import json
import os
import shutil
import time

import kittymux_agents
import kittymux_changes
import kittymux_inbox
import kittymux_journal
import kittymux_launcher
import kittymux_meters
import kittymux_palette
import kittymux_sockets


def _risk_table(root) -> dict:
    user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "risk.json")
    return kittymux_launcher.load_risk(os.path.join(root, "assets", "agent-risk.json"), user)


def _headroom_hints(sdir, installed: list) -> dict:
    """{agent: '5h 99% used'} from the usage cache the panel and the overlay keep (never a network call; a cache older than 12 h says nothing)."""
    try:
        path = os.path.join(sdir, "agent-usage.json")
        if os.stat(path).st_size > 2 * 1024 * 1024:
            return {}
        with open(path) as f:
            data = json.load(f)
        if not isinstance(data, dict) or time.time() - float(data.get("ts") or 0) > 12 * 3600:
            return {}
        return kittymux_meters.hints_for(data.get("providers"), installed)
    except (OSError, ValueError, TypeError):
        return {}


def installed_agents() -> list[str]:
    return [a for a in kittymux_launcher.SPAWN_ORDER if shutil.which(a)]


def _settle_after() -> float:
    """Days before an untouched closed conversation counts as settled: $KITTYMUX_SETTLE_DAYS (1–365), default 3."""
    try:
        days = float(os.environ.get("KITTYMUX_SETTLE_DAYS", ""))
        if 1 <= days <= 365:
            return days * 86400
    except ValueError:
        pass
    return kittymux_journal.SETTLE_AFTER_S


def reopenable(records, now: float, since: float = kittymux_journal.MAX_AGE_S) -> list[dict]:
    """Journal entries that were agent sessions, are not running and can be restarted (a command and an existing directory), newest first — each with its `lifecycle`
    (pinned | recent | settled). A pinned one is never aged out, so `since` defaults to the journal's own limit."""
    after = _settle_after()
    out = []
    for e in kittymux_journal.recoverable(kittymux_journal.entries(records, now, since)):
        if os.path.isdir(e.get("cwd", "")):
            e["lifecycle"] = kittymux_journal.lifecycle(e, now, after)
            out.append(e)
    return out


def focus_cwd(data) -> str:
    """Working directory of the focused window of that kitty (what `--cwd=current` will use), else ''."""
    for osw in data or []:
        if osw.get("is_focused"):
            for tab in osw.get("tabs", []):
                if tab.get("is_active"):
                    for w in tab.get("windows", []):
                        if w.get("is_active") or w.get("is_focused"):
                            return w.get("cwd", "")
    return ""


def collect(sdir, now: float, sockets, listing) -> tuple[list, list, list, list]:
    """(unread events, live agent windows across every kitty, closed conversations, installed agents)."""
    events = [e for e in kittymux_inbox.load(sdir) if e.get("status") == "unread"]
    records = kittymux_journal.load(sdir)
    windows = []
    for sock in sockets:
        pid = kittymux_sockets.socket_pid(sock)
        try:
            with open(os.path.join(sdir, f"scan-{pid}.json"), encoding="utf-8") as f:
                verdicts = json.load(f)
        except (OSError, ValueError):
            verdicts = {}
        if not isinstance(verdicts, dict) or not verdicts:
            continue  # no agent rows to enrich with a window listing
        data = listing(sock) or []
        changed = kittymux_changes.load(sdir, pid)
        names = {t["id"]: t["title"] for t in kittymux_palette.tabs_from_ls(data, {}, 0, 0)}
        for osw in data:
            for tab in osw.get("tabs", []):
                for w in tab.get("windows", []):
                    name = names.get(tab.get("id")) or str(w.get("title") or "")
                    v = verdicts.get(str(w.get("id"))) or {}
                    if not isinstance(v, dict) or not v.get("agent"):
                        continue
                    fg = [p.get("cmdline") or [] for p in w.get("foreground_processes", [])]
                    argv = next((c for c in fg if kittymux_agents.agent_in(c) == v["agent"]), fg[0] if fg else [])
                    jkey = kittymux_journal.key_for_window(records, pid, w["id"])
                    delta = kittymux_changes.format_summary(((changed.get(str(w["id"])) or {}).get("summary")))
                    windows.append({"pid": pid, "w": w["id"], "agent": v["agent"], "state": v.get("state", ""), "tab": name, "cwd": w.get("cwd", ""), "argv": argv,
                                    "session": str(w.get("session_name") or ""),
                                    "asks": str(v.get("reason") or "") if v.get("state") in ("waiting", "limited", "error") else "",
                                    "since": now - max(0.0, time.monotonic() - v["ts_state"]) if isinstance(v.get("ts_state"), (int, float)) else 0,
                                    "jkey": jkey, "pinned": bool(jkey and records[jkey].get("pinned")), "changes": delta})
    return events, windows, reopenable(records, now), installed_agents()


def rows(sdir, root, now, data, cwd, include_settled=False):
    events, windows, closed, installed = data
    rows = kittymux_launcher.build_rows(events, windows, closed, installed, now, home=os.path.expanduser("~"), cwd=cwd, risk=_risk_table(root),
                                        include_settled=include_settled, headroom=_headroom_hints(sdir, installed))
    rows.append({"kind": "utility", "agent": "", "tone": "", "action": {"op": "usage"},
                 "text": "≋  Usage   provider quotas · resets · local activity"})
    return rows
