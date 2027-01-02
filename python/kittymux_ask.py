"""The close question: which words it uses, and the one place every one of them passes.

ask_close(boss, tab_ids, anchor_rect=None) is the entry point for anything that closes tabs (a menu, a cross, a middle click, a list):
- It closes them, or opens ONE small card first when a busy agent or kitty's own rule asks for it, and closes them on a yes. It returns
  nothing, never raises, and never blocks: do nothing after it.
- `anchor_rect` is (left, top, right, bottom) of the thing that was clicked, in window pixels from the top left, as kitty's mouse events
  are. It may be a function that gives it, and then the card follows a resize. The card opens right below it, or above when there is no
  room. None: the tab's own row in the sidebar, full or compact; without a row on screen, over the pane.
- `always` asks even when nothing is busy.
- `batch` counts agents that need you and those working when a batch needs confirmation.
- Call it from kitty's process, on the release of the button. Ids of tabs that are gone are ignored.

kitty asks all its close questions through `Boss.confirm`: a tab, a pane, an OS window, quitting, from a key, the pointer or its own
menu. `install` wraps that one public method. A question about closing, or one of ours (`Ask`), becomes the small card; anything else,
an older kitty, text mode or a failure gets kitty's own question, unchanged. kitty still decides whether to ask."""
from __future__ import annotations

from contextlib import contextmanager
import os
import re
import sys
import types

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "nu", "xonsh", "elvish", "tcsh", "csh", "pwsh"}
COMMAND = re.compile(r"-[a-z]*c[a-z]*|--commands?(=.*)?|-Command", re.S)       # a shell's option that gives it something to run
RUNNERS = {"python", "python3", "node", "bun", "deno", "ruby", "perl", "bash", "sh", "zsh"}      # the script says more than they do
NAMED = 2                        # programs named before "and 3 more"
WHOLE = ("handle_close_os_window_confirmation", "handle_quit_confirmation")        # about more than one tab: in the middle of the window
DOING = {"working": "is working", "waiting": "needs you", "limited": "hit a limit", "running": "is still running",
         "failed": "failed, and you have not looked", "finished": "finished, and you have not looked", "ended": "ended, and you have not looked"}
_RT = sys.modules.setdefault("_kittymux_ask_rt", types.SimpleNamespace(where=None))


@contextmanager
def near(kind: str, box):
    """A question asked inside belongs to what was clicked: `box()` is its rectangle in window pixels, `kind` as in kittymux_small.beside."""
    try:
        try:
            _RT.where = (kind, box) if box() else None
        except Exception:
            _RT.where = None                     # where it opens is a nicety: closing must go on
        yield
    finally:
        _RT.where = None


class Ask(str):
    """A question of ours for `boss.confirm`: the text is what kitty's own question would say, the rest is the card."""
    def __new__(cls, text: str, title: str, line: str, yes: str = "Close", tab: int = 0):
        self = super().__new__(cls, text)
        self.title, self.line, self.yes, self.tab = title, line, yes, tab           # tab: the id of the one it would close
        return self


def row_at(os_window_id: int, x: float, y: float):
    """The tab row under the pointer, as a box."""
    import kittymux_pxbar as px
    band = px.band_at(os_window_id, x, y)
    return px.row_box(os_window_id, band.tab_id) if band is not None and band.kind == "tab" else None


def _argv(cmd) -> list:
    import kittymux_agents as agents
    args, _shift = agents.command_argv(cmd)
    while len(args) > 1 and os.path.basename(args[0]).lower() in agents._WRAPPERS:
        args = args[1:]
    return args


def idle_shell(cmd, name: str) -> bool:
    """Is `cmd`, called `name`, a shell that only waits for you? `bash` and `-zsh` are, `bash -lc "make; make test"` is not."""
    return name == "shell" or name in SHELLS and not any(COMMAND.fullmatch(arg) for arg in _argv(cmd)[1:])


def program(cmd, user_vars=None) -> str:
    """What a command line is called: "Claude Code", "nvim", "vite". Never a path or its arguments."""
    import kittymux_agents as agents
    from kittymux_place import clean
    agent = agents.agent_in(cmd, user_vars)
    if agent:
        return agents.product_label(agent)
    args = _argv(cmd)
    if not args:
        return "a program"
    name = os.path.basename(args[0]).lstrip("-")
    rest = [a for a in args[1:] if not a.startswith("-") and not a.startswith("+runpy")]
    if name in ("kitty", "kitten") and len(args) > 1:
        sub = args[1].lstrip("+") or (args[2] if len(args) > 2 else "")
        if sub == "run-shell":
            return "shell"
        name = {"kitten": rest[1] if len(rest) > 1 else name}.get(sub, sub) if sub and "runpy" not in sub else name
        name = os.path.basename(name).removesuffix(".py")
    elif name.rstrip("0123456789.") in RUNNERS and args[1:2] and not args[1].startswith("-"):
        name = os.path.basename(args[1])
    return clean(name)[:40] or "a program"


