# kittymux command palette (ctrl+alt+shift+space): one searchable list of what needs you, every tab, agents you can reopen or start, and a few actions.
#
#   kitten palette-kit.py
#
# Type to filter · ↑ ↓ (ctrl+n / ctrl+p, Page Up / Page Down) choose · Enter does it · a click does it · Esc closes.
#
# This kitten only CHOOSES. It hands the chosen action to `kittymux act` (handle_result, after the overlay is gone, so a focus change is not undone by the
# overlay closing), which validates it again and does it: focus a tab, jump to an agent, reopen a conversation, start an agent, or run one of a few fixed commands.
# The list is drawn by the shared kit (kittymux_ui) from the live theme; what to list and how to rank it is kittymux_palette (pure, tested).

import json
import os
import subprocess
import sys
import threading
import time
from pathlib import Path

from kittens.tui.handler import Handler, kitten_ui, result_handler
from kittens.tui.loop import Loop, MouseButton
from kittens.tui.operations import MouseTracking, set_cursor_position, set_cursor_visible, styled
from kitty.fast_data_types import wcswidth
from kitty.key_encoding import EventType
from kitty.rgb import Color
from kitty.typing_compat import BossType

_CONFIG_DIR = os.environ.get("KITTY_CONFIG_DIRECTORY", str(Path.home() / ".config" / "kitty"))
for _d in (_CONFIG_DIR, os.path.dirname(os.path.realpath(sys.argv[0])) if sys.argv and sys.argv[0] else ""):
    if _d and _d not in sys.path:
        sys.path.insert(0, _d)
import kittymux_activity as A  # noqa: E402
import kittymux_agents  # noqa: E402
import kittymux_deck  # noqa: E402
import kittymux_float  # noqa: E402
import kittymux_goto as G  # noqa: E402
import kittymux_modal as M  # noqa: E402
import kittymux_palette as P  # noqa: E402
import kittymux_remote as RM  # noqa: E402
import kittymux_rex as R  # noqa: E402
import kittymux_rexattach as RA  # noqa: E402
import kittymux_theme  # noqa: E402
import kittymux_themes as TH  # noqa: E402
import kittymux_ui as U  # noqa: E402

_STATE_DIR = Path(os.environ["KITTYMUX_STATE"]) if os.environ.get("KITTYMUX_STATE") else \
    Path(os.environ.get("XDG_STATE_HOME", str(Path.home() / ".local" / "state"))) / "kittymux"
_STALE_AFTER = 15.0
_TOP = 3                          # before the first draw: where the list would start (the card sets _list_y)


def _C(rgb: int) -> Color:
    return Color(rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255)


def _cells(s: str) -> int:
    return max(0, wcswidth(s))


