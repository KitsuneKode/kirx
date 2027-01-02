"""Data for the Projects pages. All filesystem and server reads run on a worker."""
from __future__ import annotations

from dataclasses import dataclass, field
import hashlib
import json
import os
from pathlib import Path
import time

import kittymux_agents as agents
import kittymux_logos as logos
import kittymux_modal as modal
import kittymux_palette as P
import kittymux_place as place
import kittymux_projects as plans
import kittymux_quiet as quiet
import kittymux_state as state
import kittymux_workflows as workflows

_VAR_BLOCK = "kittymux_rex_block"


def _rc():
    mod = globals().get("RC")
    if mod is None:
        import kittymux_rexclient as mod
        globals().setdefault("RC", mod)
    return mod


def __getattr__(name: str):
    if name == "RC":
        return _rc()
    raise AttributeError(name)


@dataclass
class Project:
    path: str
    facts: place.Facts
    missing: bool
    saved: dict = field(default_factory=dict)
    tabs: list = field(default_factory=list)
    current: dict | None = None
    detach: list = field(default_factory=list)
    available: bool = True
    away_marks: list = field(default_factory=list)
    dead: list = field(default_factory=list)          # tabs put away whose terminals have since ended

    @property
    def subtitle(self):
        return short(self.path) + (f", on {self.facts.branch}" if self.facts.branch else "")

    def action(self, do, plan):
        # Never accept programs from the card. Refuse if the tab or plan changed since the user saw it.
        stamp = hashlib.sha256(json.dumps(plan, sort_keys=True).encode()).hexdigest()[:16]
        return dict(op="project", do=do, path=self.path, stamp=stamp)


def local_server():
    return os.environ.get("KITTYMUX_REX_ENDPOINT") or _rc().RA.default_socket()


def terminals(server):
    RC = _rc()
    if not RC.is_local_rex_ready(server):
        return {}
    try:
        return {(r["session_id"], r["window_id"], r["block_id"]): r for r in RC.running(server, [], for_projects=True)}
    except (OSError, ValueError, KeyError, RC.RA.ProtocolError):
        return {}


def attachment(w, server, live):
    """User vars alone are untrusted. Only an actual kirX attach child can be detached."""
    RC = _rc()
    uv = w.get("user_vars") or {}
    target = tuple(uv.get(k, "") for k in (RC.VAR_SESSION, RC.VAR_WINDOW, RC.VAR_BLOCK))
    srv = uv.get(RC.VAR_SERVER, "")
    if target not in live or RC._norm_socket(srv) != RC._norm_socket(server):
        return None
    if not RC.attach_child(w):
        return None
    return target


def targets(tab):
    return {tuple(p["target"]) for p in tab["panes"]}


def strongest(values):
    return max(values, key=lambda s: state.PRIORITY.get(s, 0), default="")


def index(data, directory, origin, pid, *, overlay=None):
    saved = plans.load(directory)
    panes = agents.load_panes(os.path.join(directory, f"panes-{pid}.json"))
    muted = quiet.load_mutes(directory, pid)
    server = local_server()
    contexts = workflows.contexts(data)
    has_rex = any(_VAR_BLOCK in (c.window.get("user_vars") or {}) for c in contexts)
    live = terminals(server) if has_rex or any("away" in s for s in saved.values()) else {}
    book, tabs = {}, {}
    for c in contexts:
        # The card's first ls can beat its OSC marker. Its own kitty id is already known.
        if c.window_id != overlay and not modal.is_overlay(c.window) and not modal.is_dock(c.window):
            tabs.setdefault(c.tab_id, dict(c.tab, windows=[]))["windows"].append(dict(c.window))
    summaries = {t["id"]: t for t in P.tabs_from_ls(data, panes, origin, time.monotonic())}
    for tab in tabs.values():
        members = {}
        for w in tab["windows"]:
            target = attachment(w, server, live)
            row = live.get(target, {})
            if target:
                w.update(target=target, cwd=row["folder"], program=[row["program"]])
            cwd = w.get("cwd")
            if not cwd or not cwd.startswith("/"):
                continue
            path, facts = place.project(cwd)
            members.setdefault(path, []).append(w)
            w["place"] = facts
            w["status"] = "" if str(w["id"]) in muted else strongest((
                agents.fresh_verdict(panes.get(str(w["id"])), time.monotonic()), row.get("state", "")))
        windows = tab["windows"]
        info = summaries.get(tab["id"], {})
        if len(info.get("marks", ())) == len(windows) and not any(w.get("target") for w in windows):
            tab["marks"] = tuple(info["marks"])
        else:
            tab["marks"] = P.tab_logos(windows, P.active_pane(tab, windows))
        for path, wins in members.items():
            lead = max(wins, key=lambda w: state.PRIORITY.get(w["status"], 0))
            facts = lead["place"]
            proj = book.setdefault(path, Project(path, facts, False))
            status = lead["status"]
            agent, tool = agents.identify(lead)
            cmd = lead.get("program") or (lead.get("foreground_processes") or [lead])[0].get("cmdline") or [""]
            activity = (panes.get(str(lead["id"])) or {}).get("activity") or agent or tool or os.path.basename(cmd[0])
            summary = " · ".join(filter(None, (facts.worktree, activity)))
            proj.tabs.append((tab, info.get("title", "Tab"), summary, agent, status))
            if any(w["id"] == origin for w in wins):
                proj.facts = next(w["place"] for w in wins if w["id"] == origin)
                try:
                    proj.current = plans.capture(tab)
                except (ValueError, KeyError, TypeError):
                    pass
            if len(wins) == len(tab["windows"]) and all(w.get("target") for w in wins):
                try:
                    proj.detach.append(plans.capture(tab, away=True))
                except (ValueError, KeyError, TypeError):
                    pass
    for path, entry in saved.items():
        if path not in book:
            book[path] = Project(path, place.project(path)[1], not os.path.isdir(path))
        book[path].saved = entry
        away = entry.get("away", [])
        book[path].dead = [tab for tab in away if not targets(tab) <= live.keys()]
        book[path].available = not book[path].dead
        if book[path].available:
            for tab in away:
                programs = [live[tuple(p["target"])]["program"] for p in tab["panes"]]
                book[path].away_marks.append(tuple(logos.logo_for_cmdlines([[name]]) for name in programs))
    for proj in book.values():
        if len(proj.detach) != len(proj.tabs):
            proj.detach.clear()
    return book


