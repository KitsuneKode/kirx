# Search, page navigation and script questions share one card. modal-kit.py supplies the origin and colours.
# A chosen action goes to kirx act after the overlay closes. A script answer goes only to its waiting caller.
import atexit, dataclasses, json, os, subprocess, sys, threading, time
from base64 import b85encode, standard_b64encode
from pathlib import Path

_FC_WARM = None
if "--above" in sys.argv and "--origin" in sys.argv and sys.platform.startswith("linux"):
    def _warm_fc():
        try:
            __import__("ctypes").CDLL("libfontconfig.so.1").FcInit()
        except OSError:
            pass
    _FC_WARM = threading.Thread(target=_warm_fc, daemon=True)
    _FC_WARM.start()

from kittens.tui.handler import Handler, kitten_ui, result_handler
from kittens.tui.loop import Loop, MouseButton
from kittens.tui.operations import MouseTracking, set_cursor_position, set_cursor_visible, styled
from kitty.fast_data_types import wcswidth
from kitty.key_encoding import EventType
from kitty.rgb import Color
from kitty.typing_compat import BossType

_CONFIG_DIR = os.environ.get("KITTY_CONFIG_DIRECTORY", str(Path.home() / ".config" / "kitty"))
_DIRS = [d for d in (os.path.dirname(os.path.realpath(sys.argv[0])) if sys.argv and sys.argv[0] else "", _CONFIG_DIR) if d]
sys.path[:0] = _DIRS
import kittymux_modal as M  # noqa: E402

_DIRS.insert(0, os.path.dirname(os.path.realpath(M.__file__)))        # the pages load their modules later, wherever kitty found this one

_BEHIND, _COLD_LS = "", ""
if "--origin" in sys.argv and sys.stdin is not None and not sys.stdin.isatty():      # the kitten's own process, not kitty reading handle_result
    if "--above" in sys.argv:
        _COLD_LS = sys.stdin.read()
    else:
        # The pane the card lies over (type_of_input) goes back on screen before anything slow loads, so opening the card never blanks it.
        _BEHIND = M.dimmed(sys.stdin.read())
        sys.stdout.write("\x1b[?1049h\x1b[?25l\x1b[H" + _BEHIND)
        sys.stdout.flush()
import kittymux_agents  # noqa: E402
import kittymux_palette as P  # noqa: E402
import kittymux_redraw  # noqa: E402
import kittymux_switches as SW  # noqa: E402
import kittymux_theme as T  # noqa: E402

_LAZY = {"A": "kittymux_activity", "AC": "kittymux_answercard", "G": "kittymux_goto", "PG": "kittymux_pages",
         "R": "kittymux_rex", "U": "kittymux_ui", "kittymux_files": "kittymux_files", "kittymux_float": "kittymux_float",
         "kittymux_custom": "kittymux_custom", "kittymux_inbox": "kittymux_inbox", "kittymux_keymap": "kittymux_keymap",
         "kittymux_request": "kittymux_request"}
_AC_PAGES = ("request", "answers", "reply")
_PALETTE_PAGE = type("_P", (), {"title": "", "hint": "Search tabs, agents and actions", "keys": "", "empty": "Nothing here."})()


def __getattr__(name: str):
    if name in _LAZY:
        mod = __import__(_LAZY[name])
        globals().setdefault(name, mod)
        return mod
    raise AttributeError(name)


def _mod(name: str):
    return globals().get(name) or __getattr__(name)

_STATE_DIR = SW.state_dir()
_ROOT = Path(os.path.realpath(M.__file__)).parent.parent      # a kitten is exec'd, so anchor on a module that was imported
_STALE_AFTER = 15.0
ACTIVITY_REFRESH_S = 2.0          # the page follows the agents while it is open
USAGE_FRESH_S = 60.0
USAGE_WAIT_S = 45.0
OTHERS_S = 1.5                    # all other kitties together: the palette stays hidden until they answer, so a stuck one may not hold it
NOTE_S = 4.0
READY_S = float(os.environ.get("KITTYMUX_READY_S") or 1)   # a page still reading after this shows what it has: a slow list must not look like a dead key
SINGLE_PANE_SLACK = 72            # max padding difference (device px) between a single-pane host and central area
PALETTE_FOOT_LEFT = "↑↓ Move"
PALETTE_FOOT_RIGHT = "Enter Open  Esc Close"
PROJECT_FOOT_RIGHT = "Enter Open  Backspace Back  Esc Close"
COMPACT_PAGES = ("forwards", "palette", "projects", "project", "folders", "pick")
STEADY_PAGES = (*_AC_PAGES, "tab", "forwards", "project")      # a row may approve, close or end something: hovering never moves what Enter does


def _C(rgb: int) -> Color:
    return Color(rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255)


def _cells(s: str) -> int:
    return max(0, wcswidth(s))


def _rc(*args: str, timeout: float | None = None) -> str:
    p = main.remote_control(list(args), capture_output=True, text=True, timeout=timeout)
    return p.stdout if p.returncode == 0 else ""


_RT = sys.modules.setdefault("_kittymux_palette_rt", type("_R", (), {"args": []})())


def _origin() -> int:
    wid = os.environ.get("KITTY_WINDOW_ID", "0")
    return M.origin_window_id(_RT.args, int(wid) if wid.isdigit() else 0)


def _cli(*args: str, timeout: float = 8) -> tuple:
    """(exit code, standard output) of one `kirx` command."""
    try:
        r = subprocess.run([str(_ROOT / "bin" / "kittymux"), *args], capture_output=True, text=True, timeout=timeout, stdin=subprocess.DEVNULL)
        return r.returncode, r.stdout
    except (OSError, subprocess.SubprocessError):
        return 1, ""


def _json(text: str, kind):
    try:
        out = json.loads(text)
    except ValueError:
        return kind()
    return out if isinstance(out, kind) else kind()


def _read_font_size(cfg_dir: str) -> float | None:
    return M.read_font_size(cfg_dir)


