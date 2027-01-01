"""The close question: which words it uses, and the one place every one of them passes.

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
DOING = {"working": "is working", "waiting": "needs you", "limited": "hit a limit"}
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
    def __new__(cls, text: str, title: str, line: str, yes: str = "Close"):
        self = super().__new__(cls, text)
        self.title, self.line, self.yes = title, line, yes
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


def words(panes, noun: str = "tab", tabs: int = 1) -> tuple[str, str]:
    """(title, line). `panes`: one (program, kind) per pane, the active one first; kind is "run", "prompt" (only its shell is open),
    "shell" (a shell that cannot say whether it is at its prompt) or "rex" (a view: the program lives on the Rex server)."""
    panes = list(panes)
    stops = [name for name, kind in panes if kind == "run"]
    rex = [name for name, kind in panes if kind == "rex"]
    title = f"Close {panes[0][0]}?" if len(panes) == 1 else f"Close this {noun}?"
    if noun == "kitty":
        title = "Quit kitty?"
    if stops:
        seen = list(dict.fromkeys(stops))[:NAMED]
        more = len(stops) - len(seen)
        named = ", ".join(seen) + (f" and {more} more" if more else "") if len(seen) < 2 or more else " and ".join(seen)
        line = f"{named} {'is' if len(stops) == 1 else 'are'} still running" + (f" in {tabs} tabs." if tabs > 1 else ".")
        if rex:
            line += " Rex keeps the rest."
    elif rex:
        line = "It keeps running in Rex." if len(panes) == 1 else "Everything keeps running in Rex."
    elif len(panes) == 1:
        line = "Nothing else is running."
    else:
        line = f"{len(panes)} panes, nothing running."
    return title, line


def describe(windows, active=None) -> list:
    """`words`' input from kitty's windows. Overlays stand for the pane under them."""
    import kittymux_agents
    from kittymux_cards import foreground
    out = []
    for w in sorted((w for w in windows if getattr(w, "overlay_parent", None) is None), key=lambda w: w is not active):
        uv = getattr(w, "user_vars", None) or {}
        if uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block"):
            agent = str(uv.get("kittymux_rex_agent") or "")
            out.append((kittymux_agents.product_label(agent) if agent in kittymux_agents.AGENTS else "this pane", "rex"))
            continue
        name = program(foreground(w.child)[0], uv)
        kind = "prompt" if w.at_prompt else "shell" if name in SHELLS or name == "shell" else "run"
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
        return words(describe((w for t in tabs for w in t), _pane(boss.active_window)), "kitty" if what == "handle_quit_confirmation" else "window", len(tabs))
    return None


def _pane(window):
    while window is not None and getattr(window, "overlay_parent", None) is not None:
        window = window.overlay_parent
    return window


def busy(boss, windows, active, noun: str, states: dict, ids, again: str, then) -> bool:
    """Ask before a busy agent is closed (kittymux_closeguard decided that), with the reason. `then()` runs on a yes; `again` is the close
    key, and pressing it once more is one. False when the card cannot show: the caller asks in the tab's row."""
    import kittymux_agents
    state, agent = states[str(ids[0])]
    who = kittymux_agents.product_label(agent) if agent else "An agent"
    line = f"{who} {DOING.get(state, 'is busy')}" + (f", and {len(ids) - 1} more." if len(ids) > 1 else ".")
    title = words(describe(windows, active), noun)[0]
    return question(boss, boss.active_window, title, line, "Close", lambda ok: then() if ok else None, "yes", again) is not None


def _middle(origin):
    from kittymux_cards import outer_box
    return "pane", lambda: outer_box(_pane(origin).geometry)


def question(boss, origin, title: str, line: str, yes: str, answer, chosen: str, again: str = "", whole: bool = False):
    """Show the card: at what was clicked, else over the pane, or over the `whole` window. `answer(True, False or None)` runs once: None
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
    Question.where = None if whole else _RT.where or _middle(origin)
    return S.open_over(boss, origin, "ask", Question)


def wrap_confirm(original):
    def confirm(boss, msg, callback, *args, window=None, confirm_on_cancel=False, confirm_on_accept=True, title=""):
        try:
            said = (msg.title, msg.line) if isinstance(msg, Ask) else about(boss, callback, args)
            if said:
                def answer(ok):
                    callback(confirm_on_cancel if ok is None else ok, *args)
                overlay = question(boss, window or boss.active_window, *said, getattr(msg, "yes", "Quit" if said[0].startswith("Quit") else "Close"),
                                   answer, "yes" if confirm_on_accept else "no",
                                   whole=getattr(callback, "__name__", "") in WHOLE)
                if overlay is not None:
                    return overlay
        except Exception:
            import traceback
            sys.stderr.write("kirx question: " + traceback.format_exc())
        return original(boss, str(msg), callback, *args, window=window, confirm_on_cancel=confirm_on_cancel, confirm_on_accept=confirm_on_accept, title=title)
    return confirm


def install() -> None:
    try:
        from kitty.boss import Boss
    except ImportError:
        return                                  # no kitty around this process: nothing asks
    if not hasattr(Boss, "confirm"):
        return                                  # another kitty asks another way, and keeps its own question
    try:
        from kittymux_barsize import _hook
        _hook(Boss, "confirm", wrap_confirm)
    except Exception:
        import traceback
        sys.stderr.write("kirx question: " + traceback.format_exc())