def mark(status):
    tone = {"waiting": "warm", "limited": "warm", "error": "hot", "working": "calm"}.get(status)
    return (agents.state_glyph(status), tone) if tone else ("", "muted")


def short(path):
    import kittymux_goto as folders
    return folders.display_path(path, os.path.expanduser("~"))


def listing(book, hosts=()):
    states = {(s.id, bid): v for h in hosts if h.id == "local" for s in h.sessions for bid, v in s.block_states}
    out = []
    for proj in book.values():
        away = proj.saved.get("away", [])
        status = strongest([t[-1] for t in proj.tabs] + [states.get((p["target"][0], p["target"][2]), "")
                            for t in away for p in t["panes"]])
        group = "Open" if proj.tabs else "Saved"
        if away and proj.available and not proj.tabs:
            group = "Needs you" if status in agents.NEEDS_YOU else "Put away, still running"
        name = proj.facts.project
        item = P._item(group, name, short(proj.path), mark(status),
                       right="Missing" if proj.missing else "Rex unavailable" if not proj.available else "", action=dict(op="show-project", path=proj.path))
        if proj.tabs:
            marks = proj.tabs[0][0]["marks"]
        elif proj.away_marks:
            marks = proj.away_marks[0]
        else:
            marks = tuple(logos.logo_for_cmdlines([p["argv"]]) for p in proj.saved.get("start", {}).get("panes", []))
        out.append(dict(item, sub=True, words=proj.path, marks=marks, shell=True, project_state=status))
    out.sort(key=lambda it: ("Open", "Needs you", "Put away, still running", "Saved").index(it["group"]))
    out.append(dict(P._item("", "Open a folder", action={"op": "browse-project"}), icon="plus", sub=True))
    return out


def positions(plan):
    """Replay the recorded splits on a unit square. Name the edges each pane touches."""
    panes = plan["panes"]
    if len(panes) == 1:
        return [""]
    if plan["layout"] != "splits":
        return [f'{plan["layout"]} {i + 1}' for i in range(len(panes))]
    boxes = [[0., 0., 1., 1.]]
    for pane in panes[1:]:
        source = boxes[pane["anchor"]]
        new = source.copy()
        axis = 0 if pane["where"] == "vsplit" else 1
        extent = source[axis + 2] - source[axis]
        source[axis + 2] -= extent * pane["bias"] / 100
        new[axis] = source[axis + 2]
        boxes.append(new)

    def name(lo, hi, first, last):
        if lo == 0:
            return "" if hi == 1 else first
        return last if hi == 1 else "middle"

    return [(name(y, b, "top", "bottom") + " " + name(x, r, "left", "right")).strip()
            for x, y, r, b in boxes]