def _window_placement(pane_w: int) -> tuple[int, int, float | None]:
    return M.window_placement(_STATE_DIR, os.getppid(), pane_w, SINGLE_PANE_SLACK)


# ── what each page reads (off the UI thread) ──────────────────────────────────
def read_rows(data: list) -> list:
    """Share the picker's inputs and row builder. Only other kitties need another ls."""
    import kittymux_pick as pick
    import kittymux_sockets as sockets
    now = time.time()
    deadline = time.monotonic() + OTHERS_S

    def listing(sock):
        if sockets.socket_pid(sock) == os.getppid():
            return data
        remaining = deadline - time.monotonic()
        if remaining <= 0:
            return []
        try:
            result = subprocess.run(["kitty", "@", "--to", sock, "ls"], capture_output=True, text=True,
                                    stdin=subprocess.DEVNULL, timeout=remaining)
            return _json(result.stdout, list) if result.returncode == 0 else []
        except (OSError, subprocess.SubprocessError):
            return []

    sources = sockets.discover(sockets.directories())
    inputs = pick.collect(_STATE_DIR, now, sources, listing)
    return pick.rows(_STATE_DIR, _ROOT, now, inputs, pick.focus_cwd(data))


def _has_fast_ls() -> bool:
    return bool(_COLD_LS) or getattr(getattr(main, "remote_control", None), "_kirx_cached_ls", False)