def _names(names) -> str:
    """"nvim", "nvim and vite", "nvim, vite and 2 more"."""
    seen = list(dict.fromkeys(names))[:NAMED]
    more = len(names) - len(seen)
    return ", ".join(seen) + (f" and {more} more" if more else "") if len(seen) < 2 or more else " and ".join(seen)


def after(panes) -> list[str]:
    """What becomes of the panes, a line for each answer. `panes`: one (program, kind) per pane, as `words` takes them."""
    lost, resume = ([name for name, kind in panes if kind == k] for k in ("run", "resume"))
    keeps = sum(kind in ("rex", "kept") for _name, kind in panes)
    alone = len(lost) + len(resume) == 1
    out = []
    if lost:
        out.append("It will be lost." if alone else "They will be lost." if not resume else f"{_names(lost)} will be lost.")
    if resume:
        out.append("Its conversation can be resumed." if alone else "Their conversations can be resumed." if not lost else f"{_names(resume)} can be resumed.")
    if keeps:
        out.append("The rest keeps running." if out else "It keeps running." if len(panes) == 1 else "Everything keeps running.")
    return out


def words(panes, noun: str = "tab", tabs: int = 1) -> tuple[str, str]:
    """(title, lines). `panes`: one (program, kind) per pane, the active one first; kind is "run", "resume" (an agent whose conversation is
    saved), "prompt" (only its shell is open), "shell" (a shell that cannot say whether it is at its prompt), "rex" (a view: the program
    lives on a Rex server) or "kept" (it lives in Rex here, and this close leaves it running)."""
    panes = list(panes)
    stops = [name for name, kind in panes if kind in ("run", "resume")]
    title = f"Close {panes[0][0]}?" if len(panes) == 1 else f"Close this {noun}?"
    if noun == "kitty":
        title = "Quit kitty?"
    lines = after(panes)
    if stops:
        lines.insert(0, f"{_names(stops)} {'is' if len(stops) == 1 else 'are'} still running" + (f" in {tabs} tabs." if tabs > 1 and len(stops) > 1 else "."))
    return title, "\n".join(lines) or ("Nothing else is running." if len(panes) == 1 else f"{len(panes)} panes, nothing running.")


def resumable(window) -> bool:
    """Can the conversation of the agent in this pane be opened again? By its own session id, or as the agent's latest one. Claude Code
    registers each conversation: without that, there is none yet."""
    try:
        import kittymux_scan
        _journal, R = kittymux_scan._journal_mod()
        fg = [{"pid": p.get("pid"), "cmdline": p.get("cmdline") or []} for p in window.child.foreground_processes]
        home = os.environ.get("KITTYMUX_CLAUDE_HOME") or os.path.expanduser("~/.claude")
        known = kittymux_scan._journal_agents(R)
        agent = R.identify(known, fg, home)
        if agent is None or not (agent["sid"] or known[agent["agent"]].get("locator") != "claude-registry"):
            return False
        mode, (_name, at) = "exact" if agent["sid"] else "latest", R.agent_of(known, agent["argv"])
        return R.resume_argv(known[agent["agent"]], agent["argv"], agent["sid"], mode, at) is not None        # `devin -p`: one answer, no conversation
    except Exception:
        return False


def describe(windows, active=None, whole: bool = False) -> list:
    """`words`' input from kitty's windows. Overlays stand for the pane under them. `whole`: kitty or its window goes, not the panes
    themselves, so what is kept in Rex goes on."""
    import kittymux_agents
    import kittymux_kept
    import kittymux_undo
    from kittymux_cards import foreground
    from kittymux_closerule import ideas
    out = []
    for w in sorted((w for w in windows if getattr(w, "overlay_parent", None) is None), key=lambda w: w is not active):
        uv = getattr(w, "user_vars", None) or {}
        if kittymux_undo.rex(w):
            agent = str(uv.get("kittymux_rex_agent") or "")
            out.append((kittymux_agents.product_label(agent) if agent in kittymux_agents.AGENTS else "this pane", "rex"))
            continue
        if ideas(w):
            out.append(("Ideas", "prompt"))
            continue
        command = foreground(w.child)[0]
        name = program(command, uv)
        if whole and kittymux_kept.of(w) is not None:
            out.append((name, "kept"))
            continue
        kind = "prompt" if w.at_prompt else "shell" if idle_shell(command, name) else "run"
        if kind == "run" and kittymux_agents.agent_in(command, uv) and resumable(w):
            kind = "resume"
        out.append((name, kind))
    return out