def detail(proj, earlier, *, has_rex=False):
    path = proj.path
    away = proj.saved.get("away")
    if not proj.tabs and (proj.missing and not away or not proj.available):
        reason = "Missing" if proj.missing else "Rex unavailable"
        return [dict(P._item("", "Remove from Projects", right=reason, action=proj.action("remove", proj.saved)), icon="remove")]
    plan = proj.saved.get("start") or plans.shell(path)
    start = proj.action("start", proj.saved)
    out = [dict(P._item("", "Start", action=start), icon="start")]
    if proj.detach:
        out.append(dict(P._item("", "Put away", action=proj.action("away", proj.detach)), icon="away"))
    elif proj.tabs and has_rex:
        out[0]["aside"] = "Run every pane in Rex to put this away."
    for tab, title, activity, agent, status in proj.tabs:
        out.append(dict(P._item("Running", title, activity, mark(status), agent, action={"op": "focus-tab", "tab": tab["id"]}),
                        marks=tab["marks"], project_state=status))
    out.extend(earlier)
    for n, tab in enumerate(away or [], 1):
        count = len(tab["panes"])
        item = P._item("Start opens", f"Rex tab {n}", f"{count} pane" + ("s" if count != 1 else ""), action=start)
        out.append(dict(item, marks=proj.away_marks[n - 1] if proj.away_marks else (), shell=True))
    for pane, pos in zip(plan["panes"], positions(plan) if not away else ()):
        name = " ".join(map(os.path.basename, pane["argv"])) or "Shell"
        out.append(dict(P._item("Start opens", name, short(pane["cwd"]), agent=agents.agent_in(pane["argv"]),
                                right=pos, action=start), marks=(logos.logo_for_cmdlines([pane["argv"]]),)))
    if proj.current and proj.current != proj.saved.get("start") and not away:
        out.append(dict(P._item("", "Save this as what Start opens", action=proj.action("save", proj.current)), icon="save"))
    if proj.current:
        out.append(dict(P._item("", "Save as named setup…", action={"op": "save-setup"}), icon="save"))
    return out


def context_rows(data, pane, directory):
    """Search-only choices for the origin, computed on the palette worker."""
    import kittymux_ports
    import kittymux_setups as setups
    rows = list(kittymux_ports.detected(data))
    if not pane or (pane.get("user_vars") or {}).get(_VAR_BLOCK):
        return rows

    def add(title, icon, action, right=""):
        rows.append(dict(P._item("Actions", title, action=action, right=right), icon=icon, extra=True))

    add("Save tab as setup…", "save", {"op": "save-setup"})
    for name in setups.names(directory):
        add(name, "start", dict(op="setup", name=name), "Setup")
    if any(agents.agent_in(p.get("cmdline") or ()) for p in (pane.get("foreground_processes") or ())):
        import kittymux_forks as forks
        fork = forks.resolve(pane, directory, inspect_only=True)
        if fork:
            warning = "Claude busy" if fork.busy else ""
            add("Fork conversation", "split", dict(op="fork", tree=False, stamp=fork.stamp), warning or "Shared files")
            if place.project(pane["cwd"])[1].branch:
                add("Fork in new worktree…", "plus", dict(op="fork", tree=True, stamp=fork.stamp), "Busy" if fork.busy else "")
    return rows


def browse(path):
    import kittymux_goto as folders
    rows = folders.items(folders.list_local(path))
    for row in rows:
        row["icon"] = "folder"
        target = row["action"]["path"]
        row["action"] = dict(op="project", do="open", path=target)
    rows[0].update(title="Open here", detail="", right=short(path))
    return rows


def items(ui):
    book = ui.data.get("projects")
    if ui.page == "folders":
        return ui.data.get("folders", [])
    if ui.page == "project":
        return detail(book[ui.arg], ui.data.get("project", []), has_rex=ui.data.get("has_rex", False))
    return listing(book, ui.rex_feed.hosts() if ui.rex_feed else ()) if book is not None else []


def read(ui, rc, origin, directory):
    page, path = ui.page, ui.arg
    if page != "projects":          # the last list stays up while it is read again, so going back keeps the pick
        ui.data.pop(page, None)

    def load():
        if page == "project":
            return plans.history(directory, path)
        if page == "folders":
            return browse(path)
        try:
            import kittymux_rex as rex
            overlay = int(os.environ.get("KITTY_WINDOW_ID") or 0)
            book = index(json.loads(rc("ls")), directory, origin, os.getppid(), overlay=overlay)
            return book, rex.Client.discover() is not None
        except (OSError, TypeError, ValueError, KeyError):
            return None

    def ready(result):
        if (ui.page, ui.arg) != (page, path):
            return
        if result is None:
            ui._say("Could not read projects")
            return
        if page == "projects":
            result, ui.data["has_rex"] = result
        ui.data[page] = result
        if page == "projects" and not ui.rex_feed and any(p.saved.get("away") for p in result.values()):
            import kittymux_rex as rex
            ui.rex_feed = rex.Feed(ui._rex_moved)
        ui._rebuild()
    ui._bg(load, ready)


