# kittymux peek — a quick card for ONE tab: what runs there, what it wants from you, and the tail
# of its screen. Opened by right-clicking a tab in the vertical bar (kitty gives its tab bar no hover
# events, so a click is the nearest thing to a link-preview hover), or by hand:
#   kitten python/peek-kit.py <tab id>
# Enter jumps there (to the pane that is asking, if one is); r renames it, s splits it, m mutes it, x closes it (the row of
# actions above the footer, clickable too: kittymux_tabactions runs them in kitty); Esc / q / a click elsewhere closes the card.
# All colours derive from the live kitty theme; data comes from a native tab snapshot on a bounded worker.

import json
import os
import subprocess
import sys
import time
from pathlib import Path

from kittens.tui.handler import Handler, kitten_ui, result_handler
from kittens.tui.loop import Loop
from kittens.tui.operations import MouseTracking, set_cursor_position, styled
from kitty.fast_data_types import wcswidth
from kitty.key_encoding import EventType
from kitty.rgb import Color
from kitty.typing_compat import BossType

_CONFIG_DIR = os.environ.get("KITTY_CONFIG_DIRECTORY", str(Path.home() / ".config" / "kitty"))
def _source_dir():
    # Kitty execs compiled source without __file__; argv[0] belongs to the runner.
    return os.path.dirname(os.path.realpath(_source_dir.__code__.co_filename))


for _d in (_CONFIG_DIR, _source_dir()):
    if _d:
        if _d in sys.path:
            sys.path.remove(_d)
        sys.path.insert(0, _d)
import kittymux_agents  # noqa: E402
import kittymux_deck as deck  # noqa: E402
import kittymux_features  # noqa: E402
import kittymux_modal  # noqa: E402
import kittymux_place
import kittymux_tabactions  # noqa: E402
import kittymux_git  # noqa: E402
import kittymux_theme  # noqa: E402
import kittymux_titles  # noqa: E402

_STATE_DIR = Path(os.environ["KITTYMUX_STATE"]) if os.environ.get("KITTYMUX_STATE") else \
    Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "kittymux"
_REFRESH_EVERY = 1.0
_CARD_WIDTH = 78
_PREVIEW_LINES = 14
_STALE_AFTER = 15.0
_ICON_BRANCH = ""
_ICON_FOLDER = ""


def _C(rgb: int) -> Color:
    return Color(rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255)


def _cells(s: str) -> int:
    return max(0, wcswidth(s))


def _short_home(p: str) -> str:
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home) else p