def about(boss, callback, args):
    """(title, line) for one of kitty's own close questions, or None when it is about something else."""
    if getattr(callback, "__self__", None) is not boss:
        return None
    what = getattr(callback, "__name__", "")
    if what == "handle_close_window_confirmation":
        w = boss.window_id_map.get(args[0])
        return words(describe([_pane(w)], _pane(w)), "pane") if w is not None else None
    if what == "handle_close_tab_confirmation":
        tab = boss.tab_for_id(args[0])
        return words(describe(tab, _pane(tab.active_window)), "tab") if tab is not None else None
    if what in WHOLE:
        managers = list(boss.os_window_map.values()) if what == "handle_quit_confirmation" else [boss.os_window_map[args[0]]]
        tabs = [t for tm in managers for t in tm]
        return words(describe((w for t in tabs for w in t), _pane(boss.active_window), whole=True), "kitty" if what == "handle_quit_confirmation" else "window", len(tabs))
    return None


def _nothing_lost(boss, callback, args) -> bool:
    """kitty asks because programs run, and every one of them lives in Rex. Somebody who set a number of panes is asked all the same."""
    try:
        from kitty.fast_data_types import get_options
    except ImportError:
        return False
    limit = get_options().confirm_os_window_close
    if (limit[0] if isinstance(limit, tuple) else limit) >= 0 or getattr(callback, "__self__", None) is not boss:
        return False
    managers = list(boss.os_window_map.values()) if not args else [boss.os_window_map[args[0]]]
    return not any(kind in ("run", "resume", "shell") for _name, kind in describe((w for tm in managers for t in tm for w in t), whole=True))


def _go_on(_timer=None) -> None:
    """Every window that waits: a script can close two in one moment."""
    then, _RT.then = getattr(_RT, "then", None) or [], []
    for callback, args in then:
        try:
            callback(True, *args)
        except Exception:
            _log()


def _pane(window):
    while window is not None and getattr(window, "overlay_parent", None) is not None:
        window = window.overlay_parent
    return window


def reason(states: dict, ids, windows=()) -> str:
    """Why it asks about the windows `ids` (kittymux_closerule.check, the most urgent first), and what becomes of them: "Claude Code is
    working, and 2 more.", "nvim and ssh are still running."."""
    found = [states[str(i)] for i in ids]
    here = {w.id: w for w in windows}
    fate = [(who or "the agent", "resume" if state != "running" and i in here and resumable(here[i]) else "run")
            for i, (state, who) in zip(ids, found) if state not in ("nothing", "ended")]
    said = after(fate)
    if all(state == "running" for state, _who in found):
        return "\n".join([words(fate)[1].split("\n")[0], *said])
    state, who = found[0]
    if state == "nothing":
        return f"{len(ids)} panes, nothing running." if len(ids) > 1 else "Nothing is running."
    return "\n".join([f"{who or 'An agent'} {DOING.get(state, 'is busy')}" + (f", and {len(ids) - 1} more." if len(ids) > 1 else "."), *said])


def deadline(boss, tabs=(), pane=None) -> str:
    """Only promise time for undo where the close actually keeps the program."""
    import kittymux_undo as undo
    stay = undo.seconds()
    if not stay:
        return ""
    if pane is not None:
        tab = pane.tabref() if hasattr(pane, "tabref") else None
        if tab is None:
            return ""
        tabs, pane = [tab], undo.taken(tab, pane)
    for tab in tabs:
        tm = tab.tab_manager_ref() if hasattr(tab, "tab_manager_ref") else None
        if tm is None or (pane is None and len(tm.tabs) <= len(tabs)) or not undo._may(boss, tm, tab, pane):
            return ""
    if all(undo.rex(w) for w in ([pane] if pane is not None else [w for tab in tabs for w in tab])):
        return ""                                # only views close: nothing ends (also when there are no tabs)
    duration = "1 minute" if stay == 60 else f"{stay // 60} minutes" if stay >= 60 else f"{stay:g} seconds"
    return f"Ends after {duration} unless undone." if len(tabs) == 1 else f"Jobs end after {duration} unless undone."


