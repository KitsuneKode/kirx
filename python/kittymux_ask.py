"""The close question: which words it uses, and the one place every one of them passes.

ask_close(boss, tab_ids, anchor_rect=None) is the entry point for anything that closes tabs (a menu, a cross, a middle click, a list):
- It closes them, or opens ONE small card first when a busy agent or kitty's own rule asks for it, and closes them on a yes. It returns
  nothing, never raises, and never blocks: do nothing after it.
- `anchor_rect` is (left, top, right, bottom) of the thing that was clicked, in window pixels from the top left, as kitty's mouse events
  are. It may be a function that gives it, and then the card follows a resize. The card opens right below it, or above when there is no
  room. None: the tab's own row in the sidebar, full or compact; without a row on screen, over the pane.
- `always` asks even when nothing is busy: for a gesture that is easy to make by accident.
- Call it from kitty's process, on the release of the button. Ids of tabs that are gone are ignored.

kitty asks all its close questions through `Boss.confirm`: a tab, a pane, an OS window, quitting, from a key, the pointer or its own
menu. `install` wraps that one public method. A question about closing, or one of ours (`Ask`), becomes the small card; anything else,
an older kitty, text mode or a failure gets kitty's own question, unchanged. kitty still decides whether to ask."""
from __future__ import annotations

from contextlib import contextmanager
import os
import sys
import types

SHELLS = {"sh", "bash", "zsh", "fish", "dash", "ksh", "nu", "xonsh", "elvish", "tcsh", "csh", "pwsh"}
RUNNERS = {"python", "python3", "node", "bun", "deno", "ruby", "perl", "bash", "sh", "zsh"}      # the script says more than they do
NAMED = 2                        # programs named before "and 3 more"
WHOLE = ("handle_close_os_window_confirmation", "handle_quit_confirmation")        # about more than one tab: in the middle of the window
DOING = {"working": "is working", "waiting": "needs you", "limited": "hit a limit", "running": "is still running",
         "finished": "finished, and you have not looked", "ended": "ended, and you have not looked"}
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


def program(cmd, user_vars=None) -> str:
    """What a command line is called: "Claude Code", "nvim", "vite". Never a path or its arguments."""
    import kittymux_agents as agents
    from kittymux_place import clean
    agent = agents.agent_in(cmd, user_vars)
    if agent:
        return agents.product_label(agent)
    args, _shift = agents.command_argv(cmd)
    while len(args) > 1 and os.path.basename(args[0]).lower() in agents._WRAPPERS:
        args = args[1:]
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
        return agent is not None and bool(agent["sid"] or known[agent["agent"]].get("latest") and known[agent["agent"]].get("locator") != "claude-registry")
    except Exception:
        return False


def describe(windows, active=None, whole: bool = False) -> list:
    """`words`' input from kitty's windows. Overlays stand for the pane under them. `whole`: kitty or its window goes, not the panes
    themselves, so what is kept in Rex goes on."""
    import kittymux_agents
    import kittymux_kept
    from kittymux_cards import foreground
    out = []
    for w in sorted((w for w in windows if getattr(w, "overlay_parent", None) is None), key=lambda w: w is not active):
        uv = getattr(w, "user_vars", None) or {}
        if uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block"):
            agent = str(uv.get("kittymux_rex_agent") or "")
            out.append((kittymux_agents.product_label(agent) if agent in kittymux_agents.AGENTS else "this pane", "rex"))
            continue
        command = foreground(w.child)[0]
        name = program(command, uv)
        if whole and kittymux_kept.of(w) is not None:
            out.append((name, "kept"))
            continue
        kind = "prompt" if w.at_prompt else "shell" if name in SHELLS or name == "shell" else "run"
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
    then, _RT.then = getattr(_RT, "then", None), None
    if then:
        then[0](True, *then[1])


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


def busy(boss, windows, active, tab: int, states: dict, ids, again: str, then) -> bool:
    """Ask before these panes close (kittymux_closerule decided that), with the reason. `tab`: the id of the tab it would close, 0
    for a pane. `then()` runs on a yes; `again` is the close key, and pressing it once more is one. False when the card cannot show."""
    title = words(describe(windows, active), "tab" if tab else "pane")[0]
    return question(boss, boss.active_window, title, reason(states, ids, windows), "Close", lambda ok: then() if ok else None, "yes", again, tab) is not None