def _rc(*args: str) -> str:
    p = main.remote_control(list(args), capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ""


def _own_window_id() -> int:
    try:
        return int(os.environ.get("KITTY_WINDOW_ID", "0"))
    except ValueError:
        return 0


_RT = sys.modules.setdefault("_kittymux_palette_rt", type("_R", (), {"origin_args": []})())


def _origin_window_id() -> int:
    return M.origin_window_id(_RT.origin_args, _own_window_id())


def _root() -> Path:
    """The checkout (or install) the modules came from: kittens are exec'd, so anchor on a module that WAS imported."""
    return Path(os.path.realpath(kittymux_deck.__file__)).parent.parent


def collect_tabs() -> tuple:
    """(tabs, sessions, floats) from one `kitty @ ls`."""
    try:
        data = json.loads(_rc("ls"))
    except Exception:
        return [], [], []
    panes = kittymux_agents.load_panes(str(_STATE_DIR / f"panes-{os.getppid()}.json"))
    return (P.tabs_from_ls(data, panes, _origin_window_id(), time.monotonic(), _STALE_AFTER),
            P.sessions_from_ls(data, _origin_window_id()), kittymux_float.floats_from_ls(data))


def collect_activity() -> dict:
    """`kittymux activity --json`: every agent in every kitty and the unread events (View Activity)."""
    try:
        r = subprocess.run([str(_root() / "bin" / "kittymux"), "activity", "--json"], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
        data = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else {}
    except (OSError, ValueError, subprocess.SubprocessError):
        data = {}
    return data if isinstance(data, dict) else {}


ACTIVITY_REFRESH_S = 2.0          # the activity card follows the agents while it is open


def collect_rows() -> list:
    """`kittymux pick --json`: the rows `pick` would show (events, closed conversations, new agents), computed by the one place that knows how."""
    try:
        r = subprocess.run([str(_root() / "bin" / "kittymux"), "pick", "--json"], capture_output=True, text=True, timeout=8, stdin=subprocess.DEVNULL)
        rows = json.loads(r.stdout) if r.returncode == 0 and r.stdout.strip() else []
    except (OSError, ValueError, subprocess.SubprocessError):
        rows = []
    return rows if isinstance(rows, list) else []


class Palette(Handler):
    mouse_tracking = MouseTracking.full                 # hover moves the pick, a left click does it

    def __init__(self, rex_detail=None):
        super().__init__()
        self.rex_detail = rex_detail
        self.rex_feed = None
        self.rex_hosts = ()
        self.cur = P.Cursor()
        self._navigated = False
        self.tabs: list = []
        self.sessions: list = []
        self.floats: list = []
        self.rows: list = []
        self.items: list = []
        self.shown: list = []
        self.hits: list = []
        self.scroll = 0
        self.result = ""
        self._alive = True
        self.activity = "--activity" in _RT.origin_args          # Rex's View Activity: the same card, listing every agent
        self.themes_mode = "--themes" in _RT.origin_args         # Rex's Theme Picker: the same card, listing themes with swatches
        self.goto_mode = "--goto" in _RT.origin_args             # Rex's Go to Directory: browse folders, cd origin pane
        self.forwards_mode = "--forwards" in _RT.origin_args     # Rex's Port Forwards: list and close active Rex tunnels
        self.by = "priority"
        self.polarity = "all"
        self.act_data: dict = {}
        self.themes_list: list = []
        self.theme_active: str = ""
        self.goto_listing: G.DirListing | None = None
        self.goto_recent: list[str] = []
        self.forwards_list: list = []
        self.forwards_err: str = ""
        self._loading = 1 if (rex_detail or self.activity or self.themes_mode or self.goto_mode or self.forwards_mode) else 2

    def initialize(self) -> None:
        try:
            kind = ("activity" if self.activity else "themes" if self.themes_mode else
                    "goto" if self.goto_mode else "forwards" if self.forwards_mode else "palette")
            _rc(*M.marker_argv(kind))
            if kind != "palette":
                _rc("set-window-title", f"kittymux-{kind}")
        except Exception:
            pass
        self.pal = kittymux_theme.from_colors(kittymux_theme.parse_kitty_colors(_rc("get-colors", "--configured")))
        self.kit = U.Kit(self.pal, cells=_cells)
        self._rebuild()

        def fetch(fn, apply) -> None:
            data = fn()
            try:
                self.asyncio_loop.call_soon_threadsafe(apply, data)
            except Exception:
                pass
        if self.rex_detail:
            self.items = P.rex_details("", None, "Loading session…")
            self._rebuild()
            threading.Thread(target=fetch, args=(self._read_rex_detail, self._got_rex_detail), daemon=True).start()
        elif self.activity:
            self._loading = 1
            self._fetch_activity()
        elif self.themes_mode:
            self._loading = 1
            threading.Thread(target=fetch, args=(lambda: (TH.discover(), TH.current_name(str(_STATE_DIR))), self._got_themes), daemon=True).start()
        elif self.goto_mode:
            self._loading = 1
            threading.Thread(target=fetch, args=(self._read_goto_initial, self._got_goto), daemon=True).start()
        elif self.forwards_mode:
            self._loading = 1
            threading.Thread(target=fetch, args=(self._read_forwards, self._got_forwards), daemon=True).start()
        else:
            threading.Thread(target=fetch, args=(collect_tabs, self._got_tabs), daemon=True).start()
            threading.Thread(target=fetch, args=(collect_rows, self._got_rows), daemon=True).start()
            self.rex_feed = R.Feed(self._post_rex)
        self.draw_screen()

    def _fetch_activity(self) -> None:
        def work() -> None:
            data = collect_activity()
            try:
                self.asyncio_loop.call_soon_threadsafe(self._got_activity, data)
            except Exception:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _got_activity(self, data) -> None:
        if not self._alive:
            return
        self.act_data, self._loading = data, 0
        picked = self.shown[self.cur.index]["action"] if 0 <= self.cur.index < len(self.shown) else None
        self._rebuild()
        if picked is not None:                     # a refresh keeps the pick on the same agent when it moved between groups
            self.cur.index = next((i for i, it in enumerate(self.shown) if it["action"] == picked), self.cur.index)
            self.draw_screen()
        try:
            self.asyncio_loop.call_later(ACTIVITY_REFRESH_S, self._fetch_activity)
        except Exception:
            pass

    def finalize(self) -> None:
        self._alive = False
        if self.rex_feed is not None:
            self.rex_feed.close()

    def _read_rex_detail(self):
        host, sid = self.rex_detail
        if host == "unavailable":
            return P.rex_details("", None, "Unable to create the Rex session")
        client = R.Client.discover()
        client = client.for_host(host) if client else None
        view = client.view(sid) if client else None
        return P.rex_details("Rex session", view)

    def _got_rex_detail(self, items) -> None:
        if self._alive:
            self.items, self._loading = items, 0
            self._rebuild()

    def _post_rex(self) -> None:
        try:
            self.asyncio_loop.call_soon_threadsafe(self._got_rex)
        except RuntimeError:
            pass

    def _got_rex(self) -> None:
        if self._alive and self.rex_feed is not None:
            hosts = self.rex_feed.hosts()
            if hosts != self.rex_hosts:
                self.rex_hosts = hosts
                self._rebuild()

    def _got_tabs(self, got) -> None:
        if self._alive:
            (self.tabs, self.sessions, self.floats), self._loading = got, self._loading - 1
            self._rebuild()

    def _got_rows(self, rows) -> None:
        if self._alive:
            self.rows, self._loading = rows, self._loading - 1
            self._rebuild()

    def _got_themes(self, got) -> None:
        if self._alive:
            (self.themes_list, self.theme_active), self._loading = got, 0
            self._rebuild()

    def _read_goto_initial(self) -> tuple:
        origin = _origin_window_id()
        cwd = os.getcwd()
        recent: list[str] = []
        try:
            data = json.loads(_rc("ls"))
            for ow in data if isinstance(data, list) else []:
                for tab in ow.get("tabs", []) if isinstance(ow, dict) else []:
                    for win in tab.get("windows", []) if isinstance(tab, dict) else []:
                        wcwd = win.get("cwd") if isinstance(win, dict) else None
                        if isinstance(wcwd, str) and wcwd.startswith("/"):
                            if win.get("id") == origin:
                                cwd = wcwd
                            elif wcwd not in recent:
                                recent.append(wcwd)
        except Exception:
            pass
        return G.list_local(cwd), recent[:8]

    def _got_goto(self, got) -> None:
        if self._alive:
            (self.goto_listing, self.goto_recent), self._loading = got, 0
            self._rebuild()

    def _goto_browse(self, path: str) -> None:
        self.goto_listing = G.list_local(path)
        self.cur.clear()
        self.cur.index, self.scroll = 0, 0
        self._rebuild()

    def _read_forwards(self) -> tuple:
        client = R.Client.discover()
        if client is None:
            return [], "No running Rex server found"
        out = []
        for host_id, ep in [("local", client.endpoint)]:
            try:
                out.extend(RM.discover_forwards(RA.Endpoint.parse(ep), host=host_id))
            except Exception as err:
                return [], str(err)
        return out, ""

    def _got_forwards(self, got) -> None:
        if self._alive:
            (self.forwards_list, self.forwards_err), self._loading = got, 0
            self._rebuild()

    def _rebuild(self) -> None:
        selected = self.shown[self.cur.index] if self.cur.index < len(self.shown) else {}
        if self.activity:
            d = self.act_data
            self.items = A.items(d.get("windows"), d.get("events"), time.time(), by=self.by)
        elif self.themes_mode:
            self.items = TH.items(self.themes_list, active=self.theme_active, polarity=self.polarity)
        elif self.goto_mode:
            self.items = G.items(self.goto_listing, recent=self.goto_recent) if self.goto_listing else []
        elif self.forwards_mode:
            self.items = RM.forward_items(self.forwards_list, error=self.forwards_err)
        elif not self.rex_detail:
            self.items = P.build(self.tabs, self.rows, self.sessions, self.rex_hosts, floats=self.floats)
        self.shown = P.filter_items(self.items, self.cur.query)
        action = selected.get("action")
        if self._navigated and action:
            self.cur.index = next((i for i, item in enumerate(self.shown) if item["action"] == action), self.cur.index)
        self.cur.count = len(self.shown)
        self.cur.index = min(self.cur.index, max(0, len(self.shown) - 1))
        self.draw_screen()

    # ---- drawing ------------------------------------------------------------
    def _ansi(self, line) -> str:
        return "".join(styled(s.text, fg=_C(s.fg) if s.fg is not None else None, bg=_C(s.bg) if s.bg is not None else None, bold=s.bold, dim=s.dim) for s in line)

    def _card(self):
        """(x, y, width, height, full, list_rows) of the card for what matches now (kittymux_modal.palette_rect)."""
        cols, rows_h = self.screen_size.cols, self.screen_size.rows
        want = P.list_lines(self.items, self.cur.query, gap=True) or 1
        room = M.palette_list_room(cols, rows_h)
        x, y, w, h = M.palette_rect(cols, rows_h, min(want, room))
        full = (w, h) == (cols, rows_h)
        return x, y, w, h, full, (h - 3) if full else (h - M.PALETTE_CHROME_ROWS)

    def _rim(self) -> int:
        p = self.pal
        return kittymux_theme.blend(p.text, p.bar, 0.16)          # the Usage card's rim: a faint line inside the card's fill

    @Handler.atomic_update
    def draw_screen(self) -> None:
        """Rex's command palette as a card: the search on top, the matches in sections under a rule, the keys in the bottom border.
        It floats high over the pane you were in (its own background around it) and is only as tall as what it lists."""
        cols, rows_h = self.screen_size.cols, self.screen_size.rows
        p, kit, w = self.pal, self.kit, self.write
        x0, y0, width, height, full, list_rows = self._card()
        self._geom = (x0, y0, width, height, full)
        inner = width if full else width - 2
        w(set_cursor_visible(False))
        back = self._ansi(kit.blank(cols, p.bar if full else p.bg))
        for y in range(rows_h):
            w(set_cursor_position(0, y) + back)
        rim = self._rim()
        side = self._ansi([U.S("│", rim, p.bar)]) if not full else ""
        query = self.cur.query
        count = f"{len(self.shown)} " if (query or self._loading <= 0) else "… "
        caret = U.S("▏", kit.ink(p.accent, p.bar), p.bar)         # where you type: before the placeholder, after what you typed
        placeholder = ("filter activity" if self.activity else
                       "filter themes" if self.themes_mode else
                       (f"go to {G.display_path(self.goto_listing.path, self.goto_listing.home)}" if self.goto_mode and self.goto_listing else "go to directory") if self.goto_mode else
                       "filter port forwards" if self.forwards_mode else
                       "search tabs, agents and actions")
        field = [U.S("  ⌕  ", kit.ink(p.accent, p.bar), p.bar, bold=True)] + (
            [U.S(query, kit.ink(p.text, p.bar), p.bar, bold=True), caret] if query else
            [caret, U.S(placeholder, kit.ink(p.faint, p.bar, 3.0), p.bar)])
        if self.rex_detail:
            field = [U.S("  Rex session", kit.ink(p.text, p.bar), p.bar, bold=True)]
        elif self.activity and not query:
            count = (A.summary(self.items) if self._loading <= 0 else "…") + "  "
        elif self.themes_mode and not query:
            count = (f"{len(self.shown)} {self.polarity}" if self._loading <= 0 else "…") + "  "
        elif not self.activity and not self.themes_mode and not self.goto_mode and not self.forwards_mode and not query and any(host.id == "local" for host in self.rex_hosts):
            field = field[:-1] + [U.S("Filter or create", kit.ink(p.faint, p.bar, 3.0), p.bar)]
        right = ([U.S("⊗  ", kit.ink(p.muted, p.bar), p.bar)] if query else [U.S(count, kit.ink(p.faint, p.bar, 3.0), p.bar)])
        self._search_y, self._clear_x = None, None
        top = y0
        if not full:
            w(set_cursor_position(x0, top) + self._ansi([U.S("╭" + "─" * inner + "╮", rim, p.bar)]))
            top += 1
        w(set_cursor_position(x0, top) + side + self._ansi(self._row(field, right, inner, p.bar)) + side)
        self._search_y, self._clear_x = top, (x0 + (0 if full else 1) + inner - 3) if query else None
        rule = "├" + "─" * inner + "┤" if not full else "─" * inner
        w(set_cursor_position(x0, top + 1) + self._ansi([U.S(rule, rim, p.bar)]))
        v = P.view(self.items, query, self.cur.index, self.scroll, inner, list_rows, kit, gap=True)
        self.scroll, self.hits = v.scroll, v.hits
        self._list_y = top + 2
        for y, line in enumerate(v.lines):
            w(set_cursor_position(x0, self._list_y + y) + side + self._ansi(line) + side)
        if not v.count and (query or "").strip():
            w(set_cursor_position(x0, self._list_y) + side + self._ansi(v.preview[0] if v.preview else kit.blank(inner, p.bar)) + side)
        elif self.activity and not self.items and self._loading <= 0:
            note = "  No agent is running in any kitty. ctrl+alt+shift+o starts one."
            w(set_cursor_position(x0, self._list_y) + side + self._ansi(kit.fit_line([U.S(note, kit.ink(p.muted, p.bar), p.bar)], inner, p.bar)) + side)
        next_pol = TH.POLARITIES[(TH.POLARITIES.index(self.polarity) + 1) % len(TH.POLARITIES)]
        hints = (" esc close " if self.rex_detail else
                 f" tab by {'session' if self.by == 'priority' else 'priority'} · esc close · Jump ↩ " if self.activity else
                 f" tab {next_pol} · esc close · Apply ↩ " if self.themes_mode else
                 " →/tab open · ← up · esc close · cd ↩ " if self.goto_mode else
                 " esc close · Close tunnel ↩ " if self.forwards_mode else
                 " ↑↓ choose · esc close · Action ↩ ")
        bottom = self._list_y + list_rows
        if full:
            w(set_cursor_position(x0, bottom) + self._ansi(kit.fit_line([U.S(hints, kit.ink(p.faint, p.bar, 3.0), p.bar)], inner, p.bar)))
        else:
            lead = max(0, inner - 1 - _cells(hints))                      # Rex: the hints sit at the panel's bottom right
            w(set_cursor_position(x0, bottom) + self._ansi([U.S("╰" + "─" * lead, rim, p.bar), U.S(hints, kit.ink(p.faint, p.bar, 3.0), p.bar),
                                                             U.S("─╯", rim, p.bar)]))
        self.flush()

    def _row(self, left, right, width, bg):
        lw, rw = U.line_cells(left, _cells), U.line_cells(right, _cells)
        return self.kit.fit_line(left + [U.S(" " * max(0, width - lw - rw), None, bg)] + right, width, bg)

    # ---- events --------------------------------------------------------------
    def _choose(self, index: int | None = None) -> None:
        i = self.cur.index if index is None else index
        if 0 <= i < len(self.shown) and self.shown[i].get("action"):
            self.result = json.dumps(self.shown[i]["action"])
            self.quit_loop()

    def _typed(self) -> None:
        self._navigated = False
        self.shown = P.filter_items(self.items, self.cur.query)
        self.cur.count = len(self.shown)
        self.scroll = 0
        self.draw_screen()

    def _shortcut(self, key: str) -> bool:
        item = P.shortcut_item(self.shown, self.cur.query, key)
        if item is None:
            return False
        self._choose(self.shown.index(item))
        return True

    def on_text(self, text: str, in_bracketed_paste: bool = False) -> None:
        if not in_bracketed_paste and self._shortcut(text):
            return
        if not self.rex_detail and text and text.isprintable():
            self.cur.type(text)
            self._typed()

    def on_key_event(self, key_event, in_bracketed_paste: bool = False) -> None:
        if key_event.type == EventType.RELEASE:
            return
        k = (key_event.key or "").upper()
        mods = key_event.mods or 0
        ctrl = bool(mods & 4)
        if k == "ESCAPE":
            self.quit_loop()
        elif k == "TAB" and self.activity:
            self.by = "session" if self.by == "priority" else "priority"      # Rex: Show Activity by Priority / by Session
            self.cur.index, self.scroll = 0, 0
            self._rebuild()
        elif k == "TAB" and self.themes_mode:
            self.polarity = TH.POLARITIES[(TH.POLARITIES.index(self.polarity) + 1) % len(TH.POLARITIES)]
            self.cur.index, self.scroll = 0, 0
            self._rebuild()
        elif (k in ("TAB", "RIGHT")) and self.goto_mode and 0 <= self.cur.index < len(self.shown):
            bp = self.shown[self.cur.index].get("browse_path")
            if bp:
                self._goto_browse(bp)
        elif k == "LEFT" and self.goto_mode and self.goto_listing:
            self._goto_browse(G.join_child(self.goto_listing.path, ".."))
        elif k == "BACKSPACE" and self.goto_mode and not self.cur.query and self.goto_listing:
            self._goto_browse(G.join_child(self.goto_listing.path, ".."))
        elif k == "ENTER":
            self._choose()
        elif k == "DOWN" or (ctrl and k == "N") or (ctrl and k == "J"):
            self._move(1)
        elif k == "UP" or (ctrl and k == "P") or (ctrl and k == "K"):
            self._move(-1)
        elif k == "PAGE_DOWN":
            self._move(8)
        elif k == "PAGE_UP":
            self._move(-8)
        elif ctrl and k == "U":
            self.cur.clear()
            self._typed()
        elif ctrl and k == "C":
            self.quit_loop()
        elif k == "BACKSPACE":
            self.cur.backspace()
            self._typed()
        elif not ctrl and (key_event.text or (len(key_event.key or "") == 1 and not (mods & ~1))):
            text = key_event.text or key_event.key
            self.on_text(text, in_bracketed_paste or bool(mods))

    def _move(self, delta: int) -> None:
        self._navigated = True
        self.cur.move(delta)
        self.draw_screen()

    def _row_at(self, mouse_event) -> int:
        x0, _y0, width, _h, _full = getattr(self, "_geom", (0, 0, self.screen_size.cols, 0, True))
        y = mouse_event.cell_y - getattr(self, "_list_y", _TOP)
        if mouse_event.cell_x < x0 or mouse_event.cell_x >= x0 + width:
            return -1
        return next((i for hy, i in self.hits if hy == y), -1)

    def _outside(self, mouse_event) -> bool:
        x0, y0, width, height, full = getattr(self, "_geom", (0, 0, 0, 0, True))
        return not full and not (x0 <= mouse_event.cell_x < x0 + width and y0 <= mouse_event.cell_y < y0 + height)

    def on_mouse_move(self, mouse_event) -> None:
        i = self._row_at(mouse_event)
        if i >= 0 and i != self.cur.index:
            self._navigated = True
            self.cur.index = i
            self.draw_screen()

    def on_click(self, mouse_event) -> None:
        if mouse_event.buttons & MouseButton.LEFT:       # a right or middle click does nothing
            if self._outside(mouse_event):
                self.quit_loop()                         # a click beside the card dismisses it, like Esc
                return
            cx = getattr(self, "_clear_x", None)
            if cx is not None and mouse_event.cell_y == self._search_y and cx <= mouse_event.cell_x <= cx + 1:
                self.cur.clear()                         # the ⊗ in the search field empties it
                self._typed()
                return
            i = self._row_at(mouse_event)
            if i >= 0:
                self._choose(i)

    def on_resize(self, new_size) -> None:
        self.screen_size = new_size
        self.draw_screen()


@kitten_ui(allow_remote_control=True)
def main(args: list[str]) -> str:
    _RT.origin_args = list(args)
    detail = None
    if "--rex-detail" in args:
        host, sid = (args[args.index("--rex-detail") + 1:] + ["", ""])[:2]
        if host == "unavailable" or (R.valid_host_id(host) and R.valid_session_id(sid)):
            detail = (host, sid)
    ui = Palette(detail)
    Loop().loop(ui)
    return ui.result


@result_handler()
def handle_result(args: list[str], answer: str, target_window_id: int, boss: BossType) -> None:
    """Runs in kitty after the overlay is gone. `kittymux act` re-validates the action; it is started FROM kitty (a background process whose parent is kitty), which is how
    the CLI knows which kitty it belongs to, and with the window the palette was open over, which `join` needs."""
    try:
        action = json.loads(answer) if answer else None
    except ValueError:
        action = None
    if not isinstance(action, dict):
        return
    origin = M.origin_window_id(args, target_window_id)
    cmd = [str(Path(os.path.realpath(kittymux_deck.__file__)).parent.parent / "bin" / "kittymux"), "act", json.dumps(action)]
    cwd = None
    try:                                                     # the action runs where you were: New session opens in that pane's folder
        w = boss.window_id_map.get(origin)
        cwd = (w.child.current_cwd or w.child.cwd) if w is not None else None
    except Exception:
        cwd = None
    try:
        if cwd and os.path.isdir(cwd):
            boss.run_background_process(cmd, cwd=cwd, env={"KITTY_WINDOW_ID": str(origin)})
        else:
            boss.run_background_process(cmd, env={"KITTY_WINDOW_ID": str(origin)})
    except Exception:
        import traceback
        traceback.print_exc()