def explain(line, delay):
    """`delay` (`deadline`) says when what would be lost ends, so the question does not say "lost" as well."""
    return "\n".join([said for said in line.split("\n") if not said.endswith("will be lost.")] + [delay]) if delay else line


def busy(boss, windows, active, tab: int, states: dict, ids, again: str, then) -> bool:
    """Ask before these panes close (kittymux_closerule decided that), with the reason. `tab`: the id of the tab it would close, 0
    for a pane. `then()` runs on a yes; `again` is the close key, and pressing it once more is one. False when the card cannot show."""
    title = words(describe(windows, active), "tab" if tab else "pane")[0]
    delay = deadline(boss, [boss.tab_for_id(tab)]) if tab else deadline(boss, pane=active)
    return question(boss, boss.active_window, title, explain(reason(states, ids, windows), delay), "Close", lambda ok: then() if ok else None, "no", again, tab) is not None


def ask_close(boss, tab_ids, anchor_rect=None, again: str = "click ×", always: bool = False, *, batch: str = "", menu: bool = False) -> None:
    """See the top of this file. `again` is only for the one-line question in the row, where the card cannot show."""
    tabs = [t for t in (boss.tab_for_id(int(i)) for i in tab_ids) if t is not None]
    if not tabs:
        return
    with near("menu" if batch else "row", anchor_rect if callable(anchor_rect) else lambda: anchor_rect):
        try:
            if batch or len(tabs) > 1:
                _many(boss, tabs, always, batch)
            else:
                _one(boss, tabs[0], again, always)
        except Exception:
            _log()
            if batch or menu:
                return  # A failed menu confirmation must never approve a close.
            for tab in tabs:
                boss.close_tab(tab)                      # never trap a close behind a bug


def _one(boss, tab, again: str, always: bool) -> None:
    import kittymux_closeguard as guard
    import kittymux_closerule as rule
    import kittymux_undo as undo
    wins, mode = list(tab), rule.mode()
    states, ids = rule.check(wins, mode)
    if always and not ids:
        title, line = words(describe(wins, tab.active_window))
        line = explain(line, deadline(boss, [tab]))
        boss.confirm(Ask(f"{title} {line}", title, line, tab=tab.id), lambda ok, *_: undo.close_tab(boss, tab) if ok else None, window=boss.active_window, title=title)
        return
    if guard.decide("tab", tab.id, ids) == "close":
        undo.close_tab(boss, tab) if ids or mode == "auto" and not rule.kittys_word(len(wins)) else boss.close_tab(tab)
        return
    if busy(boss, wins, tab.active_window, tab.id, states, ids, "", lambda: undo.close_tab(boss, tab)):
        guard.clear()
        return
    import kittymux_pxbar
    import kittymux_timers
    state, who = states[str(ids[0])]
    line = guard.question(who, state, again, "tab", len(ids) - 1)
    delay = deadline(boss, [tab])
    if _no_inline_room(tab):            # the compact rail or an icon-only top tab has no room for a line: kitty's own question, not silence
        guard.clear()
        boss.confirm(explain(line.split(" · ")[0], delay), lambda ok, *_: undo.close_tab(boss, tab) if ok else None, window=boss.active_window, title="Close a busy agent?")
        return
    guard.set_text(f"{line} · {delay}" if delay else line, guard.short(again))
    guard.refresh(boss, ids)
    kittymux_timers.add("kittymux_closeguard", "lapse", guard.CONFIRM_S + 0.05, False)


def _no_inline_room(tab) -> bool:
    import kittymux_pxbar
    if kittymux_pxbar.rail(tab.os_window_id):
        return True
    tm = tab.tab_manager_ref() if hasattr(tab, "tab_manager_ref") else None
    frame = getattr(getattr(tm, "tab_bar", None), "_kirx_strip", None)
    if frame is not None:
        import kittymux_topbar as top
        w = next(((r - l) / frame.scale for tid, l, r in frame.spans if tid == tab.id), 0)
        return w < top.ICON_THRESHOLD
    return False