def _rc(*args: str) -> str:
    p = main.remote_control(list(args), capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ""


def _project(cwd: str) -> str:
    if not cwd:
        return ""
    try:
        return kittymux_place.facts(cwd, kittymux_git.info(cwd)).project
    except Exception:
        return ""


def _title(raw: str, agent: str | None, cwd: str, tidy_on: bool) -> str:
    """The same name the bar and the panel show (`kittymux_titles.tidy`), or the raw title when that switch is off."""
    text = raw or ""
    if tidy_on:
        text = kittymux_titles.tidy(text, agent, _project(cwd)).text or text
    return kittymux_agents.strip_title_prefix(text)


def collect(tab_id: int, selected_id: int = 0) -> dict | None:
    """Everything the card shows, or None when the tab no longer exists."""
    try:
        tab = json.loads(_rc("kitten", str(Path(deck.__file__).resolve().parent / "pane-snapshot.py"), str(tab_id)))
    except Exception:
        return None
    if tab is None:
        return None
    wins = tab.get("windows") or []
    if not wins:
        return None
    hist = [i for i in tab.get("active_window_history") or [] if any(w["id"] == i for w in wins)]
    aw = next((w for w in wins if w["id"] == (hist[0] if hist else wins[0]["id"])), wins[0])
    panes = kittymux_agents.load_panes(str(_STATE_DIR / f"panes-{os.getppid()}.json"))
    name, tool = kittymux_agents.identify(aw)
    now = time.monotonic()
    state, deciding = kittymux_agents.tab_verdict(panes, [w["id"] for w in wins], aw["id"], name is not None,
                                                  now, _STALE_AFTER)
    focus_id = int(deciding) if deciding and state in kittymux_agents.NEEDS_YOU else aw["id"]
    if any(w["id"] == selected_id for w in wins):
        focus_id = selected_id
    shown = next((w for w in wins if w["id"] == focus_id), aw)
    gi = kittymux_git.info(shown.get("cwd", "")) if shown.get("cwd") else None
    text = _rc("get-text", "--extent", "screen", "--match", f"id:{shown['id']}")
    tail = [ln.rstrip() for ln in text.rstrip().splitlines() if ln.strip()][-_PREVIEW_LINES:]
    try:
        tidy_on = kittymux_features.enabled("titles", str(_STATE_DIR))
    except Exception:
        tidy_on = True
    shown_agent = kittymux_agents.identify(shown)[0]
    return {
        "title": _title(tab.get("title") or aw.get("title") or "", name, aw.get("cwd", ""), tidy_on),
        "agent": name or "", "tool": tool or "", "state": state,
        "reason": kittymux_agents.resolve_msg(panes.get(str(deciding or aw["id"])), state) if state else "",
        "cwd": shown.get("cwd", ""), "branch": "" if gi is None or gi.branch == "detached" else gi.branch,
        "tab_id": tab_id, "focus_id": focus_id,
        "rects": tab.get("rects") or [],
        "panes": [{"id": w["id"], "agent": n or "", "glyph": (kittymux_agents.AGENTS[n].glyph if n else kittymux_agents.TOOLS.get(t or "", "")),
                   "state": kittymux_agents.fresh_verdict(panes.get(str(w["id"])), now) if w["id"] != aw["id"]
                   else kittymux_agents.resolve_status(panes.get(str(w["id"])), n is not None, now, _STALE_AFTER),
                   "title": _title(w.get("title") or "", n, w.get("cwd", ""), tidy_on), "active": w["id"] == aw["id"]}
                  for w in wins for n, t in [kittymux_agents.identify(w)]] if len(wins) > 1 else [],
        "tail": tail, "shown_title": _title(shown.get("title") or "", shown_agent, shown.get("cwd", ""), tidy_on),
    }


class Peek(Handler):
    mouse_tracking = MouseTracking.buttons_only

    def __init__(self, tab_id: int):
        super().__init__()
        self.tab_id = tab_id
        self._selected_id = 0
        self.scroll = 0
        self._pane_hits = {}
        self._act_hits: list = []     # (x0, x1, action) on the action row
        self.action = ""              # what the card asked kitty to do with the tab when it closed (kittymux_tabactions)
        self._inflight = False
        self.card: dict | None = None
        self.gone = False
        self._alive = True

    def initialize(self) -> None:
        try:
            _rc(*kittymux_modal.marker_argv("peek"))
        except Exception:
            pass
        self.pal = kittymux_theme.from_colors(
            kittymux_theme.parse_kitty_colors(_rc("get-colors", "--configured")))
        self._worker = deck.LatestWorker(
            lambda request: collect(*request),
            lambda generation, card: self.asyncio_loop.call_soon_threadsafe(self._apply, generation, card))
        self._refresh()
        self.draw_screen()
        self.asyncio_loop.call_later(_REFRESH_EVERY, self._tick)

    def finalize(self) -> None:
        self._alive = False
        if hasattr(self, "_worker"):
            self._worker.close()

    def _refresh(self, force=False) -> None:
        if self._alive and (force or not self._inflight):
            self._inflight = True
            self._worker.submit((self.tab_id, self._selected_id))

    def _tick(self) -> None:
        if self._alive:
            self._refresh()
            self.asyncio_loop.call_later(_REFRESH_EVERY, self._tick)

    def _apply(self, generation, card) -> None:
        if not self._alive or not self._worker.is_current(generation):
            return
        self._inflight = False
        self.gone = card is None
        self.card = card
        self.draw_screen()

    # ---- drawing ----------------------------------------------------------
    def _seg(self, text, fg=None, bg=None, bold=False) -> str:
        return styled(text, fg=_C(fg) if fg is not None else None,
                      bg=_C(bg) if bg is not None else None, bold=bold)

    def _line(self, parts: list, width: int, bg: int) -> str:
        out, used = "", 0
        for text, fg, bold in parts:
            room = width - used
            if room <= 0:
                break
            t = deck.fit(kittymux_place.clean_line(text), room, _cells)
            out += self._seg(t, fg=fg, bg=bg, bold=bold)
            used += _cells(t)
        return out + (self._seg(" " * (width - used), bg=bg) if used < width else "")

    @Handler.atomic_update
    def draw_screen(self) -> None:
        self._pane_hits = {}
        cols, rows = self.screen_size.cols, self.screen_size.rows
        p = self.pal
        w = self.write
        width = min(cols, _CARD_WIDTH)
        bg = p.bar
        w(set_cursor_position(0, 0) + "\x1b[2J")
        card = self.card
        lines: list[str] = []
        if card is None:
            lines.append(self._line([(" " + ("this tab is gone" if self.gone else "loading…"), p.faint, False)], width, bg))
        else:
            st = card["state"]
            state_fg = {"waiting": p.waiting, "working": p.working, "limited": p.waiting, "error": p.alert,
                        "done": kittymux_theme.blend(p.done, p.bg, 0.65)}.get(st)
            agent = kittymux_agents.AGENTS.get(card["agent"])
            glyph = agent.glyph if agent else kittymux_agents.TOOLS.get(card["tool"], "")
            title = card["title"] or "—"
            head = [(" ", p.text, False), (glyph or " ", agent.brand if agent else p.muted, False), (" ", p.text, False),
                    (title, p.text, True)]
            right = f"{kittymux_agents.state_glyph(st)} {st} " if state_fg is not None else ""
            header_room = max(0, width - _cells(right))
            prefix = 1 + _cells(glyph or " ") + 1
            lines.append(self._line(head, header_room, bg) + self._seg(right, fg=state_fg, bg=bg, bold=True))
            # The header already shows the opening of a long title. The rows under it are only the cut-off tail.
            for text in deck.wrap_detail(deck.clipped_suffix(title, max(0, header_room - prefix), _cells), width - 2, _cells):
                lines.append(self._line([(" " + text, p.faint, False)], width, bg))
            lines.append(self._line([("─" * width, p.line, False)], width, bg))
            if card["reason"]:
                lines.append(self._line([(" " + card["reason"], state_fg or p.text, True)], width, bg))
            for value in (card["branch"], _short_home(card["cwd"])):
                for text in deck.wrap_detail(value, width - 2, _cells):
                    lines.append(self._line([(" " + text, p.faint, False)], width, bg))
            panes_n = len(card["panes"])
            self._pane_hits = {}
            if panes_n:
                lines.append(self._line([(f" {panes_n} panes · [number] = previewed pane", p.faint, False)], width, bg))
                rects = tuple(tuple(r) for r in card.get("rects", []))
                drawing = deck.numbered_layout(rects, min(32, width - 2), min(10, max(5, panes_n * 3 + 1)), card["focus_id"]) if {r[0] for r in rects} == {p["id"] for p in card["panes"]} else []
                for text in drawing:
                    lines.append(self._line([(" " + text, p.muted, False)], width, bg))
            for i, pane in enumerate(card["panes"]):
                brand = kittymux_agents.AGENTS[pane["agent"]].brand if pane["agent"] in kittymux_agents.AGENTS else p.muted
                pfg = {"waiting": p.waiting, "working": p.working, "limited": p.waiting, "error": p.alert,
                       "done": kittymux_theme.blend(p.done, p.bg, 0.65)}.get(pane["state"])
                mark = kittymux_agents.state_glyph(pane["state"]) if pfg is not None else " "
                label = f" {i + 1} " + (pane["glyph"] or "·") + " "
                badge = "  " + mark
                title_room = max(0, width - _cells(label) - _cells(badge))
                self._pane_hits[len(lines)] = pane["id"]
                lines.append(self._line([(label, brand, False),
                                         (deck.fit(pane["title"] or pane["agent"] or "shell", title_room, _cells),
                                          p.text, pane["id"] == card["focus_id"])], width - _cells(badge), bg)
                             + self._seg(badge, fg=pfg or p.text, bg=bg, bold=True))
            who = next((i + 1 for i, pane in enumerate(card["panes"]) if pane["id"] == card["focus_id"]), 1)
            lines.append(self._line([(f" Preview pane {who}: " + card["shown_title"], p.text, True)], width, bg))
            lines.append(self._line([("─" * width, p.line, False)], width, bg))
            for ln in card["tail"] or ["(empty screen)"]:
                lines.append(self._line([(" " + ln, p.muted, False)], width, bg))
        acts = card is not None and rows >= 6
        page = max(1, rows - (2 if acts else 1))
        self.scroll = max(0, min(self.scroll, max(0, len(lines) - page)))
        footer_text = " 1–9 preview · ⏎ go · esc close"
        if len(lines) > page:
            footer_text = " ↑↓ scroll ·" + footer_text + f" {self.scroll + 1}/{len(lines)}"
        footer = self._line([(footer_text, p.faint, False)], width, bg)
        for y, ln in enumerate(lines[self.scroll:self.scroll + page]):
            w(set_cursor_position(0, y) + ln)
        self._act_hits = []
        if acts:                     # what a right-click offers besides a look: each a key and a click target
            out, x = "", 0
            for ch, name in kittymux_tabactions.ACTIONS:
                chip = f" {ch} {name} "
                if x + _cells(chip) > width:
                    break
                out += self._seg(f" {ch}", fg=p.text, bg=bg, bold=True) + self._seg(f" {name} ", fg=p.muted, bg=bg)
                self._act_hits.append((x, x + _cells(chip), name))
                x += _cells(chip)
            out += self._seg(" " * max(0, width - x), bg=bg)
            w(set_cursor_position(0, rows - 2) + out)
        w(set_cursor_position(0, rows - 1) + footer)
        self.flush()

    def _act(self, name: str) -> None:
        self.action = name
        self.quit_loop()

    # ---- events -----------------------------------------------------------
    def on_key_event(self, key_event, in_bracketed_paste: bool = False) -> None:
        if key_event.type == EventType.RELEASE:
            return
        k = (key_event.key or "").upper()
        if k in ("Q", "ESCAPE"):
            self.quit_loop()
        elif k in ("UP", "DOWN", "PAGE_UP", "PAGE_DOWN"):
            delta = {"UP": -1, "DOWN": 1, "PAGE_UP": -max(1, self.screen_size.rows - 2),
                     "PAGE_DOWN": max(1, self.screen_size.rows - 2)}[k]
            self.scroll = max(0, self.scroll + delta)
            self.draw_screen()
        elif k in "123456789" and len(k) == 1 and self.card is not None:
            panes = self.card["panes"]
            if int(k) <= len(panes):
                self._selected_id = panes[int(k) - 1]["id"]
                self._refresh(force=True)
        elif kittymux_tabactions.key_action(k) and self.card is not None:
            self._act(kittymux_tabactions.key_action(k))
        elif k == "ENTER" and self.card is not None:
            target = self._selected_id if any(p["id"] == self._selected_id for p in self.card["panes"]) else self.card["focus_id"]
            _rc("focus-tab", "--match", f"id:{self.card['tab_id']}")
            _rc("focus-window", "--match", f"id:{target}")
            self.quit_loop()

    def on_click(self, mouse_event) -> None:
        if mouse_event.cell_y == self.screen_size.rows - 2:
            for x0, x1, name in self._act_hits:
                if x0 <= mouse_event.cell_x < x1:
                    self._act(name)
                    return
        wid = self._pane_hits.get(mouse_event.cell_y + self.scroll)
        if wid is not None:
            self._selected_id = wid
            self._refresh(force=True)
        else:
            self.quit_loop()

    def on_resize(self, new_size) -> None:
        self.screen_size = new_size
        self.draw_screen()


@kitten_ui(allow_remote_control=True)
def main(args: list[str]) -> str:
    try:
        tab_id = int(args[1])
    except (IndexError, ValueError):
        print("usage: kitten peek-kit.py <tab id>", file=sys.stderr)
        return ""
    peek = Peek(tab_id)
    Loop().loop(peek)
    return kittymux_tabactions.answer(peek.action, tab_id)


@result_handler()
def handle_result(args: list[str], answer: str, target_window_id: int, boss: BossType) -> None:
    kittymux_tabactions.run(boss, answer, target_window_id=target_window_id)