def validate(obj):
    path, do = obj.get("path"), obj.get("do")
    if not plans.valid_path(path):
        return None
    if do == "open" and set(obj) == {"op", "path", "do"}:
        return dict(obj)
    stamp = obj.get("stamp")
    if (do in ("save", "away", "start", "remove") and set(obj) == {"op", "path", "do", "stamp"}
            and isinstance(stamp, str) and len(stamp) == 16 and all(c in "0123456789abcdef" for c in stamp)):
        return dict(obj)
    return None


def launch(sock, origin, plan, binary, server):
    """Open one tab. A Rex tab that cannot open whole is closed again: its terminals keep running and its plan stays saved."""
    RC = _rc()
    ids = []
    for p in plan["panes"]:
        where = p["where"]
        anchor = ids[p["anchor"]] if ids else origin
        if "target" in p:
            kid = RC.launch_attached_pane(sock, binary, server, *p["target"], location=where,
                                          anchor_kitty_id=anchor, bias=p["bias"])
            if not kid:
                for wid in ids:
                    RC._kitty_rc(sock, "close-window", "--match", f"id:{wid}")
                return False
        else:
            args = ["launch", "--match", f"window_id:{anchor}", "--cwd=" + p["cwd"]]
            if ids:
                args += ["--next-to", f"id:{anchor}", "--location=" + where, "--bias=" + str(p["bias"])]
            else:
                args += ["--type=tab"]
            rc, out = RC._kitty_rc(sock, *args, "--", *p["argv"])
            if rc or not out.isdecimal():
                return False
            kid = int(out)
        ids.append(kid)
        # A folder with no saved plan has an empty command and opens in the user's own first layout.
        if len(ids) == 1 and p.get("argv") != []:
            failed = RC._kitty_rc(sock, "goto-layout", "--match", f"window_id:{kid}", plan["layout"])[0]
            if failed and len(plan["panes"]) > 1:
                if "target" in p:
                    RC._kitty_rc(sock, "close-window", "--match", f"id:{kid}")
                return False
    return True


def act(action, sock, data, origin, directory, pid, binary):
    """Run after the overlay exits. Rebuild everything from the origin kitty and private state."""
    RC = _rc()
    workflows.context(data, origin)
    path, do = action["path"], action["do"]
    server = local_server()
    if do == "open":
        return os.path.isdir(path) and launch(sock, origin, plans.shell(path), binary, server)
    proj = index(data, directory, origin, pid).get(path)
    if not proj:
        return False
    plan = {"save": proj.current, "away": proj.detach}.get(do, proj.saved)
    if action != proj.action(do, plan):
        return False
    if do == "remove" and not proj.tabs and (proj.missing and not proj.saved.get("away") or not proj.available):
        plans.update(directory, path, remove=True)
        return True
    if do == "save" and plan:
        plans.update(directory, path, start=plan)
        return True
    if do == "away" and plan:
        # A tab that is still away stays saved, unless this one shows all of it or its terminals have ended.
        seen = set().union(*map(targets, plan))
        plans.update(directory, path, away=lambda now: [t for t in now if t not in proj.dead and not targets(t) <= seen] + plan)
        # Never close-tab. Even a new local pane appearing after validation must survive.
        for tab, *_ in proj.tabs:
            for w in tab["windows"]:
                if RC._kitty_rc(sock, "close-window", "--match", f'id:{w["id"]} and pid:{w["pid"]}')[0]:
                    return False
        return True
    if do != "start":
        return False
    away = proj.saved.get("away", [])
    shown = {w["target"] for tab, *_ in proj.tabs for w in tab["windows"] if w.get("target")}
    waiting = [tab for tab in away if not targets(tab) <= shown]
    if waiting and proj.available:
        for tab in waiting:
            if not launch(sock, origin, tab, binary, server):
                return False
            # Forget each tab once it is open, and only that one: a later tab can fail, and another kitty can put more away.
            plans.update(directory, path, away=lambda now, tab=tab: [t for t in now if t != tab])
        return True
    if proj.tabs:
        return not RC._kitty_rc(sock, "focus-tab", "--match", f'id:{proj.tabs[0][0]["id"]}')[0]
    if away:
        return False
    start = proj.saved.get("start") or plans.shell(path)
    return all(os.path.isdir(p["cwd"]) for p in start["panes"]) and launch(sock, origin, start, binary, server)
