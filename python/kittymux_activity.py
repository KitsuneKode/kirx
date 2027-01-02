"""The Activity page: every agent in every kitty as palette items (`items` is pure): what needs you, what is working, what finished, the rest.

Input is what `kirx activity --json` prints: the live agent windows across every kitty ({pid, w, agent, state, tab, cwd, session, asks, since, resources}), and the
inbox's unread events ({id, pid, w, severity, t, tab, agent, body}). An event binds an answer to what an agent asks and says that a
finished run is still unseen; one whose pane is gone still has its row. Every item jumps to its agent (`{"op": "jump", pid, w}`, which
`kirx act` validates again) and marks its event read. Text from tabs is untrusted: kittymux_palette._item cleans it."""
from __future__ import annotations

import kittymux_agents
import kittymux_inbox
import kittymux_palette as P

GROUPS = (("Needs you", ("waiting", "limited", "error")), ("Working", ("working",)), ("Finished", ("done",)), ("Idle", ("idle", "")))
STATES = {s for _g, states in GROUPS for s in states}
TONE = {"waiting": "warm", "limited": "warm", "error": "hot", "working": "work", "done": "ok"}


def read(ask, state_dir: str, kitty_pid: int, window: int, last=None) -> tuple:
    """(windows, events) for the card in `window`. `ask` runs `kirx activity --json`. While the card's tab is not in front the page keeps what it
    had, and nothing is listed or sampled."""
    import kittymux_inbox
    import kittymux_tabsnap
    if last is not None and not kittymux_tabsnap.in_front(state_dir, kitty_pid, window):
        return last
    data = ask()
    alive = {e.get("id") for e in data.get("events") or [] if isinstance(e, dict)}
    try:                                     # the inbox's own records: the CLI's line leaves out what an answer is bound to
        events = [e for e in kittymux_inbox.load(state_dir) if e.get("id") in alive]
    except Exception:
        events = []
    return data.get("windows") or [], events


class Follower:
    """At most one periodic Activity refresh timer; leaving Activity cancels it immediately."""
    def __init__(self):
        self.timer = None
        self.gen = 0

    def cancel(self) -> None:
        self.gen += 1
        if self.timer is not None:
            self.timer.cancel()
            self.timer = None

    def start(self, run, schedule, active) -> None:
        self.cancel()
        gen = self.gen

        def again():
            if active() and self.gen == gen:
                self.timer = schedule(lambda: active() and self.gen == gen and self.start(run, schedule, active))
        run(again)


def _age(seconds: float) -> str:
    s = max(0, int(seconds))
    return "" if s < 60 else f"{s // 60}m" if s < 3600 else f"{s // 3600}h" if s < 86400 else f"{s // 86400}d"


def _num(v) -> bool:
    return isinstance(v, int) and not isinstance(v, bool) and 0 <= v < 2 ** 40


def _item(rank: int, state: str, title: str, detail: str, agent: str, since, now: float, action: dict, ev, load: str = "") -> tuple:
    it = P._item(GROUPS[rank][0], title, detail, (kittymux_agents.state_glyph(state) or "·", TONE.get(state, "muted")), agent, _age(now - since) if since else "", action)
    if load:
        it["load"] = load                                     # drawn only where it takes nothing from what the row says
    if ev is not None:
        it["event"] = ev
        if rank == 0:
            it["help"] = "Tab reads it"
        it["help"] = it.get("help") or "Tab opens it. Delete marks it as seen"
    return rank, -(now - since) if since else 0.0, it["title"].lower(), it


def items(windows, events, now: float) -> list:
    """Palette items in the order the page lists them: by group, the longest wait first."""
    from kittymux_resources import label
    unread: dict = {}
    for e in events if isinstance(events, list) else []:
        if not isinstance(e, dict) or not str(e.get("pid", "")).isdigit() or not (str(e.get("w", "")).isdigit() or e.get("rex")) or e.get("status", "unread") != "unread":
            continue
        key = (str(e["pid"]), str(e["w"]))                    # the inbox keeps the window number as text
        if key not in unread or float(e.get("t", 0) or 0) < float(unread[key].get("t", 0) or 0):
            unread[key] = e                                   # the oldest unread event: how long it has waited
    rows = []
    for w in windows if isinstance(windows, list) else []:
        if not isinstance(w, dict) or not _num(w.get("pid")) or not _num(w.get("w")):
            continue
        state = w.get("state") if w.get("state") in STATES else ""
        ev = unread.pop((str(w["pid"]), str(w["w"])), None)
        if ev is not None and state in ("idle", "") and ev.get("severity") != "needs-you":
            state = "done"                                    # finished while you were away, and not looked at yet
        rank = next(i for i, (_g, states) in enumerate(GROUPS) if state in states)
        action = {"op": "jump", "pid": w["pid"], "w": w["w"]}
        if ev is not None and isinstance(ev.get("id"), str):
            action["ack"] = ev["id"]
        folder = P._text(w.get("cwd"), 200).rstrip("/").rsplit("/", 1)[-1]
        said = ev.get("body") or "" if ev is not None and rank in (0, 2) else ""
        said = said or (w.get("asks") if rank == 0 else "") or ""        # after a restart an agent still waits, without an event of its own
        since = ev.get("t") if ev is not None and rank in (0, 2) else w.get("since") if rank == 0 else 0
        rows.append(_item(rank, state, w.get("tab") or w.get("agent") or "agent", str(said).split("\n", 1)[0] or folder, w.get("agent") or "",
                          float(since) if isinstance(since, (int, float)) and not isinstance(since, bool) else 0, now, action, ev, label(w.get("resources"))))
    for (pid, win), ev in unread.items():                     # its pane is gone, or its agent left: still something you have not seen
        need = ev.get("severity") == "needs-you"
        rows.append(_item(0 if need else 2, "waiting" if need else "done", ev.get("tab") or ev.get("title") or ev.get("agent") or "agent",
                          str(ev.get("body") or "").split("\n", 1)[0], str(ev.get("agent") or ""), float(ev.get("t") or 0), now,
                          kittymux_inbox.action(ev), ev))
    return [row[3] for row in sorted(rows, key=lambda r: r[:3])]


def read_request(state_dir, wid):
    import os
    import kittymux_inbox
    import kittymux_switches
    if wid.isdigit():
        pid = os.getppid()
        entry = kittymux_agents.load_panes(os.path.join(state_dir, f"panes-{pid}.json")).get(wid, {})
        return pane_request(pid, wid, entry, kittymux_inbox.load(state_dir), kittymux_switches.enabled("notify-private", state_dir))


def pane_request(pid, wid, entry, events, private):
    """Only a current, matching inbox record can carry answer controls. Otherwise offer just the pane."""
    state = entry.get("state")
    kinds = {"waiting": ("permission", "question"), "error": ("error",), "limited": ("limit",)}.get(state, ())
    if not private:
        for ev in reversed(events):
            if (ev.get("pid") == pid and ev.get("w") == wid and ev.get("kind") in kinds
                    and ev.get("agent") == entry.get("agent") and ev.get("status") == "unread"):
                return ev
    return {"pid": pid, "w": wid, "agent": entry.get("agent", ""), "title": "Open the pane to see the latest message.",
            "body": "" if private else kittymux_agents.resolve_msg(entry, state)}