def read_palette() -> tuple:
    # Search has no partial frame on a timer. A failed listing must still
    # finish the read so the other actions remain reachable.
    global _COLD_LS
    if _COLD_LS:
        raw, _COLD_LS = _COLD_LS, ""
        data = _json(raw, list)
    else:
        try:
            data = _json(_rc("ls", timeout=6), list)
        except (OSError, subprocess.SubprocessError):
            data = []
    panes = kittymux_agents.load_panes(os.path.join(_STATE_DIR, f"panes-{os.getppid()}.json"))
    import kittymux_left
    import kittymux_projectcard
    import kittymux_undo
    origin = _origin()
    # Loading the Rex attach client is unnecessary for a local shell.
    pane = next((w for o in data for t in o.get("tabs", []) for w in t.get("windows", []) if w.get("id") == origin), {})
    variables = pane.get("user_vars") or {}
    attached = bool(variables.get("kittymux_rex_session") and variables.get("kittymux_rex_block"))
    try:
        rows = read_rows(data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        rows = []  # a broken picker cache must not disable tabs and actions
    tabs = P.tabs_from_ls(data, panes, origin, time.monotonic(), _STALE_AFTER, os.getppid())
    import kittymux_away
    try:
        away = kittymux_away.for_palette(_STATE_DIR, tabs, os.getppid(), time.time(), data)
    except (OSError, ValueError, KeyError, TypeError, AttributeError):
        away = None  # a broken inbox must not hide the palette
    return (tabs, P.sessions_from_ls(data, origin), _mod("kittymux_float").floats_from_ls(data), attached, kittymux_undo.items(_STATE_DIR, os.getppid()) + kittymux_projectcard.context_rows(data, pane, _STATE_DIR) + kittymux_left.items(_STATE_DIR) + kittymux_left.offer(_STATE_DIR), rows, away)


def read_activity(last=None) -> tuple:
    return _mod("A").read(lambda: _json(_cli("activity", "--json")[1], dict), _STATE_DIR, os.getppid(), _origin(), last)


def read_usage() -> dict:
    import kittymux_usagebridge
    return kittymux_usagebridge.shared(_STATE_DIR, _mod("kittymux_files").read_json(os.path.join(_STATE_DIR, "agent-usage.json"), {}))


def read_themes() -> tuple:
    import kittymux_themes
    return kittymux_themes.discover(), kittymux_themes.current_name(_STATE_DIR)


def read_keys() -> list:
    import kittymux_keysheet
    return kittymux_keysheet.sections_for(_CONFIG_DIR, kittymux_keysheet.load_yours(_CONFIG_DIR))


def read_goto() -> tuple:
    cwd, recent = M.goto_recent(_json(_rc("ls"), list), _origin(), os.getcwd())
    return _mod("G").list_local(cwd), recent


def read_forwards() -> tuple:
    import kittymux_ports
    active = _json(_rc("kitten", str(_ROOT / "python/modal-kit.py"), "--listeners"), list)      # what kitty forwards at this moment
    return kittymux_ports.forwards(_json(_rc("ls"), list), _origin(), active)


def read_running() -> list:
    import kittymux_left
    return kittymux_left.page(_STATE_DIR, lambda: _json(_rc("ls"), list), str(_origin()))


READ = {"running": read_running, "themes": read_themes, "keys": read_keys, "goto": read_goto, "forwards": read_forwards}


def read_tab(ident: str) -> dict:
    import kittymux_tabactions
    return kittymux_tabactions.tab_data(_json(_rc("ls"), list), ident, _STATE_DIR, _origin())


def read_session(host: str, sid: str) -> list:
    if host == "unavailable":
        return P.rex_details("", None, "Could not create the Rex session", host=host)
    client = _mod("R").Client.discover()
    client = client.for_host(host) if client else None
    return P.rex_details("Rex session", client.view(sid) if client else None, host=host)


def _pixels(size) -> bool:
    """Whether the card is a picture: the same switch as the sidebar, a pane that says how big its cells are, and a painter."""
    if os.environ.get("KITTYMUX_NO_PIXELS") == "1" or not SW.enabled("pxbar", _STATE_DIR) or min(size.width, size.height, size.cell_width, size.cell_height) <= 0:
        return False
    if _FC_WARM is not None:
        _FC_WARM.join(timeout=2.0)
    try:
        import kittymux_cardpx  # noqa: F401
    except (ImportError, ValueError):
        return False
    return True


class Palette(kittymux_redraw.Redraws, Handler):
    mouse_tracking = MouseTracking.full                 # hover moves the pick, a left click does it
    root = _ROOT
    heading, behind = "", _BEHIND                       # a question above the field, the pane under it (kittymux_question)

    def __init__(self, page: str, arg=None):
        super().__init__()
        self.page, self.arg = page, arg
        self.viewport = _json(M.word_after(_RT.args, "--above"), list)
        if self.viewport:
            self.use_alternate_screen = False
        self.last_pointer = None
        self.hot = self.pressed = None
        self.placement = 0
        self.fixed_top = None
        self.ready_timer, self.follow, self.stale = None, None, False
        self.back: list = []                 # the pages under this one: (page, arg, query, index)
        self.data: dict = {}                 # what each page has read
        self.cur, self.items, self.shown = P.Cursor(), [], []
        self.scroll, self.hits, self.rect = 0, [], (0, 0, 0, 0)          # in device px (picture) or cells (text)
        self.polarity, self.asking, self.note, self.busy = "all", "", "", False
        self.rex_feed, self.moved, self.result, self.alive = None, False, "", True
        self.px, self.res, self.clear, self.kit = False, None, (), None
        self.key_map: dict = {}
        self.font_pt: float | None = None
        self.place: tuple = (0, 0, None)     # _window_placement, read once per drawing: everything in one card uses the same scale
        self.room: tuple = ()                # what the request on screen was wrapped and checked for
        self.visit, self.enter, self.landing = None, False, None     # enter: it is down. landing: the jump that waits until it is up
        self.told = False                    # "Since you last looked" has been on screen and is marked as seen

    # ── reading ───────────────────────────────────────────────────────────────
    def _bg(self, fn, apply) -> None:
        def work():
            data = fn()
            try:
                self.asyncio_loop.call_soon_threadsafe(lambda: self.alive and apply(data))
            except RuntimeError:
                pass
        threading.Thread(target=work, daemon=True).start()

    def _read(self, key: str, fn, then=None) -> None:
        def got(data):
            self.data[key] = data
            self._rebuild()
            if then is not None:
                then()
        self._bg(fn, got)

    def initialize(self) -> None:
        colors = _json(M.word_after(_RT.args, "--colors"), dict) or T.parse_kitty_colors(_rc("get-colors", "--configured"))
        self.pal = T.from_colors(colors)
        self.px = _pixels(self.screen_size)
        self.key_map = M.cached_action_keys(_CONFIG_DIR, str(_ROOT / "kittymux-keys.conf.tpl"))
        raw_pt = M.word_after(_RT.args, "--font-pt")
        try:
            self.font_pt = float(raw_pt) if raw_pt and float(raw_pt) > 0 else _read_font_size(_CONFIG_DIR)
        except ValueError:
            self.font_pt = _read_font_size(_CONFIG_DIR)
        self.write(set_cursor_visible(False) + "\x1b[H" + (_BEHIND or "\x1b[J"))      # J: keys pressed before the reader ran were printed
        self._open(self.page, self.arg)

    def _start_rex(self) -> None:
        if self.rex_feed is None and self.alive and (os.environ.get("KITTYMUX_REX") != "0" or "R" in globals()):
            self.rex_feed = _mod("R").Feed(self._rex_moved)

    def _start_palette(self) -> None:
        if not (isinstance(self.data, dict) and "palette" in self.data):
            if isinstance(self.data, dict) and _has_fast_ls() and not M.other_scans(_STATE_DIR, os.getppid()):
                self.data["palette"] = read_palette()
                if getattr(self, "asyncio_loop", None) is not None and (os.environ.get("KITTYMUX_REX") != "0" or "R" in globals()):
                    self.asyncio_loop.call_soon(self._start_rex)
                return
            Palette._start_rex(self)
            self._read("palette", read_palette)
        elif self.rex_feed is None:
            Palette._start_rex(self)

    def _open(self, page: str, arg=None, *, restore=None) -> None:
        if page == "request":
            arg = _mod("kittymux_request").open_request(arg, _STATE_DIR)
        self.page, self.arg, self.asking, self.moved, self.scroll = page, arg, "", False, 0
        self.visit = object()                    # this opening of the page (kittymux_answercard)
        self.hot = self.pressed = None
        # The previous picture stays up during a read. Its click targets
        # must never index into the new page's shorter (or empty) list.
        self.hits = self.clear = ()
        self.cur.clear()
        self.cur.limit = _mod("AC").kittymux_reply.TEXT_MAX if page == "reply" else 200
        if restore:
            self.cur.query, self.cur.index = restore
        self.write(M.marker(page))
        if self.follow is not None:
            self.follow.cancel()
        self._await_rows()
        if page == "palette":
            self._start_palette()
        elif page in ("projects", "project", "folders"):
            import kittymux_projectcard as projects
            projects.read(self, _rc, _origin(), _STATE_DIR)
        elif page == "request":
            _mod("AC").read(self, _STATE_DIR)
        elif page == "activity":
            self._follow()
        elif page == "usage":
            self._read("usage", read_usage, self._collect_usage)
        elif page in READ:
            if page != "keys" or "keys" not in self.data:
                self._read(page, READ[page])
        elif page == "tab":
            self._read("tab", lambda: read_tab(arg))
        elif page == "session":
            self._read("session", lambda: read_session(*arg))
        self._rebuild()
        self.moved = restore is not None         # a list read again can change its order: stay on the same row

    def _cancel_wait(self) -> None:
        if self.ready_timer is not None:
            self.ready_timer.cancel()
            self.ready_timer = None

    def _await_rows(self) -> None:
        self._cancel_wait()
        if not self.viewport or self.page == "palette":
            return

        def show():
            if self.alive and self.ready_timer is timer:
                self.ready_timer = None
                self.draw_screen()

        self.ready_timer = timer = self.asyncio_loop.call_later(READY_S, show)

    def _follow(self) -> None:
        self.follow = self.follow or _mod("A").Follower()
        self.follow.start(lambda again: self._read("activity", lambda: read_activity(self.data.get("activity")), again),
                          lambda fn: self.asyncio_loop.call_later(ACTIVITY_REFRESH_S, fn), lambda: self.alive and self.page == "activity")

    def _collect_usage(self) -> None:
        """Ask the collector for fresh numbers when the last ones are old, and show them when it is done."""
        try:
            old = time.time() - os.stat(os.path.join(_STATE_DIR, "agent-usage.json")).st_mtime > USAGE_FRESH_S
        except OSError:
            old = True
        if old and not self.busy:
            self.busy = True

            def collect():
                try:
                    subprocess.run(["python3", str(_ROOT / "python/kittymux_usagecollect.py"), "--collect-only"], timeout=USAGE_WAIT_S, stdin=subprocess.DEVNULL,
                                   stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, env=dict(os.environ, KITTYMUX_HOME=str(_ROOT)))
                except (OSError, subprocess.SubprocessError):
                    pass
                return read_usage()

            def got(data):
                self.data["usage"], self.busy = data, False
                self._rebuild()
            self._bg(collect, got)

    def _rex_moved(self) -> None:
        try:
            self.asyncio_loop.call_soon_threadsafe(lambda: self.alive and self._rebuild())
        except RuntimeError:
            pass

    def finalize(self) -> None:
        self.alive = False
        self._cancel_wait()
        if self.follow is not None:
            self.follow.cancel()
        if self.rex_feed is not None:
            self.rex_feed.close()
        # A floating reader keeps its last picture until kitty removes the window.
        if self.px and not self.viewport:
            self.write("\x1b_Ga=d,d=A,q=2\x1b\\")

    # ── what the page lists ───────────────────────────────────────────────────
    def _list(self) -> list:
        page, got = self.page, self.data.get(self.page)
        if page == "palette":
            if got is None:
                return []
            tabs, sessions, floats, attached, ports, rows, away = got
            return P.build(tabs, rows, sessions, self.rex_feed.hosts() if self.rex_feed else (),
                           floats=floats, key_map=self.key_map, attached=attached, ports=ports, away=away) + _mod("kittymux_custom").search(self, _STATE_DIR)
        if page in ("projects", "project", "folders"):
            import kittymux_projectcard as projects
            return projects.items(self)
        if page in _AC_PAGES:
            if page == "request":
                self.request_drag = None
            self.room = self._request_room()
            return _mod("AC").items(self)
        if page == "settings":
            return _mod("PG").settings(_STATE_DIR, asking=self.asking)
        if got is None:
            return []
        if page == "activity":
            return _mod("A").items(*got, time.time())
        if page == "usage":
            return _mod("PG").usage(got)
        if page == "keys":
            return _mod("PG").keys(got)
        if page == "tab":
            return _mod("PG").tab(got, _mod("kittymux_custom").items(_STATE_DIR, got["id"]) if got else ())
        if page == "themes":
            import kittymux_themes
            return kittymux_themes.items(got[0], active=got[1], polarity=self.polarity)
        if page == "goto":
            return _mod("G").items(got[0], recent=got[1])
        if page == "forwards":
            import kittymux_ports
            return kittymux_ports.page(got[0], self.cur.query, _origin(), got[1])
        return got

    def _rebuild(self) -> None:
        """Read the page's items again and keep the pick on the same one when it moved."""
        picked = self.shown[self.cur.index]["action"] if self.moved and self.cur.index < len(self.shown) else None
        self._measure()
        self._relist(picked)
        self.draw_screen()

    def _relist(self, picked=None) -> None:
        self.items = self._list()
        self.shown = P.filter_items(self.items, self._search())
        self.cur.count = len(self.shown)
        here = next((i for i, it in enumerate(self.shown) if it["action"] == picked), -1) if picked else -1
        if self.page == "reply":
            self.cur.index = len(self.shown) - 1               # the end of what you type stays in view
        elif self.page in _AC_PAGES and here < 0:               # another request took this one's place: back to the row that only opens its pane
            self.cur.index = next((i for i, it in enumerate(self.shown) if it["action"]), 0)
        elif here >= 0:
            self.cur.index = here
        self.cur.index = max(0, min(self.cur.index, len(self.shown) - 1))

    def _search(self) -> str:
        return "" if self.page == "reply" else self.cur.query  # a reply is not a search

    def _measure(self) -> None:
        if self.viewport:
            self.place = self.viewport[0], 0, self.viewport[2]
        elif self.px:
            self.place = _window_placement(self.screen_size.cols * self.screen_size.cell_width)

    def _scale(self) -> float:
        import kittymux_cardpx as CP
        return CP.scale_for(self.screen_size.cell_height, font_pt=self.font_pt, display_scale=self.place[2])

    # ── drawing ───────────────────────────────────────────────────────────────
    def _bounds(self, card, scale):
        from kittymux_above import position
        from kittymux_cardpx import MARGIN
        if self.fixed_top is None:
            self.fixed_top = position(*self.viewport[:2], card.width, card.height, margin=round(scale * MARGIN))[1]
            if self.page == "request":
                self.room = self._request_room()  # the first drag repaint must not mistake this anchor for a resize
        data = b85encode(json.dumps([card.width, card.height, self.fixed_top]).encode())
        self.write(b"\x1bP@kitty-kitten-result|" + data + b"\x1b\\")

    def _image(self, png: bytes, col: int, row: int, x: int, y: int) -> None:
        data = standard_b64encode(png).decode()
        chunks = [data[i:i + 4096] for i in range(0, len(data), 4096)]
        previous = self.placement
        self.placement = 1 if previous != 1 else 2
        fit = ""
        if self.viewport:
            col = row = x = y = 0
            fit = f",c={self.screen_size.cols},r={self.screen_size.rows}"
        out = [set_cursor_position(col, row)]
        for n, chunk in enumerate(chunks):
            head = f"a=T,N=1,f=100,q=2,C=1,i=1,p={self.placement},z=1,X={x},Y={y}{fit}" if n == 0 else "q=2"
            out.append(f"\x1b_G{head},m={int(n < len(chunks) - 1)};{chunk}\x1b\\")
        if previous:
            out.append(f"\x1b_Ga=d,d=i,i=1,p={previous},q=2;\x1b\\")
        self.write("".join(out))

    @Handler.atomic_update
    def draw_screen(self) -> None:
        # Keep the live panes (or the previous page) until this page has its
        # rows. A temporary "Reading" card would also anchor the list too low.
        if self.page == "palette" and "palette" not in self.data:
            return
        if self.ready_timer is not None and not self.note and self.page not in ("settings", "answers", "reply") and self.page not in self.data:
            return
        self._cancel_wait()
        self.stale = False
        self._measure()
        self._fit_request()                                         # moved to another display: check again what fits
        page = _PALETTE_PAGE if self.page == "palette" and "PG" not in globals() else _mod("PG").PAGES[self.page]
        if self.page == "forwards":
            row = self.shown[self.cur.index] if self.cur.index < len(self.shown) else {}
            hint = "Type a port" if (self.data.get("forwards") or ([], ""))[1] else "Search"
            keys = ("Enter Open    " if row.get("action") else "") + ("Delete Stop    " if row.get("stop") else "")
            page = page._replace(hint=hint, keys=keys + "Esc Close")
        elif self.page == "running":
            page = _mod("PG").running(self.shown[self.cur.index] if self.cur.index < len(self.shown) else {})
        keys = self.note or page.keys
        ready = (self.page in self.data or self.page in ("palette", *_AC_PAGES)) and not (self.page == "usage" and self.busy)
        note = f"Nothing matches “{self.cur.query}”." if self.cur.query else page.empty if ready else "Reading…"
        if self.px and self._draw_px(page, keys, note) is False:      # the painter could not
            self.px = False
            self._fit_request()
        if not self.px:
            if self.viewport:
                self._stop_floating()
            self._draw_cells(page, keys, note)
        self.flush()
        if self.page == "palette" and not self.told and not self.cur.query:      # a search hides news it does not match
            self._tell()

    def _fit_request(self) -> None:
        """Wrap a request again when the room for its lines is not what it was wrapped for."""
        if self.page in _AC_PAGES and self.room and self.room != self._request_room():
            self._relist(self.shown[self.cur.index]["action"] if self.cur.index < len(self.shown) else None)

    def _stop_floating(self) -> None:
        """Kitty shows a floating card where its picture says. There is none, so this is an ordinary overlay from here on (kittymux_above.Layer.text)."""
        self.viewport = None
        self.write("\x1bP@kitty-kitten-result|" + b85encode(b'"text"').decode() + "\x1b\\")

    def _tell(self) -> None:
        """The news is on screen now: note that, so the next palette does not open with it again."""
        self.told = True
        away = self.data["palette"][-1]
        if away is not None and away.seen_ids:
            self._bg(lambda: _mod("kittymux_inbox").mark_away_seen(_STATE_DIR, time.time(), ids=away.seen_ids), lambda _done: None)

    def _title(self, page) -> str:
        if self.page == "project":
            return self.data["projects"][self.arg].facts.project
        return _mod("AC").title(self) if self.page in _AC_PAGES else page.title

    def _pixel_room(self, scale):
        if not self.viewport:
            size = self.screen_size
            return size.cols * size.cell_width, size.rows * size.cell_height
        from kittymux_above import room
        return room(self.viewport, self.page == "tab", scale)

    def _draw_px(self, page, keys, note) -> bool | None:
        import kittymux_cardpx as CP
        cw, ch = self.screen_size.cell_width, self.screen_size.cell_height
        menu = bool(self.viewport and self.page == "tab")
        win_w, pane_x, _display = self.place
        self.res = self.res or CP.dp.Resources()
        is_palette = self.page in COMPACT_PAGES
        project = self.data["projects"][self.arg] if self.page == "project" else None
        scale = self._scale()
        try:
            card = CP.render(self.items, self._search(), self.cur.index, self.scroll, self.pal, *self._pixel_room(scale), scale,
                             title=self._title(page), said=self.note, placeholder="" if menu else page.hint, menu=menu, fixed_top=None if menu else self.fixed_top,
                             keys=keys, note=note, resources=self.res, hot=self.hot, pressed=self.hot if self.pressed == self._held(self.hot) else None,
                             subtitle=project.subtitle if project else "", back=bool(project),
                             palette=is_palette, heading=self.heading, window_w=win_w if is_palette else 0, pane_x=pane_x if is_palette else 0)
        except CP.dp.Error:
            return False
        self.scroll, self.hits, self.clear, self.rect = card.scroll, card.hits, card.clear, (card.x, card.y, card.width, card.height)
        self._image(card.png, card.x // cw, card.y // ch, card.x % cw, card.y % ch)
        if self.viewport:
            self.rect = (0, 0, card.width, card.height)
            self._bounds(card, scale)

    def _ansi(self, line) -> str:
        return "".join(styled(s.text, fg=_C(s.fg) if s.fg is not None else None, bg=_C(s.bg) if s.bg is not None else None, bold=s.bold, dim=s.dim) for s in line)

    def _text_kit(self) -> None:
        U = _mod("U")
        if self.kit is None:
            self.pal = dataclasses.replace(self.pal, bar=T.raised(self.pal))
            self.kit = U.Kit(self.pal, cells=_cells)

    def _draw_cells(self, page, keys, note) -> None:
        self._text_kit()
        U = _mod("U")
        cols, rows, p, kit, w = self.screen_size.cols, self.screen_size.rows, self.pal, self.kit, self.write
        want = P.list_lines(self.items, self._search(), gap=True) or 1
        x0, y0, width, height = M.palette_rect(cols, rows, want)
        room = height - M.PALETTE_CHROME_ROWS
        at = lambda y, line: w(set_cursor_position(x0, y) + self._ansi(line))           # noqa: E731
        w("\x1b[2J\x1b[H" + _BEHIND)                            # the card grows and shrinks with what it lists
        ink = lambda c, low=4.5: kit.ink(c, p.bar, low)                                 # noqa: E731
        query, lead = self._search(), [U.S("  ", None, p.bar)] + ([U.S(self._title(page) + "  ", ink(p.text), p.bar, bold=True)] if page.title else [])
        field = [U.S(query + "▏", ink(p.text), p.bar)] if query else [U.S("▏", ink(p.text), p.bar), U.S(page.hint, ink(p.faint, 3.0), p.bar)] if page.hint else []
        if self.page == "request":
            field = [U.S(self._title(page) + "  ", ink(p.text), p.bar, bold=True), U.S(self.arg.get("project", ""), ink(p.muted), p.bar)]
        if self.page == "project" and not query:
            lead.append(U.S(self._title(page) + "  ", ink(p.text), p.bar, bold=True))
            field = [U.S(self.data["projects"][self.arg].subtitle, ink(p.muted), p.bar)]
        at(y0, kit.fit_line(lead + field, width, p.bar))
        at(y0 + 1, kit.blank(width, p.bar))
        v = P.view(self.items, query, self.cur.index, self.scroll, width, room, kit, gap=True, hot=self.hot)
        lines = v.lines if v.count else [kit.fit_line([U.S("  " + note, ink(p.muted), p.bar)], width, p.bar)] + v.lines[1:]
        for n, line in enumerate(lines):
            at(y0 + 2 + n, line)
        hint = self.hot if isinstance(self.hot, int) and self.hot < len(self.shown) else self.cur.index
        help_ = self.shown[hint].get("help") or "" if hint < len(self.shown) else ""
        at(y0 + 2 + room, kit.blank(width, p.bar))
        if self.page in ("projects", "project") and not keys:
            foot_left = PALETTE_FOOT_LEFT
            foot_right = PROJECT_FOOT_RIGHT if self.page == "project" else PALETTE_FOOT_RIGHT
        elif self.page == "palette" and not keys and not help_:
            foot_left, foot_right = PALETTE_FOOT_LEFT, PALETTE_FOOT_RIGHT
        elif self.page == "forwards" and _cells(keys) + 5 > width:
            foot_left, foot_right = keys.removesuffix("    Esc Close").replace("    ", "  "), ""
        else:
            foot_left, foot_right = (self.note, "") if self.note else (help_, keys)      # what your Enter just did outranks the row's help
        at(y0 + 3 + room, kit.spread([U.S("  " + foot_left, ink(p.muted), p.bar)], [U.S(foot_right + "  ", ink(p.faint, 3.0), p.bar)], width, p.bar))
        self.scroll, self.rect = v.scroll, (x0, y0, width, height)
        self.hits, self.clear = [(2 + y, 3 + y, i) for y, i in v.hits], ()

    def _request_room(self) -> tuple:
        return _mod("AC").room(self)

    def _say(self, text: str) -> None:
        self.note = text
        self.asyncio_loop.call_later(NOTE_S, lambda: self.alive and self.note == text and (setattr(self, "note", ""), self.draw_screen()))
        self.draw_screen()

    # ── doing ─────────────────────────────────────────────────────────────────
    def _push(self, page: str, arg=None) -> None:
        self.back.append((self.page, self.arg, self.cur.query, self.cur.index))
        self._open(page, arg)

    def _pop(self) -> None:
        if self.back:
            page, arg, query, index = self.back.pop()
            self._open(page, arg, restore=(query, index))

    def _choose(self, index: int | None = None) -> None:
        i = self.cur.index if index is None else index
        if self.ready_timer is not None or not (0 <= i < len(self.shown) and self.shown[i].get("action")):
            return                                             # a list nobody has seen yet cannot be picked from
        self.cur.index, action = i, self.shown[i]["action"]
        if self.page in _AC_PAGES and _mod("AC").choose(self, action, _STATE_DIR):
            return
        if action.get("op") == "toggle":
            self._switch(action["id"])
        elif P.page_of(action):
            self._push(P.page_of(action))
        elif action.get("op") == "show-project":
            self._push("project", action["path"])
        elif action.get("op") == "browse-project":
            self._push("folders", os.environ.get("KITTYMUX_PROJECTS") or os.path.expanduser("~"))
        elif action.get("op") == "rex-session":
            self._push("session", (action["host"], action["id"]))
        else:
            self.result = json.dumps(action)
            self.quit_loop()

    def _switch(self, ident: str) -> None:
        sw = SW.get(ident)
        on, where, _what = SW.resolve(ident, _STATE_DIR)
        if where == "env":
            self._say("Set by your environment")
        elif not on and sw.risk != SW.NONE and self.asking != ident:
            self.asking, self.moved = ident, True              # say what it does; a second Enter turns it on
            self._rebuild()
        elif not self.busy:
            self.asking, self.busy, self.moved = "", True, True

            def done(code):
                self.busy = False
                self._rebuild()
                if code:
                    self._say("Could not change it")
            self._bg(lambda: _cli("settings", *SW.step(ident, on))[0], done)

    def _seen(self, everything: bool) -> None:
        rows = self.shown if everything else self.shown[self.cur.index:self.cur.index + 1]
        ids = [str(it["event"]["id"]) for it in rows if it.get("event") and it["event"].get("id")]
        if ids:
            _mod("kittymux_inbox").ack(_STATE_DIR, time.time(), ids=ids, wait=False)
            windows, events = self.data["activity"]
            self.data["activity"] = windows, [e for e in events if e.get("id") not in ids]
            self._rebuild()

    def _go_folder(self, path: str) -> None:
        if self.page == "folders":
            self._open("folders", path)
            return
        self.data["goto"] = _mod("G").list_local(path), self.data["goto"][1]
        self.cur.clear()
        self.scroll, self.moved = 0, False
        self._rebuild()

    # ── events ────────────────────────────────────────────────────────────────
    def _typed(self) -> None:
        self.hot = self.pressed = None
        self.moved, self.scroll, self.asking = False, 0, ""
        self._rebuild()

    def on_text(self, text: str, in_bracketed_paste: bool = False) -> None:
        if self.page == "tab":
            if len(text) == 1 and text.isalpha() and not in_bracketed_paste:
                import kittymux_tabmenu
                self._move(kittymux_tabmenu.jump(self.shown, self.cur.index, text) - self.cur.index)
            return
        item = None if in_bracketed_paste or self.page != "palette" else P.shortcut_item(self.shown, self.cur.query, text)
        if self.page == "reply":
            text = _mod("AC").typed(self, text)
        if item is not None:
            self._choose(self.shown.index(item))
        elif self.page not in ("request", "answers") and text and text.isprintable():
            self.cur.type(text)
            self._typed()

    def on_key_event(self, key_event, in_bracketed_paste: bool = False) -> None:
        k, mods = (key_event.key or "").upper(), key_event.mods or 0
        if key_event.type == EventType.RELEASE:
            if k == "ENTER" and self.landing is not None:
                _mod("AC").let_go(self)
            return
        self.enter = self.enter or k == "ENTER"
        ctrl, shift = bool(mods & 4), bool(mods & 1)
        row = self.shown[self.cur.index] if self.ready_timer is None and self.cur.index < len(self.shown) else {}
        if k == "ESCAPE" or (ctrl and k == "C"):
            self.quit_loop()
        elif k in ("ENTER", "RIGHT") and key_event.type == EventType.REPEAT:
            return                                             # a key held down picks once: what stands there by now may be something else
        elif k == "ENTER":
            _mod("AC").send(self) if self.page == "reply" else self._choose()
        elif k == "TAB" and self.page == "themes":
            order = ("all", "dark", "light")
            self.polarity = order[(order.index(self.polarity) + 1) % len(order)]
            self._typed()
        elif k == "TAB" and (row.get("event") or self.page == "activity" and _mod("AC").about(row)):
            self._push("request", _mod("AC").about(row))
        elif k in ("TAB", "RIGHT") and row.get("browse_path"):
            self._go_folder(row["browse_path"])
        elif k == "RIGHT" and row.get("sub"):
            self._choose()
        elif self.page == "folders" and k == "LEFT":
            self._go_folder(_mod("G").join_child(self.arg, ".."))
        elif self.page == "goto" and self.data.get("goto") and (k == "LEFT" or k == "BACKSPACE" and not self.cur.query and not self.back):
            self._go_folder(_mod("G").join_child(self.data["goto"][0].path, ".."))
        elif k == "DELETE" and row.get("stop"):
            self.result = json.dumps(row["stop"])
            self.quit_loop()
        elif k == "DELETE" and self.page == "activity":
            self._seen(shift)
        elif k == "DOWN" or (ctrl and k in ("N", "J")):
            self._move(1)
        elif k == "UP" or (ctrl and k in ("P", "K")):
            self._move(-1)
        elif k in ("PAGE_DOWN", "PAGE_UP"):
            page = (self.data.get("request") or {}).get("page", 0) + (1 if k == "PAGE_DOWN" else -1)
            turn = next((i for i, item in enumerate(self.shown) if item["action"] == {"op": "review", "page": page}), None)
            if self.page == "request" and turn is not None:
                self._choose(turn)
            else:
                self._move(8 if k == "PAGE_DOWN" else -8)
        elif ctrl and k == "U":
            self.cur.clear()
            self._typed()
        elif k == "LEFT" and not self.cur.query or k == "BACKSPACE" and not self.cur.query:
            self._pop()
        elif k == "BACKSPACE":
            self.cur.backspace()
            self._typed()
        elif not ctrl and (key_event.text or (len(key_event.key or "") == 1 and not (mods & ~1))):
            self.on_text(key_event.text or key_event.key, in_bracketed_paste or bool(mods))

    def _move(self, delta: int) -> None:
        self.hot = self.pressed = None
        self.moved = True
        if self.page == "tab" and self.shown:
            delta = (self.cur.index + delta) % len(self.shown) - self.cur.index
        self.cur.move(delta)
        self._unask()
        self.redraw()

    def _unask(self) -> None:
        if self.asking:                                        # a question left open does not wait for you on another row
            self.asking = ""
            self.items = self._list()
            self.shown = P.filter_items(self.items, self.cur.query)

    def _at(self, ev) -> tuple:
        """(where the pointer is inside the card or None, the row under it or -1)."""
        x, y = (ev.pixel_x, ev.pixel_y) if self.px else (ev.cell_x, ev.cell_y)
        x0, y0, w, h = self.rect
        if not (x0 <= x < x0 + w and y0 <= y < y0 + h):
            return None, -1
        return (x - x0, y - y0), next((i for top, end, i in self.hits if top <= y - y0 < end), -1)

    def _target(self, ev):
        at, i = self._at(ev)
        if at is None:
            return "outside"
        if i >= 0:
            return i
        if self.clear and self.clear[0] <= at[0] < self.clear[1] and (not self.hits or at[1] < self.hits[0][0]):
            return "clear"
        return None

    def _held(self, target) -> tuple | None:
        """What a press holds: the row with its whole action, and on an agent's page the request it stands under."""
        row = self.shown[target:target + 1] if isinstance(target, int) else []
        return None if target is None else (target, self.page, [it["action"] for it in row], _mod("AC").asks(self) if self.page in _AC_PAGES else None)

    def on_mouse_event(self, ev) -> None:
        if self.page == "request" and self.px and _mod("kittymux_request").select(self, ev):
            return
        if ev.type.name == "MOVE":
            self.on_mouse_move(ev)
        elif ev.buttons == MouseButton.LEFT:
            target = self._target(ev)
            if ev.type.name == "PRESS":
                self.hot, self.pressed = target, self._held(target)
                if target not in (None, "outside"):
                    self.draw_screen()
            else:
                pressed, self.pressed = self.pressed, None
                if pressed is not None and pressed == self._held(target):      # the very same thing, not the same place
                    self.stale = target != "outside"
                    self.on_click(ev)
                    if self.stale and not self.result:     # nothing happened: take the pressed look off again
                        self.draw_screen()
                elif pressed is not None:
                    self.draw_screen()

    def on_mouse_move(self, mouse_event) -> None:
        point = mouse_event.pixel_x, mouse_event.pixel_y
        if point == self.last_pointer:
            return
        self.last_pointer, old = point, self.hot
        self.hot = self._target(mouse_event)
        i = self._at(mouse_event)[1]
        if self.page not in STEADY_PAGES and i >= 0 and i != self.cur.index:
            self.moved, self.cur.index = True, i
            self._unask()
            self.redraw()
        elif old != self.hot and (self.page in STEADY_PAGES or self.pressed is not None or "clear" in (old, self.hot)):
            self.redraw()

    def on_click(self, mouse_event) -> None:
        if not mouse_event.buttons & MouseButton.LEFT:         # a right or middle click does nothing
            return
        target = self._target(mouse_event)
        if target == "outside":
            self.quit_loop()
        elif isinstance(target, int):
            self._choose(target)
        elif target == "clear":
            self.cur.clear()
            self._typed()

    def on_kitty_cmd_response(self, response):
        if self.viewport and response.get("page") in M.PAGES:
            page = response["page"]
            self.back.clear()
            self._open(M.ALIAS.get(page, page))
        elif self.viewport and "viewport" in response:
            if self.viewport != response["viewport"]:
                self.fixed_top = None
            self.viewport = response["viewport"]
            self._rebuild()

    def on_resize(self, new_size) -> None:
        self.screen_size = new_size
        if not self.viewport:
            self.write("\x1b[2J\x1b[H" + _BEHIND)
        self._rebuild()


def _leave() -> None:
    """The card's process ends here, once its answer is written: pango's threads still hold fonts, and cairo aborts (a core dump for
    every closed card) when python takes the process apart around them."""
    if getattr(_RT, "left", False):
        sys.stdout.flush()
        sys.stderr.flush()
        os._exit(0)


@kitten_ui(allow_remote_control=True)
def main(args: list[str]) -> str:
    sys.path[:0] = _DIRS                                    # kitty puts the path back once a kitten is loaded; pages import what they need later
    _RT.args = list(args)
    page = M.word_after(args, "--page")
    page = M.ALIAS.get(page, page)
    arg = M.word_after(args, "--tab") if page == "tab" else None
    if "--rex-detail" in args:
        i = args.index("--rex-detail")
        arg = tuple((args[i + 1:i + 3] + ["", ""])[:2])
        R = _mod("R")
        page = "session" if arg[0] == "unavailable" or (R.valid_host_id(arg[0]) and R.valid_session_id(arg[1])) else "palette"
    elif page == "request":
        arg = _mod("A").read_request(_STATE_DIR, M.word_after(args, "--request-pane"))
    atexit.register(_leave)
    if "--dialog" in args:
        import kittymux_question
        kittymux_question.run(Palette, _STATE_DIR, M.word_after(args, "--dialog"))
        _RT.left = True
        return ""
    known = page == "palette" or page in _mod("PG").PAGES
    ui = Palette(page if known and (arg or page not in (*_AC_PAGES, "session", "tab")) else "palette", arg)
    if ui.viewport:
        # Loop restores the tty and the private modes before kitty removes the reader.
        # Echoed input or a block cursor would show through the PNG's clear top-left corner.
        kittymux_redraw.mute_echo()
        sys.stdout.write(set_cursor_visible(False))
        sys.stdout.flush()
    Loop().loop(ui)
    _RT.left = True
    return ui.result


@result_handler(type_of_input="screen-ansi")
def handle_result(args: list[str], answer: str, target_window_id: int, boss: BossType) -> None:
    """Runs in kitty after the overlay is gone, so a focus change is not undone by its closing. `kirx act` validates the action again; it is started
    FROM kitty, which is how the CLI knows which kitty it belongs to, with the window the card was opened from."""
    if not (action := _json(answer, dict) if answer else {}):
        return
    origin = M.origin_window_id(args, target_window_id)
    if (owner := {"port": "kittymux_ports", "kept": "kittymux_kept"}.get(str(action.get("op")).split("-")[0])): __import__(owner).act(boss, action); return
    if action.get("op") == "rex-end":
        from kittymux_rexclient import VAR_BLOCK, VAR_SERVER, VAR_SESSION
        window, keys = boss.window_id_map.get(origin), (VAR_SESSION, VAR_BLOCK, VAR_SERVER)
        target = tuple(window.user_vars.get(k) for k in keys) if window else ()
        if target and all(target[:2]):
            def end(ok, *_):
                if ok and boss.window_id_map.get(origin) is window and tuple(window.user_vars.get(k) for k in keys) == target:
                    boss.run_background_process([str(_ROOT / "bin" / "kittymux"), "rex", "close"],
                                                env={"KITTY_WINDOW_ID": str(origin)})
            from kittymux_ask import Ask
            title, line = "End shell everywhere?", "This stops its program for every viewer."
            boss.confirm(Ask(f"{title} {line}", title, line, "End"), end, window=window, title="End shell", confirm_on_accept=False)
        return
    if action.get("op") == "tab":                            # a right-click's action: done here, in kitty, on that very tab
        import kittymux_tabactions; kittymux_tabactions.run_menu(boss, action, args, origin); return
    if action.get("op") == "kitty":
        if (valid := P.validate_action(action)) is not None:
            import kittymux_tabactions; kittymux_tabactions.picked(boss, boss.window_id_map.get(origin) or boss.active_window, valid["id"])
        return
    if action.get("op") == "undo-close" and P.validate_action(action):
        import kittymux_undo; kittymux_undo.undo(boss, action["id"]); return
    cwd = None
    try:                                                     # the action runs where you were: New session opens in that pane's folder
        w = boss.window_id_map.get(origin)
        cwd = (w.child.current_cwd or w.child.cwd) if w is not None else None
    except Exception:
        pass
    boss.run_background_process([str(_ROOT / "bin" / "kittymux"), "act", json.dumps(action)], env={"KITTY_WINDOW_ID": str(origin)},
                                **({"cwd": cwd} if cwd and os.path.isdir(cwd) else {}))