def _batch_line(states, ids, wins):
    needs = sum(state in ("waiting", "limited") for state, _ in states.values())
    working = sum(state == "working" for state, _ in states.values())
    parts = []
    if needs:
        parts.append("1 agent needs you." if needs == 1 else f"{needs} agents need you.")
    if working:
        parts.append("1 agent is working." if working == 1 else f"{working} agents are working.")
    return " ".join(parts) if parts else reason(states, ids, wins)


def _notice(boss, text):
    """A single passive notification for the batch, without an action or a focus request."""
    try:
        manager = boss.notification_manager
        cmd = manager.create_notification_cmd()
        cmd.title = text
        cmd.actions = frozenset()
        cmd.sound_name = "silent"
        manager.notify_with_command(cmd, 0)
    except Exception:
        _log()


def _change(before, after, previous_agent, current_agent):
    # A completion stops being a close risk once read. The scanner still knows who finished.
    if current_agent and previous_agent and current_agent[1] and current_agent[1] == previous_agent[1]:
        if current_agent[0] == "done" and previous_agent[0] != "done":
            import kittymux_agents
            return f"{kittymux_agents.product_label(current_agent[1])} just finished."
    state, who = after or ("", "")
    if who and who == (before or ("", ""))[1]:
        if state == "finished":
            return f"{who} just finished."
        if state in DOING:
            return f"{who} {DOING[state]}."
    return "What was running changed."


def _many(boss, tabs, always: bool, batch="") -> None:
    import kittymux_closerule as rule
    import kittymux_undo as undo
    import kittymux_closeguard as guard

    def panes(tab):
        return [w for w in tab if getattr(w, "overlay_parent", None) is None]

    wins = [w for t in tabs for w in panes(t)]
    mode = rule.mode()
    states, ids = rule.check(wins, mode)
    # The close rule omits quiet agents. Still protect their identity and verdict while a question is open.
    agent_snapshot = guard.window_states(wins).copy() if batch else {}
    planned = {t.id: (getattr(t, "os_window_id", None), tuple(w.id for w in panes(t))) for t in tabs}

    # Always supplies a "nothing" reason only when the entire group is quiet.
    # It must not make one quiet tab in a mixed batch appear to have changed.
    def risk(values, wid):
        found = values.get(wid)
        return None if found and found[0] == "nothing" else found

    def close(ok=True, *_):
        skipped = []
        for tab in tabs if ok else ():
            if boss.tab_for_id(tab.id) is not tab:
                continue
            if batch:
                current = panes(tab)
                if (tab.os_window_id, tuple(w.id for w in current)) != planned[tab.id]:
                    skipped.append("The layout changed.")
                    continue
                latest, _ = rule.check(current, mode)
                now = guard.window_states(current)
                changed = next((key for key in (str(w.id) for w in current)
                                if risk(latest, key) != risk(states, key) or now.get(key) != agent_snapshot.get(key)), None)
                if changed is not None:
                    skipped.append(_change(states.get(changed), latest.get(changed),
                                           agent_snapshot.get(changed), now.get(changed)))
                    continue
            undo.close_tab(boss, tab)
        if skipped:
            _notice(boss, f"Left 1 tab open. {skipped[0]}" if len(skipped) == 1 else
                    f"Left {len(skipped)} tabs open. Their panes or agents changed.")

    if not always and not ids:
        from kitty.fast_data_types import get_options
        _msg, running = boss.close_windows_with_confirmation_msg(wins, boss.active_window)
        limit = get_options().confirm_os_window_close[0] if mode != "auto" or rule.kittys_word(len(wins)) else 0
        if not limit or (running if limit < 0 else len(wins)) < abs(limit):
            close()
            return
    title = f"Close {len(tabs)} {'tab' if len(tabs) == 1 else 'tabs'}?"
    if batch:
        if len(tabs) == 1:
            import kittymux_pxbar as px
            from kittymux_place import clean
            tab = tabs[0]
            name = getattr(px.row(tab.os_window_id, tab.id), "title", "")
            name = clean(name or getattr(tab, "name", "") or getattr(tab, "effective_title", ""))
            title = f"Close {name}?" if name else "Close this tab?"
        elif batch == "others":
            title = f"Close {len(tabs)} other tabs?"
        line = _batch_line(states, ids, wins) if ids else words(describe(wins), "window", len(tabs))[1]
    else:
        line = reason(states, ids, wins) if ids else words(describe(wins), "window", len(tabs))[1]
    line = explain(line, deadline(boss, tabs))
    boss.confirm(Ask(f"{title} {line}", title, line), close, window=boss.active_window, title=title, confirm_on_accept=not batch)