def ask_close(boss, tab_ids, anchor_rect=None, again: str = "click ×", always: bool = False) -> None:
    """See the top of this file. `again` is only for the one-line question in the row, where the card cannot show."""
    tabs = [t for t in (boss.tab_for_id(int(i)) for i in tab_ids) if t is not None]
    if not tabs:
        return
    with near("row", anchor_rect if callable(anchor_rect) else lambda: anchor_rect):
        try:
            _one(boss, tabs[0], again, always) if len(tabs) == 1 else _many(boss, tabs, always)
        except Exception:
            _log()
            for tab in tabs:
                boss.close_tab(tab)                      # never trap a close behind a bug


def _one(boss, tab, again: str, always: bool) -> None:
    import kittymux_closeguard as guard
    import kittymux_closerule as rule
    wins, mode = list(tab), rule.mode()
    states, ids = rule.check(wins, mode)
    if always and not ids:
        title, line = words(describe(wins, tab.active_window))
        boss.confirm(Ask(f"{title} {line}", title, line, tab=tab.id), lambda ok, *_: boss.close_tab_no_confirm(tab) if ok else None, window=boss.active_window, title=title)
        return
    if guard.decide("tab", tab.id, ids) == "close":
        (boss.close_tab_no_confirm if ids or mode == "auto" and not rule.kittys_word(len(wins)) else boss.close_tab)(tab)
        return
    if busy(boss, wins, tab.active_window, tab.id, states, ids, "", lambda: boss.close_tab_no_confirm(tab)):
        guard.clear()
        return
    import kittymux_pxbar
    import kittymux_timers
    state, who = states[str(ids[0])]
    line = guard.question(who, state, again, "tab", len(ids) - 1)
    if kittymux_pxbar.rail(tab.os_window_id):            # the compact bar has no room for a line: kitty's own question, not silence
        guard.clear()
        boss.confirm(line.split(" · ")[0], lambda ok, *_: boss.close_tab_no_confirm(tab) if ok else None, window=boss.active_window, title="Close a busy agent?")
        return
    guard.set_text(line, guard.short(again))
    guard.refresh(boss, ids)
    kittymux_timers.add("kittymux_closeguard", "lapse", guard.CONFIRM_S + 0.05, False)


def _many(boss, tabs, always: bool) -> None:
    from kitty.fast_data_types import get_options
    import kittymux_closerule as rule
    wins, mode = [w for t in tabs for w in t], rule.mode()
    states, ids = rule.check(wins, mode)
    _msg, running = boss.close_windows_with_confirmation_msg(wins, boss.active_window)
    limit = get_options().confirm_os_window_close[0] if mode != "auto" or rule.kittys_word(len(wins)) else 0

    def close(ok=True, *_):
        for tab in tabs if ok else ():
            if boss.tab_for_id(tab.id) is tab:
                boss.close_tab_no_confirm(tab)
    if not always and not ids and not (limit and (running if limit < 0 else len(wins)) >= abs(limit)):
        close()
        return
    title = f"Close {len(tabs)} tabs?"
    line = reason(states, ids, wins) if ids else words(describe(wins), "window", len(tabs))[1]
    boss.confirm(Ask(f"{title} {line}", title, line), close, window=boss.active_window, title=title)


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
                _RT.then = (callback, args)
                kittymux_timers.add("kittymux_ask", "_go_on", 0, False)      # not now: kitty writes down after this that it is asking
                return types.SimpleNamespace(id=0)
            said = (msg.title, msg.line) if isinstance(msg, Ask) else about(boss, callback, args)
            if said:
                def answer(ok):
                    callback(confirm_on_cancel if ok is None else ok, *args)
                overlay = question(boss, window or boss.active_window, *said, getattr(msg, "yes", "Quit" if said[0].startswith("Quit") else "Close"),
                                   answer, "yes" if confirm_on_accept else "no",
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
    for name in ("kittymux_held", "kittymux_ending", "kittymux_kept"):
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
