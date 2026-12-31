"""The pixel tab bar's grouping (plan 015, direction A). Pure: no kitty imports.

Tabs are grouped by project. Groups come in the order their first tab appears and rows keep kitty's order, so nothing
moves under the pointer when a state changes; what needs you shows through the row itself and the header count.
"""
from __future__ import annotations

from dataclasses import dataclass, field, replace

import kittymux_rex as rex

DEFAULT_BRANCHES = frozenset({"main", "master"})
COLLAPSE_AFTER = 6                 # a group of only settled tabs larger than this shows just its header and a count
SETTLED = frozenset({"", "idle"})


@dataclass(frozen=True)
class Row:
    """One tab as the bar shows it. `mark` is an assets/icons basename ("" draws the shell prompt); `tint` the brand
    colour for an agent's tile (None: a neutral tile)."""
    tab_id: int
    title: str
    project: str
    branch: str = ""
    state: str = ""                # working | waiting | done | limited | error | idle | ""
    active: bool = False
    mark: str = ""
    tint: int | None = None
    meta: str = ""                 # the second line: the question, what failed, the branch and diff; "" for none
    meta_tone: str = ""            # "" | "waiting" | "alert" | "working"
    age: str = ""
    path: str = ""                 # a plain shell's folder, shown faint after its name
    progress: tuple | None = None  # (state, percent) from OSC 9;4
    muted: bool = False
    stack: tuple = ()              # the marks of the other agents in this tab's splits, most important first
    rex_session: tuple[str, str] | None = None


@dataclass(frozen=True)
class Group:
    project: str
    branch: str
    rows: tuple = field(default_factory=tuple)
    hidden: int = 0                # rows folded away (the header says how many)
    heading: str = ""             # Rex session name, separate from its stable fold key
    offline: bool = False


def settled(r: Row) -> bool:
    return r.state in SETTLED


def reporting(r: Row) -> bool:
    """The tab shows OSC 9;4 progress: something is running there even with no agent, so its group stays open."""
    return r.progress is not None


def group(rows, *, collapse_after: int = COLLAPSE_AFTER, expanded: frozenset = frozenset()) -> list[Group]:
    order: list[str] = []
    members: dict[str, list[Row]] = {}
    for r in rows:
        if r.project not in members:
            order.append(r.project)
            members[r.project] = []
        members[r.project].append(r)
    out = []
    for project in order:
        rs = members[project]
        branches = {r.branch for r in rs}
        branch = next(iter(branches)) if len(branches) == 1 else ""
        if branch in DEFAULT_BRANCHES:
            branch = ""
        out.append(_fold(project, branch, rs, expanded, collapse_after))
    return out


def _fold(key, branch, rows, expanded, limit=COLLAPSE_AFTER, **labels):
    fold = (len(rows) > limit and key not in expanded
            and all(settled(r) and not r.active and not reporting(r) for r in rows))
    return Group(key, branch, () if fold else tuple(rows), len(rows) if fold else 0, **labels)


ACTIVITY = (("Needs you", ("waiting", "limited", "error")), ("Working", ("working",)), ("Finished", ("done", "unread")))
REST = "Other tabs"


def by_activity(rows) -> list[Group]:
    """The same rows ordered by what they are doing, what needs you first; a muted agent never needs you, so it is with the
    rest. Within a section kitty's order stays, so a row moves only when its state does."""
    out = []
    taken = set()
    for name, states in ACTIVITY:
        rs = tuple(r for r in rows if r.state in states and not r.muted)
        taken.update(r.tab_id for r in rs)
        if rs:
            out.append(Group(name, "", rs))
    rest = tuple(r for r in rows if r.tab_id not in taken)
    if rest:
        out.append(Group(REST, "", rest))
    return out


def rex_groups(hosts, *, attached=None, expanded=frozenset(), moved=None) -> list[Group]:
    """Group by immutable server/session identity, even when names collide or change."""
    out = []
    attached = attached or {}
    if moved is None:
        moved = set()
    for host in hosts:
        offline = host.offline
        for session in host.sessions:
            if not session.rows:
                continue
            heading = session.label
            if host.id != "local":
                heading += " · " + rex.machine(host.id, host.label)
            if offline:
                heading += " · Offline"
                offline = False
            rows = []
            for w in session.rows:
                live = attached.get((host.id, session.id, w.id))
                mark = w.marks[0] if w.marks else ""
                state = "" if host.offline else w.state
                if live:
                    # Multiple viewer panes can belong to the same kitty tab.
                    if live.tab_id in moved:
                        continue
                    moved.add(live.tab_id)
                    # The viewer can be tagged before its foreground process is ready.
                    title = w.title if rex.generated_window(live.title) else live.title
                    rows.append(replace(live, title=title, path=w.folder or live.path, mark=live.mark or mark,
                                        state=state if settled(live) else live.state))
                else:
                    rows.append(Row(0, w.title, session.label, path=w.folder, mark=mark, stack=w.marks[1:],
                                    state=state, rex_session=(host.id, session.id)))
            if not rows:
                continue
            key = f"rex:{host.id}:{session.id}"
            out.append(_fold(key, "", rows, expanded, heading=heading, offline=host.offline))
    return out


def sidebar(rows, hosts, attached, *, expanded=frozenset(), activity=False):
    """Only move a local tab once its window is present in the current Rex view."""
    moved = set()
    sessions = rex_groups(hosts, attached=attached, expanded=expanded, moved=moved)
    local = [r for r in rows if r.tab_id not in moved]
    return (by_activity(local) if activity else group(local, expanded=expanded)) + sessions


def step(groups, active_tab_id: int, direction: int):
    """The tab ctrl+tab (direction 1) or ctrl+shift+tab (-1) goes to: the next row the bar DRAWS, wrapping, never one folded
    away (a folded group has no rows). An active tab that is not drawn steps to the first or the last row. None when there is
    nowhere else to go."""
    ids = [r.tab_id for g in groups for r in g.rows if not r.rex_session]
    if not ids or ids == [active_tab_id]:
        return None
    if active_tab_id not in ids:
        return ids[0] if direction > 0 else ids[-1]
    return ids[(ids.index(active_tab_id) + (1 if direction > 0 else -1)) % len(ids)]


def needs_you(groups) -> int:
    return sum(1 for g in groups for r in g.rows if r.state == "waiting" and not r.muted and not r.rex_session)