def _row(boss, tab_id: int):
    import kittymux_pxbar as px
    tab = boss.tab_for_id(tab_id) if tab_id else None

    def box():
        return px.row_box(tab.os_window_id, tab_id)
    return ("row", box) if tab is not None and box() else None


def _middle(origin):
    from kittymux_cards import outer_box
    return "pane", lambda: outer_box(_pane(origin).geometry)


def question(boss, origin, title: str, line: str, yes: str, answer, chosen: str, again: str = "", tab: int = 0, whole: bool = False):
    """Show the card: at what was clicked, else at the row of the `tab` it would close, else over the pane, or over the `whole` window. `answer(True, False or None)` runs once: None
    when it went away without one. The overlay window, or None."""
    import kittymux_askpx
    import kittymux_small as S

    class Question(S.Small):
        said = title, line

        def render(self, room, scale):
            return kittymux_askpx.render(title, line, yes, "Cancel", self.colors, room[0], scale, chosen=self.chosen, hot=self.hot,
                                         pressed=self.pressed if self.pressed == self.hot else None, resources=S.resources())

        def press(self, ev):
            from kitty.fast_data_types import GLFW_PRESS
            if again and ev.action == GLFW_PRESS and S.chord(ev) == frozenset(again.split("+")):     # a held key repeats: not an answer
                self.choose("yes")
                return True
            return super().press(ev)

        def key(self, name):
            if name == "enter" or name == " ":
                self.choose(self.chosen)
            elif name == "y":
                self.choose("yes")
            elif name in ("n", "escape", "ctrl+c"):
                self.choose("no")
            elif name in ("left", "right", "tab", "back"):
                self.chosen = {"left": "no", "right": "yes"}.get(name) or ("no" if self.chosen == "yes" else "yes")
                self.draw()

        def choose(self, name):
            if name is not None:
                self.close(lambda: answer(name == "yes"))

        def leave(self):
            answer(None)

    Question.colors, Question.chosen = S.palette(), chosen
    Question.where = None if whole else _RT.where or _row(boss, tab) or _middle(origin)
    return S.open_over(boss, origin, "ask", Question)


def wrap_confirm(original):
    def confirm(boss, msg, callback, *args, window=None, confirm_on_cancel=False, confirm_on_accept=True, title=""):
        try:
            what = getattr(callback, "__name__", "")
            if what in WHOLE and _nothing_lost(boss, callback, args):
                import kittymux_timers
                _RT.then = [*(getattr(_RT, "then", None) or ()), (callback, args)]
                kittymux_timers.add("kittymux_ask", "_go_on", 0, False)      # not now: kitty writes down after this that it is asking
                return types.SimpleNamespace(id=0)
            said = (msg.title, msg.line) if isinstance(msg, Ask) else about(boss, callback, args)
            if said and not isinstance(msg, Ask) and what not in WHOLE:
                delay = (deadline(boss, [boss.tab_for_id(args[0])]) if what == "handle_close_tab_confirmation"
                         else deadline(boss, pane=boss.window_id_map.get(args[0])))
                said = said[0], explain(said[1], delay)
                msg = explain(msg, delay)
            if said:
                def answer(ok):
                    callback(confirm_on_cancel if ok is None else ok, *args)
                overlay = question(boss, window or boss.active_window, *said, getattr(msg, "yes", "Quit" if said[0].startswith("Quit") else "Close"),
                                   answer, "no",
                                   tab=getattr(msg, "tab", 0) or (args[0] if what == "handle_close_tab_confirmation" else 0), whole=what in WHOLE)
                if overlay is not None:
                    return overlay
        except Exception:
            _log()
        return original(boss, str(msg).replace("\n", " "), callback, *args, window=window, confirm_on_cancel=confirm_on_cancel, confirm_on_accept=confirm_on_accept, title=title)
    return confirm


def install() -> None:
    try:
        from kitty.boss import Boss
    except ImportError:
        return                                  # no kitty around this process: nothing asks
    for name in ("kittymux_held", "kittymux_ending", "kittymux_undo", "kittymux_kept"):
        try:
            __import__(name).install()
        except Exception:
            _log()
    if not hasattr(Boss, "confirm"):
        return                                  # another kitty asks another way, and keeps its own question
    try:
        from kittymux_barsize import _hook
        _hook(Boss, "confirm", wrap_confirm)
    except Exception:
        _log()


def _log() -> None:
    import traceback
    sys.stderr.write("kirx question: " + traceback.format_exc())
