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
SPOKEN = ("waiting", "limited", "error")      # states whose words show in the project order too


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
    speaker: str = ""
    message: str = ""
    since: float = 0
    wait_kind: str = ""            # permission or question, only with evidence
    pane: int = 0                  # the individual agent in activity order, else the whole tab
    unnamed: bool = False          # a Rex viewer whose title is only a placeholder: the Rex window's own name is better
    attached_session: tuple[str, str] | None = None  # retains its local tab hit target

    @property
    def scope(self):
        """A Rex viewer shares ink with its session, even in activity order."""
        return self.attached_session or self.rex_session or self.project


@dataclass(frozen=True)
class Group:
    project: str
    branch: str
    rows: tuple = field(default_factory=tuple)
    hidden: int = 0                # rows folded away (the header says how many)
    heading: str = ""             # Rex session name, separate from its stable fold key
    offline: bool = False
    heading_detail: str = ""       # exact suffix, since names can contain the separator
    members: tuple = ()            # stable tab IDs for a folded project
    needs: int = 0
    failed: int = 0

    def fold(self):
        """Retain only identity and counts. Folded rows cannot receive clicks or keyboard focus."""
        needs, failed = attention((self,))
        return replace(self, rows=(), hidden=len(self.rows), members=tuple(r.tab_id for r in self.rows),
                       needs=needs, failed=failed)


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
    group = Group(key, branch, tuple(rows), **labels)
    return group.fold() if fold else group


ACTIVITY = (("Needs you", ("waiting", "limited")), ("Failed", ("error",)), ("Working", ("working",)), ("Done", ("done",)))
REST = "Other tabs"


def by_activity(rows, folded=frozenset()) -> list[Group]:
    """Each pane belongs to one section. A quiet sibling must survive its tab's other agents reporting."""
    sections = {name: [] for name, _ in ACTIVITY}
    sections[REST] = []
    for row in rows:
        name = next((name for name, states in ACTIVITY if row.state in states and not row.muted), REST)
        sections[name].append(row)
    return [Group(name, "", tuple(rs)).fold() if name in folded else Group(name, "", tuple(rs))
            for name, rs in sections.items() if rs]


def rex_groups(hosts, *, attached=None, expanded=frozenset(), moved=None, live_rows=True) -> list[Group]:
    """Group by immutable server/session identity, even when names collide or change. `moved` collects {tab id: its row, with what Rex knows};
    with `live_rows` off those rows are only collected, not listed."""
    out = []
    attached = attached or {}
    if moved is None:
        moved = {}
    for host in hosts:
        note = " · Offline" if host.offline else f" · far away, {host.lag:.1f} s" if host.lag else ""
        for session in host.sessions:
            if not session.rows:
                continue
            heading = session.label
            if host.id != "local":
                heading += " · " + rex.machine(host.id, host.label)
            heading += note
            rows = []
            for w in session.rows:
                live = attached.get((host.id, session.id, w.id))
                mark = w.marks[0] if w.marks else ""
                state = "" if host.offline else w.state
                # One tab can hold the viewers of several windows. The first takes the tab; the others stay as Rex rows.
                if live and live.tab_id not in moved:
                    # The viewer can be tagged before its foreground process is ready.
                    title = w.title if live.unnamed or rex.generated_window(live.title) else live.title
                    # Fresh output says less than what Rex reports, such as a question waiting for you.
                    reported = settled(live) or (live.state == "unread" and state not in SETTLED)
                    row = moved[live.tab_id] = replace(live, title=title, path=w.folder or live.path, mark=live.mark or mark,
                                                       state=state if reported else live.state, attached_session=(host.id, session.id))
                    if live_rows:
                        rows.append(row)
                else:
                    rows.append(Row(0, w.title, session.label, path=w.folder, mark=mark, stack=w.marks[1:],
                                    state=state, rex_session=(host.id, session.id)))
            if not rows:
                continue
            note = ""                          # one heading per computer says it
            key = f"rex:{host.id}:{session.id}"
            out.append(_fold(key, "", rows, expanded, heading=heading, offline=host.offline,
                             heading_detail=heading[len(session.label):]))
    return out


def sidebar(rows, hosts, attached, *, expanded=frozenset(), activity=False, folded=frozenset()):
    """Only move a local tab once its window is present in the current Rex view."""
    moved = {}
    sessions = rex_groups(hosts, attached=attached, expanded=expanded, moved=moved, live_rows=not activity)
    if activity:                               # every tab is ordered by what it is doing, attached or not
        return by_activity([r if r.pane else moved.get(r.tab_id, r) for r in rows], folded) + sessions
    return group([r for r in rows if r.tab_id not in moved], expanded=expanded) + sessions


def drawn(groups, *, activity=False, rail=False) -> tuple:
    """The groups with only what triggers a sidebar redraw. In project order, an age tick never wakes a redraw on its own
    (when the bar draws anyway, a finished row with no last message may still read its age). The compact bar (`rail`) has no text:
    a title or step that counts would draw it again, and put away the card under the pointer, every time."""
    shown = (*SPOKEN, "working", "done")

    def row(r, *, heading=False):
        if activity and not rail and not heading:
            keep = r.state in shown and not r.muted
            return replace(r, meta=r.meta if keep else "", meta_tone=r.meta_tone if keep else "",
                           age=r.age if keep else "", speaker="", message="", since=0)
        said = r.meta if r.state in shown and not r.muted and not rail else ""
        r = replace(r, meta=said, meta_tone=r.meta_tone if said else "", age="", speaker="", message="", since=0)
        return replace(r, title="", path="", progress=None) if rail else r
    return tuple(replace(g, rows=tuple(row(r, heading=bool(g.heading)) for r in g.rows)) for g in groups)


def step(groups, active_tab_id: int, direction: int):
    """The tab ctrl+tab (direction 1) or ctrl+shift+tab (-1) goes to: the next row the bar DRAWS, wrapping, never one folded
    away (a folded group has no rows). An active tab that is not drawn steps to the first or the last row. None when there is
    nowhere else to go."""
    ids = list(dict.fromkeys(r.tab_id for g in groups for r in g.rows if not r.rex_session))
    if not ids or ids == [active_tab_id]:
        return None
    if active_tab_id not in ids:
        return ids[0] if direction > 0 else ids[-1]
    return ids[(ids.index(active_tab_id) + (1 if direction > 0 else -1)) % len(ids)]


def attention(groups) -> tuple[int, int]:
    """Local requests and failures, whether or not their rows are currently visible."""
    needs = failed = 0
    for group in groups:
        needs += group.needs
        failed += group.failed
        for row in group.rows:
            if not row.muted and not row.rex_session:
                needs += row.state in ("waiting", "limited")
                failed += row.state == "error"
    return needs, failed


def needs_you(groups) -> int:
    return attention(groups)[0]
