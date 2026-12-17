# kittymux sidebar — a cmux-style command deck for kitty.
# Bound as: map ctrl+alt+b kitten <this file>
# Real mouse hover + click via kittens.tui (MouseTracking.full); tab/pane data
# and jumps go through the kitten's fd-based remote-control channel.
#
# Tabs are grouped by session. All colours derive from the live kitty theme
# (kittymux_theme). Data collection (kitty @ ls, git, get-text) runs in a
# worker thread so keys and mouse never wait on a subprocess.

import json
import os
import shutil
import signal
import subprocess
import sys
import threading
import types
import time
from pathlib import Path

from kittens.tui.handler import Handler, kitten_ui, result_handler
from kittens.tui.loop import EventType as MouseEventType, Loop, MouseButton  # noqa: E402
from kittens.tui.operations import MouseTracking, set_cursor_position, set_cursor_visible, styled
from kitty.fast_data_types import wcswidth
from kitty.key_encoding import EventType
from kitty.rgb import Color
from kitty.typing_compat import BossType

# Kittens are exec'd (no __file__): find the shared modules via the config dir
# (the installer links them there) or next to this script if we can tell.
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
import kittymux_agentsview  # noqa: E402
import kittymux_answer  # noqa: E402
import kittymux_features  # noqa: E402
import kittymux_panelfocus  # noqa: E402
import kittymux_panelhit as panelhit  # noqa: E402
import kittymux_helpview  # noqa: E402
import kittymux_deck as deck  # noqa: E402
import kittymux_git  # noqa: E402
import kittymux_theme  # noqa: E402
import kittymux_inbox  # noqa: E402
import kittymux_inboxview  # noqa: E402
import kittymux_rex  # noqa: E402
import kittymux_settingsview  # noqa: E402
import kittymux_switches  # noqa: E402
import kittymux_meters  # noqa: E402
import kittymux_ui  # noqa: E402
import kittymux_usageview  # noqa: E402
import kittymux_usagebridge  # noqa: E402
import kittymux_place  # noqa: E402
import kittymux_titles  # noqa: E402
import kittymux_files  # noqa: E402
import kittymux_progress  # noqa: E402
import kittymux_layout  # noqa: E402
import kittymux_modal as kittymux_modal  # noqa: E402
import kittymux_quiet  # noqa: E402
import kittymux_paneltabs  # noqa: E402
import kittymux_tabsnap  # noqa: E402
import kittymux_target  # noqa: E402
import kittymux_sockets  # noqa: E402

_STATE_DIR = None


def _state_dir() -> Path:
    return _STATE_DIR or Path(kittymux_layout.state_dir())


_ICON_BRANCH = ""
_ICON_FOLDER = ""
_RAIL = "▌"
_STALE_AFTER = 15.0
_PR_TTL = 120.0
_REFRESH_EVERY = 1.5
_HELP_SLOT = 999               # the `?` keycap is not one of a view's buttons: it has its own hover slot
_UNDO_S = 8.0                 # how long `z` can take a dismissal back (the footer says so while it can)

_RT = sys.modules.setdefault("_kittymux_sidebar_rt", types.SimpleNamespace(usage_only=False, settings_only=False, origin_args=[]))


def _usage_overlay() -> bool:
    return bool(getattr(_RT, "usage_only", False))


def _settings_overlay() -> bool:
    return bool(getattr(_RT, "settings_only", False))


def _C(rgb: int) -> Color:
    return Color(rgb >> 16 & 255, rgb >> 8 & 255, rgb & 255)


def _cells(s: str) -> int:
    return max(0, wcswidth(s))


def _find_join_kit() -> str:
    """join-kit.py sits next to the kittymux modules. Kittens are run by path and are exec'd (no __file__; sys.argv[0] is not the script inside a running
    kitten), so anchor on a module that WAS imported: kittymux_deck is linked into the config dir from the checkout, and its real path is that checkout's python/."""
    here = os.path.dirname(os.path.realpath(deck.__file__)) if getattr(deck, "__file__", None) else ""
    own = os.path.dirname(os.path.realpath(sys.argv[0])) if sys.argv and sys.argv[0] else ""
    for d in (here, own, _CONFIG_DIR):
        if d and os.path.exists(os.path.join(d, "join-kit.py")):
            return os.path.join(d, "join-kit.py")
    return os.path.join(here or _CONFIG_DIR, "join-kit.py")


_JOIN_KIT = _find_join_kit()


# Panel mode (bin/mux-panel): the deck lives in its own docked kitty instance and
# talks to a *target* kitty over its socket; it stays open after a jump.
_TARGET = os.environ.get("KITTYMUX_TARGET", "")
_PANEL = os.environ.get("KITTYMUX_PANEL") == "1"
_PANEL_SOCK = os.environ.get("KITTYMUX_PANEL_SOCK", "")       # the panel's own RC socket (for drag-resize)
_PANEL_EDGE = os.environ.get("KITTYMUX_PANEL_EDGE", "left")


def _run_answer(cmd: list, wait: float) -> tuple:
    """Run `kittymux answer` in its own process group, waiting up to `wait` s. (True, line) sent; (False, why) refused or failed,
    nothing typed; (None, why) stopped after it said "sending": the keys may have landed, unconfirmed. A run waited out is killed
    with everything it started, so it can never type after the Inbox has reported it."""
    try:
        proc = subprocess.Popen(cmd, stdin=subprocess.DEVNULL, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True,
                                start_new_session=True)
    except OSError:
        return False, "could not run kirx answer"
    try:
        out, err = proc.communicate(timeout=wait)
    except subprocess.TimeoutExpired:
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except OSError:
            pass
        out, err = proc.communicate()
        if any(line.startswith("sending ") for line in (out or "").splitlines()):
            return None, "sent, unconfirmed: check its pane"
        return False, "answer timed out; nothing was typed"
    text = (err or out or "").strip()
    if proc.returncode == 4:                       # send-text started, then failed or overran: the keys may be in
        return None, "sent, unconfirmed: check its pane"
    return proc.returncode == 0, text.splitlines()[-1] if text else ""


def _rc(*args: str) -> str:
    """Synchronous remote control: over --to $KITTYMUX_TARGET in panel mode, else the
    kitten's own fd channel."""
    if _TARGET:
        try:
            p = subprocess.run(["kitty", "@", "--to", _TARGET, *args],
                               capture_output=True, text=True, timeout=4)
        except Exception:
            return ""
        return p.stdout if p.returncode == 0 else ""
    p = main.remote_control(list(args), capture_output=True, text=True)
    return p.stdout if p.returncode == 0 else ""


def _socket_dirs() -> list:
    override = os.environ.get("KITTYMUX_SOCKET_DIRS")
    if override:
        return [d for d in override.split(":") if d and os.path.isdir(d)]
    dirs = ["/tmp"]
    runtime = os.environ.get("XDG_RUNTIME_DIR")
    if runtime and os.path.isdir(runtime):
        dirs.insert(0, runtime)
    return dirs


def _socket_for_pid(pid: int) -> str:
    for directory in _socket_dirs():
        path = os.path.join(directory, f"mykitty-{int(pid)}")
        if kittymux_sockets.is_owned_socket(path):
            return "unix:" + path
    return ""


def _rc_for_kitty(pid: int, *args: str) -> str:
    """Remote-control the kitty a multi-kitty row belongs to. 0 means the panel's original target/fd path."""
    try:
        target_pid = int(os.environ.get("KITTYMUX_TARGET_PID", "0"))
    except ValueError:
        target_pid = 0
    if not pid or (pid == target_pid and _TARGET):
        return _rc(*args)
    sock = _socket_for_pid(pid)
    if not sock:
        return ""
    try:
        p = subprocess.run(["kitty", "@", "--to", sock, *args], capture_output=True, text=True, timeout=4)
    except Exception:
        return ""
    return p.stdout if p.returncode == 0 else ""


def _panes_state(data: list) -> dict:
    try:
        pid = os.getppid()
        if _TARGET:
            pid = int(os.environ.get("KITTYMUX_TARGET_PID", "0"))
            if pid <= 0 or deck.target_pid(data) != pid:
                return {}
        return kittymux_agents.load_panes(str(_state_dir() / f"panes-{pid}.json"))
    except Exception:
        return {}


def _watched_kitty_pid() -> int:
    """The kitty whose tabs this panel lists (the one `_panes_state` reads): the target in panel mode, else the kitty we run in."""
    try:
        return int(os.environ.get("KITTYMUX_TARGET_PID", "0")) if _TARGET else os.getppid()
    except ValueError:
        return 0


def _short_home(p: str) -> str:
    home = os.path.expanduser("~")
    return "~" + p[len(home):] if p.startswith(home) else p


class PrCache:
    """Open-PR number per (cwd, branch) via `gh`, refreshed in the background so a
    slow network never stalls a snapshot. Disabled with KITTYMUX_PR=0 or no gh."""

    def __init__(self):
        self._cache: dict[tuple[str, str], tuple[float, str]] = {}
        self._inflight: set = set()
        self._lock = threading.Lock()
        self.enabled = os.environ.get("KITTYMUX_PR") != "0" and bool(shutil.which("gh"))

    def get(self, cwd: str, branch: str) -> str:
        if not self.enabled or not cwd or not branch or branch in ("main", "master", "detached"):
            return ""
        key = (cwd, branch)
        now = time.monotonic()
        with self._lock:
            hit = self._cache.get(key)
            stale = hit is None or now - hit[0] > _PR_TTL
            if stale and key not in self._inflight:
                self._inflight.add(key)
                threading.Thread(target=self._fetch, args=(key,), daemon=True).start()
            return hit[1] if hit else ""

    def _fetch(self, key) -> None:
        cwd, branch = key
        pr = ""
        try:
            p = subprocess.run(["gh", "pr", "view", branch, "--json", "number,state", "-q",
                                r'select(.state=="OPEN") | "#\(.number)"'],
                               cwd=cwd, capture_output=True, text=True, timeout=6)
            pr = p.stdout.strip() if p.returncode == 0 else ""
        except Exception:
            pass
        with self._lock:
            self._cache[key] = (time.monotonic(), pr)
            self._inflight.discard(key)
            if len(self._cache) > 200:                       # bounded: drop the oldest half
                for k in sorted(self._cache, key=lambda k: self._cache[k][0])[:100]:
                    del self._cache[k]


def _proc_ppids() -> dict:
    out = {}
    try:
        for name in os.listdir("/proc"):
            if not name.isdigit():
                continue
            try:
                with open(f"/proc/{name}/stat") as f:
                    stat = f.read()
                out[int(name)] = int(stat.rsplit(")", 1)[1].split()[1])
            except Exception:
                continue
    except Exception:
        pass
    return out


def _listeners() -> list:
    try:
        p = subprocess.run(["ss", "-H", "-ltnp"], capture_output=True, text=True, timeout=1.5)
        return deck.parse_ss(p.stdout) if p.returncode == 0 else []
    except Exception:
        return []


_GROUP_FILE = "panel-group"          # "state" = the Agents list grouped by state (`g`); absent = by space


def _group_mode() -> str:
    try:
        return (_state_dir() / _GROUP_FILE).read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def _set_group_mode(by_state: bool) -> None:
    path = _state_dir() / _GROUP_FILE
    try:
        if by_state:
            _state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
            tmp = path.with_name(path.name + ".tmp")
            tmp.write_text("state\n", encoding="utf-8")
            os.chmod(tmp, 0o600)
            os.replace(tmp, path)
        else:
            path.unlink(missing_ok=True)
    except OSError:
        pass


class Snapshot:
    __slots__ = ("rows", "items", "current_session", "source", "query", "open_tabs", "by_state")

    def __init__(self, rows: list, current_session: str, query: str = "", open_tabs=None, by_state: bool = False):
        self.source, self.query, self.open_tabs, self.by_state = rows, query, open_tabs, by_state
        groups = deck.filter_groups(deck.group_rows(rows, current_session), query)   # indexes are assigned BEFORE filtering
        if by_state:
            groups = deck.group_by_state(groups)       # `g`: Needs you → Working → Finished → Idle, across every session
        self.items, self.rows = deck.flatten(groups, current_session, open_tabs, headed=by_state)
        self.current_session = current_session

    def with_query(self, query: str) -> "Snapshot":
        return Snapshot(self.source, self.current_session, query, self.open_tabs, self.by_state)

    def with_open(self, open_tabs) -> "Snapshot":
        return Snapshot(self.source, self.current_session, self.query, None if open_tabs is None else frozenset(open_tabs), self.by_state)

    def with_grouping(self, by_state: bool) -> "Snapshot":
        return self if bool(by_state) == self.by_state else Snapshot(self.source, self.current_session, self.query, self.open_tabs, bool(by_state))


class Collector:
    """Builds a Snapshot from `kitty @ ls`. Runs on a worker thread only."""

    def __init__(self):
        self._pr = PrCache()
        self._tidy = True                           # the `titles` switch, read once per collect
        self._projects: dict = {}                   # cwd → project, filled HERE on the worker; the UI thread only reads it

    def branch(self, cwd: str) -> str:
        gi = kittymux_git.info(cwd)                 # reads .git/HEAD; no subprocess
        return "" if gi is None or gi.branch == "detached" else gi.branch

    def _project(self, cwd: str) -> str:
        """The repo or folder a directory belongs to (what a tab is called when its title says nothing); "~" for home, "" when unknown."""
        if not cwd:
            return ""
        try:
            name = kittymux_place.facts(cwd, kittymux_git.info(cwd), os.path.expanduser("~")).project
        except Exception:
            name = ""
        if len(self._projects) > 512:
            self._projects.clear()
        self._projects[cwd] = name
        return name

    def project_cached(self, cwd: str) -> str:
        """The project the worker last found for `cwd`, without touching the filesystem (the pixel list's grouping is drawn on the
        UI thread: a slow or gone mount must not stall it). "" until the worker has seen that folder."""
        return self._projects.get(cwd, "") if cwd else ""

    def _pane(self, w: dict, active_id: int, panes: dict, now: float) -> deck.PaneData:
        name, tool = kittymux_agents.identify(w)
        agent = kittymux_agents.AGENTS.get(name) if name else None
        if w["id"] == active_id:
            state = kittymux_agents.resolve_status(panes.get(str(w["id"])), agent is not None, now, _STALE_AFTER)
        else:
            state = kittymux_agents.fresh_verdict(panes.get(str(w["id"])), now)
        # a pane row says what RUNS there (an agent, a command, the shell): its tab row already names the repo, and two panes
        # in one repo used to read "website" twice. The window title is the fallback when kitty reports no process.
        title = kittymux_agents.running_label(w)
        if not title:
            title = (w.get("title") or "").strip() or _short_home(w.get("cwd", ""))
            if self._tidy:
                title = kittymux_titles.tidy(title, name, self._project(w.get("cwd", ""))).text or title
        return deck.PaneData(win_id=w["id"], glyph=agent.glyph if agent else kittymux_agents.TOOLS.get(tool, ""),
                             agent=name or "", tool=bool(tool and not agent), state=state,
                             title=kittymux_agents.strip_title_prefix(title), active=w["id"] == active_id, cwd=w.get("cwd", ""))

    def _collect_tabsjson(self) -> Snapshot | None:
        """The docked panel's multi-kitty list: the shared tabs.json, filtered to live non-panel kitties.

        None means there is no usable document yet and the collector may use its old single-target fallback. An empty
        document is a real empty list, not an error.
        """
        try:
            self._tidy = kittymux_features.enabled("titles", str(_state_dir()))
        except Exception:
            self._tidy = True
        try:
            doc = kittymux_tabsnap._load(kittymux_tabsnap.path_for(str(_state_dir())))
            if doc is None:
                return None
            rows, current = kittymux_paneltabs.rows_from_document(
                doc, own_pid=os.getppid(), alive=kittymux_target.pid_alive, tidy=self._tidy)
            if len(self._projects) > 512:
                self._projects.clear()
            for row in rows:
                if row.cwd and row.project:
                    self._projects[row.cwd] = row.project      # warm the pixel deck's project grouping
            return Snapshot(rows, current)
        except Exception:
            _log_error()
            return Snapshot([], "")

    def collect(self) -> Snapshot | None:
        try:
            if _PANEL:
                shared = self._collect_tabsjson()
                if shared is not None and (shared.rows or not _TARGET):
                    return shared                     # an empty read (older kitties' rows, a race) falls back to asking kitty
                if not _TARGET:
                    return Snapshot([], "")
            data = json.loads(_rc("ls"))
        except Exception:
            return None
        panes = _panes_state(data)
        try:
            mutes = kittymux_quiet.load_mutes(str(_state_dir()), _watched_kitty_pid())
        except Exception:
            mutes = set()
        try:
            self._tidy = kittymux_features.enabled("titles", str(_state_dir()))
        except Exception:
            self._tidy = True
        children = deck.children_map(_proc_ppids())
        listeners = _listeners()
        reports = _progress_reports(data)
        rows, current_session = [], ""
        for osw in data:
            for tab in osw.get("tabs", []):
                # Overlay/kitten windows are chrome, not content.
                wins = [w for w in tab.get("windows") or []
                        if "kittens.runner" not in str(w.get("cmdline"))]
                if not wins:
                    continue
                hist = [i for i in tab.get("active_window_history") or []
                        if any(w["id"] == i for w in wins)]
                aw_id = hist[0] if hist else wins[0]["id"]
                aw = next((w for w in wins if w["id"] == aw_id), wins[0])
                cwd = aw.get("cwd", "")
                now = time.monotonic()
                name, tool_name = kittymux_agents.identify(aw)
                agent = kittymux_agents.AGENTS.get(name) if name else None
                # every pane of the tab counts: a question in a split you are not in must show here too
                st, deciding = kittymux_agents.tab_verdict(
                    panes, [w["id"] for w in wins], aw["id"], agent is not None, now, _STALE_AFTER)
                unread = bool(tab.get("needs_attention") or aw.get("needs_attention")
                              or aw.get("has_activity_since_last_focus"))
                status = ("" if st == "idle" else st) if st else ("unread" if unread else "")
                jump_to = int(deciding) if deciding and st in kittymux_agents.NEEDS_YOU else aw["id"]
                pane_rows = tuple(self._pane(w, aw["id"], panes, now) for w in wins) if len(wins) >= 2 else ()
                for pd in pane_rows:
                    pd.muted = str(pd.win_id) in mutes
                agent_ids = [str(w["id"]) for w in wins if kittymux_agents.identify(w)[0]] or [str(w["id"]) for w in wins]
                muted = bool(mutes) and all(i in mutes for i in agent_ids)
                current = bool((osw.get("is_focused") or (_PANEL and osw.get("last_focused"))) and tab.get("is_active"))
                session = aw.get("session_name", "") or ""
                if current:
                    current_session = session
                branch = self.branch(cwd) if cwd else ""
                pids = [w.get("pid") for w in wins if w.get("pid")]
                ports = tuple(sorted({p for pid in pids
                                      for p in deck.ports_for(int(pid), children, listeners)}))
                raw_title = kittymux_agents.strip_agent_prefix(tab.get("title") or "", name)
                project = self._project(cwd)          # also warms project_cached for the UI thread
                shown = kittymux_titles.tidy(tab.get("title") or "", name, project).text if self._tidy else raw_title
                try:
                    progress = reports.get(tab.get("id")) or kittymux_progress.from_ls(tab, wins)
                except Exception:
                    progress = None
                rex_sessions = tuple(dict.fromkeys(
                    s for w in wins
                    if (w.get("user_vars") or {}).get("kittymux_rex_block")
                    and (s := str((w.get("user_vars") or {}).get("kittymux_rex_session") or ""))
                ))
                rex_backed = any((w.get("user_vars") or {}).get("kittymux_rex_block") for w in wins)
                rows.append(deck.RowData(
                    tab_id=tab["id"], win_id=jump_to, session=session,
                    title=shown or raw_title, raw_title=raw_title,
                    glyph=agent.glyph if agent else kittymux_agents.TOOLS.get(tool_name, ""),
                    tool=bool(tool_name and not agent),
                    agent=name or "", branch=branch, cwd=cwd,
                    panes=len(wins), status=status, unread=unread, current=current,
                    msg=kittymux_agents.resolve_msg(panes.get(str(deciding or aw["id"])), st) if st else "",
                    age=(lambda e: kittymux_agents.state_age(st, e.get("ts_state"), now, reset_at=e.get("reset_at"), wall=time.time()))(panes.get(str(deciding or aw["id"])) or {}) if st else "",
                    pr=self._pr.get(cwd, branch), ports=ports, pane_rows=pane_rows,
                    win_ids=tuple(w["id"] for w in wins), progress=progress, muted=muted,
                    rex_backed=rex_backed, rex_session=rex_sessions[0] if rex_sessions else "",
                    rex_sessions=rex_sessions))
        return Snapshot(rows, current_session)


def _kitty_pid(data: list) -> int:
    """The kitty this panel is drawing for: the same process `_panes_state` reads, or 0 when it cannot be checked."""
    try:
        pid = os.getppid()
        if _TARGET:
            pid = int(os.environ.get("KITTYMUX_TARGET_PID", "0"))
            if pid <= 0 or deck.target_pid(data) != pid:
                return 0
        return pid
    except Exception:
        return 0


def _progress_reports(data: list) -> dict:
    """OSC 9;4 the bar published for this kitty. Missing file, or a future `ls` that carries progress itself."""
    try:
        pid = _kitty_pid(data)
        if not pid:
            return {}
        return kittymux_progress.load_reports(_state_dir() / f"progress-{pid}.json")
    except Exception:
        return {}


class _PxOut:
    """Graphics commands join the kitten's own write buffer. flush is the loop's job."""

    def __init__(self, handler):
        self.handler = handler

    def write(self, data: str) -> None:
        self.handler.write(data)

    def flush(self) -> None:
        pass


class _GfxProbe:
    """Kitty delivers graphics replies only to the image manager. This one never touches /tmp and never hangs."""

    def __init__(self, handler):
        self.handler = handler

    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False

    def handle_response(self, apc) -> None:
        try:
            self.handler._gfx_reply(apc)
        except Exception:
            pass


class Sidebar(Handler):
    mouse_tracking = MouseTracking.full
    image_manager_class = _GfxProbe

    def initialize(self) -> None:
        self.pal = kittymux_theme.from_colors(
            kittymux_theme.parse_kitty_colors(_rc("get-colors", "--configured")))
        self.snap = Snapshot([], "")
        self.sel = 0
        self.scroll = 0
        self.preview: list[str] = []
        self.preview_for = 0
        self._preview_pid = 0
        self._preview_inflight = False
        usage_only = _usage_overlay()
        self._usage_overlay = usage_only
        self._settings_card = _settings_overlay()                 # Rex's settings window, as a card like Usage
        self._usage_all = False
        self._view, self._usage_scroll, self._usage_data = ("usage" if usage_only else "agents"), 0, {}
        self._usage_trends, self._usage_details = {}, False
        self._usage_process, self._usage_last = None, 0.0
        self.kit = kittymux_ui.Kit(self.pal, cells=_cells)
        self._usage_sel, self._usage_history, self._usage_regions = 0, {}, []
        self._inbox, self._inbox_mtime, self._inbox_sel, self._inbox_filter, self._inbox_scroll = [], -1.0, 0, "all", 0
        self._inbox_regions = ([], [], [])        # (filter chips, cards, buttons) in BODY line coordinates, rebuilt on every draw
        self._inbox_undo = None                   # (ids, expires on the monotonic clock) of the last dismissal, while `z` can still take it back
        self._inbox_expanded = None               # event ID; expansion never acknowledges or focuses the agent
        self._inbox_follow = None
        self._inbox_notice = None                 # (text, is_error, expires_monotonic) for inline Allow/Deny feedback
        self._inbox_answering = False
        self._panelpx_scroll = {"usage": 0.0, "inbox": 0.0}
        self._panelpx_follow = None
        self._panelpx_hover = None
        self._settings_sel, self._settings_scroll, self._settings_asking, self._settings_notice = 0, 0, None, None
        self._settings_regions = ([], [], [], [])   # (rows, state pills, presets, confirm buttons) in BODY line coordinates, rebuilt on every draw
        self._rex_summary = kittymux_rex.ServerSummary("Checking…")
        self._rex_poll_after = 0.0
        self._rex_checking = False
        self._rex_busy = False
        self._rex_stop_instance = ""
        self._rex_feed = None
        self._rex_row_regions: list[tuple[int, str]] = []
        self._hover_rex_sid = ""
        self._user_scrolled = False
        self._settings_apply_handle = None          # the coalesced reload of the running kitties after a change
        self._tab_regions = []
        self._preview_timer = None
        self._preview_rects = ()
        self._hover_pane = (-1, -1)             # (row, pane) of the child line under the pointer
        self._help = False                      # the `?` card is showing instead of the view body
        self._open = None                       # tab ids whose panes are listed under them; None until the first snapshot (then: the tab you are in)
        self._by_state = _group_mode() == "state"   # `g`: by space (sessions, repos) or by state; remembered in $STATE/panel-group
        self.query, self.searching, self.full = "", False, None     # the `/` search
        self._gfx = None                        # None until the graphics probe, then "wait" | "ok" | "no"
        self._px = None
        self._px_active = False
        self._px_sig = None
        self._px_hits = []
        self._px_scroll = 0.0
        self._px_hover = None
        self._px_hpane = None
        self._px_sel_key = None
        self._px_model = None
        self._alive = True
        self._preview_worker = deck.LatestWorker(
            self._fetch_preview, lambda generation, lines: self._post(self._apply_preview, generation, lines))
        self._resize_worker = deck.LatestWorker(
            self._perform_resize, lambda *args: None,
            coalesce=lambda old, new: (new[0], old[1] or new[1]),
            daemon=False)  # a queued release write must survive normal interpreter shutdown
        self._collecting = False
        self._collector = Collector()
        self._first = True
        if usage_only:
            try:
                _rc(*kittymux_modal.marker_argv("usage"))
                _rc("set-window-title", "kittymux-usage")
            except Exception:
                pass
            self._request_usage()
        if self._settings_card:
            self._view = "settings"
            self._request_rex_summary()
            try:
                _rc(*kittymux_modal.marker_argv("settings"))
                _rc("set-window-title", "kittymux-settings")
            except Exception:
                pass
        if not usage_only:
            self._request_refresh()
        self.draw_screen()
        self._schedule()

    def finalize(self) -> None:
        self._alive = False
        self._drop_cover()
        if self._preview_timer is not None:
            self._preview_timer.cancel()
            self._preview_timer = None
        if hasattr(self, "_preview_worker"):
            self._preview_worker.close()
        if hasattr(self, "_resize_worker"):
            self._resize_worker.close(drain=True)  # release writes must outlive a closing UI
        if hasattr(self, "_rex_feed") and self._rex_feed is not None:
            self._rex_feed.close()
            self._rex_feed = None
        if self._can_drag():
            self._pointer("")
        self._px_clear()

    def _on_rex_feed(self) -> None:
        if self._alive:
            self._post(self.draw_screen)

    def _rex_local_sessions(self) -> tuple:
        feed = getattr(self, "_rex_feed", None)
        if feed is None:
            return ()
        for host in feed.hosts():
            if host.id == "local":
                return host.sessions
        return ()

    def _open_rex_workspace(self, sid: str) -> None:
        if not sid:
            return
        env = dict(os.environ)
        if _TARGET:
            env["KITTY_LISTEN_ON"] = _TARGET
        try:
            subprocess.Popen([sys.executable, self._kittymux_bin(), "rex", "workspace", sid],
                             env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception:
            _log_error()
            return
        if not _PANEL:
            self.quit_loop()
        else:
            self._release_grab()

    def _display_items(self) -> list:
        """Tab items plus scrollable Persistent (Rex) workspace rows when local Rex sessions exist."""
        items = list(self.snap.items)
        rex_sessions = self._rex_local_sessions() if not self.query else ()
        if not rex_sessions:
            return items
        attached_sids: set[str] = set()
        for r in self.snap.rows:
            sids = getattr(r, "rex_sessions", ()) or ()
            if sids:
                attached_sids.update(sids)
            elif getattr(r, "rex_session", ""):
                attached_sids.add(r.rex_session)
        attn = sum(1 for s in rex_sessions if s.state in kittymux_agents.NEEDS_YOU)
        items.append(deck.Item("header", 1, label="Persistent (Rex)", count=len(rex_sessions), attn=attn))
        for rs in rex_sessions:
            items.append(deck.Item(
                "rex", 1, label=rs.label, rex_session=rs.id, rex_counts=rs.counts,
                rex_state=rs.state, rex_attached=(rs.id in attached_sids)))
        return items

    # ---- data (worker threads → event loop) -------------------------------
    def _request_refresh(self) -> None:
        if self._collecting or not self._alive:
            return
        if self._rex_feed is None and not self._usage_overlay and not self._settings_card:
            self._rex_feed = kittymux_rex.Feed(self._on_rex_feed)
        self._collecting = True

        def work() -> None:
            snap = None
            try:
                # Usage and Inbox need no agent ls/PR/ports scan. Read files on this worker only.
                if getattr(self, "_view", "agents") == "agents":
                    snap = self._collector.collect()
                usage = kittymux_files.read_json(_state_dir() / "agent-usage.json", {})
                usage = kittymux_usagebridge.shared(_state_dir(), usage)
                trends = kittymux_files.read_json(_state_dir() / "agent-usage-trends.json", {})
                self._post(self._apply_usage, usage, trends)
                self._post(self._apply_side, *self._load_side())
            except Exception:
                _log_error()
            finally:
                self._post(self._apply, snap)

        threading.Thread(target=work, daemon=True).start()

    def _post(self, fn, *args) -> None:
        try:
            self.asyncio_loop.call_soon_threadsafe(fn, *args)
        except Exception:
            pass

    def _apply_usage(self, data, trends=None):
        if self._alive and isinstance(data, dict):
            self._usage_data = data
            if trends is not None:
                self._usage_trends = trends
            if getattr(self, "_view", "agents") == "usage":
                self.draw_screen()

    def _usage_provider_count(self) -> int:
        return len([x for x in (self._usage_data.get("providers") if isinstance(self._usage_data, dict) else None) or [] if isinstance(x, dict)])

    def _usage_overlay_scroll(self, k: str) -> None:
        page = getattr(self, "_usage_page", 0) or max(1, self.screen_size.rows - 3)
        delta = (-1 if k in ("K", "UP", "PAGE_UP") else 1) * (page if k.startswith("PAGE") else 1)
        if self._deckpx_on() and hasattr(self, "_panelpx_scroll"):
            self._panelpx_scroll["usage"] = max(0.0, self._panelpx_scroll["usage"] + delta * self.screen_size.cell_height)
        else:
            self._usage_scroll = max(0, self._usage_scroll + delta)
        self.draw_screen()

    def _usage_overlay_key(self, k: str) -> None:
        """Usage-only modal overlay: one Esc closes; mux-usage-shaped keys on the panel Usage view."""
        if k in ("Q",) or (len(k) == 1 and ord(k) == 3):
            self.quit_loop()
            return
        if k == "ESCAPE":
            self.quit_loop()
            return
        if k == "R":
            self._request_usage(force=True)
            return
        if k == "A":
            self._usage_all = not self._usage_all
            self._usage_details = False
            scroll = getattr(self, "_panelpx_scroll", None)
            if isinstance(scroll, dict):
                scroll["usage"] = 0.0
            self._usage_scroll = 0
            self.draw_screen()
            return
        if self._usage_details:
            if k in ("H", "LEFT"):
                self._usage_details = False
                scroll = getattr(self, "_panelpx_scroll", None)
                if isinstance(scroll, dict):
                    scroll["usage"] = 0.0
                self._usage_scroll = 0
                self.draw_screen()
                return
            if k in ("J", "K", "UP", "DOWN", "PAGE_UP", "PAGE_DOWN"):
                self._usage_overlay_scroll(k)
            return
        if self._usage_all:
            if k in ("J", "K", "UP", "DOWN", "PAGE_UP", "PAGE_DOWN"):
                self._usage_overlay_scroll(k)
            return
        if k in ("ENTER", "L", "RIGHT"):
            self._usage_details = True
            scroll = getattr(self, "_panelpx_scroll", None)
            if isinstance(scroll, dict):
                scroll["usage"] = 0.0
            self._usage_scroll = 0
            self.draw_screen()
            return
        if k in ("J", "K", "UP", "DOWN"):
            count = self._usage_provider_count()
            if count <= 0:
                return
            self._usage_sel = max(0, min(count - 1, self._usage_sel + (-1 if k in ("K", "UP") else 1)))
            scroll = getattr(self, "_panelpx_scroll", None)
            if isinstance(scroll, dict):
                scroll["usage"] = 0.0
            self._usage_scroll = 0
            self.draw_screen()
            return
        if k in ("LEFT", "H", "RIGHT", "L", "TAB") or (len(k) == 1 and k in "123456789"):
            self._usage_pick(k)
            return
        if k in ("PAGE_UP", "PAGE_DOWN"):
            self._usage_overlay_scroll(k)

    def _usage_pick(self, k: str) -> None:
        """← → (h l, Tab) or 1..9 pick the provider whose card is shown; the strip wraps."""
        count = len([x for x in (self._usage_data.get("providers") if isinstance(self._usage_data, dict) else None) or [] if isinstance(x, dict)])
        if not count:
            return
        if len(k) == 1 and k in "123456789":
            self._usage_sel = min(count - 1, int(k) - 1)
        else:
            self._usage_sel = (self._usage_sel + (-1 if k in ("LEFT", "H") else 1)) % count
        self._usage_scroll = 0
        self._panelpx_scroll["usage"] = 0.0
        self.draw_screen()

    def _inbox_items(self) -> list:
        return kittymux_inboxview.visible(self._inbox, self._inbox_filter, time.time())

    def _inbox_key(self, k: str, shifted: bool) -> None:
        keys = [f for f, _ in kittymux_inboxview.FILTERS]
        n = len(self._inbox_items())
        if k in ("A", "ESCAPE"):
            self._set_view("agents")
            return
        if k == "Q":
            self.quit_loop()
            return
        if k in ("J", "DOWN"):
            self._inbox_sel = min(max(0, n - 1), self._inbox_sel + 1)
        elif k in ("K", "UP"):
            self._inbox_sel = max(0, self._inbox_sel - 1)
        elif k in ("HOME",) or (k == "G" and not shifted):
            self._inbox_sel = 0
        elif k in ("END",) or (k == "G" and shifted):
            self._inbox_sel = max(0, n - 1)
        elif k in ("TAB", "F"):
            self._inbox_filter = keys[(keys.index(self._inbox_filter) + (-1 if shifted else 1)) % len(keys)]
            self._inbox_sel = 0
        elif len(k) == 1 and k in "1234":
            self._inbox_filter, self._inbox_sel = keys[int(k) - 1], 0
        elif k in ("D", "SPACE", " "):
            items = self._inbox_items()
            if items:
                eid = items[min(self._inbox_sel, len(items) - 1)].get("id")
                self._inbox_expanded = None if self._inbox_expanded == eid else eid
        elif k in ("PAGE_UP", "PAGE_DOWN"):
            delta = max(1, self.screen_size.rows - 3) * (-1 if k == "PAGE_UP" else 1)
            if self._deckpx_on():
                self._panelpx_scroll["inbox"] = max(0.0, self._panelpx_scroll["inbox"] + delta * getattr(self.screen_size, "cell_height", 18))
            else:
                self._inbox_scroll = max(0, self._inbox_scroll + delta)
        elif k == "ENTER":
            self._inbox_act("jump")
            return
        elif k == "Y":
            self._inbox_act("allow")
            return
        elif k == "N":
            self._inbox_act("deny")
            return
        elif k == "X":
            self._inbox_act("dismiss_all" if shifted else "dismiss")
            return
        elif k == "Z":
            self._inbox_undo_do()
            return
        elif k == "R":
            self._inbox_mtime = -1.0
            self._request_refresh()
            return
        else:
            return
        self.draw_screen()

    def _inbox_notice_live(self):
        n = getattr(self, "_inbox_notice", None)
        if not n or time.monotonic() >= n[2]:
            return None
        return (n[0], n[1])

    def _set_inbox_notice(self, text: str, is_error: bool = False, ttl: float = 3.5) -> None:
        self._inbox_notice = (kittymux_place.clean(str(text or ""))[:120], bool(is_error), time.monotonic() + ttl)
        if self._alive:
            self.asyncio_loop.call_later(ttl + 0.1, self._inbox_notice_expired)

    def _inbox_notice_expired(self) -> None:
        if self._alive and not self._inbox_notice_live():
            self._inbox_notice = None
            if self._view == "inbox":
                self.draw_screen()

    def _inbox_answer_done(self, ev_id: str, label: str, action: str, ok, detail: str) -> None:
        """ok: True sent, False nothing typed, None sent but unconfirmed (the run was stopped after it began sending)."""
        self._inbox_answering = False
        if not self._alive:
            return
        if ok is None:
            self._inbox_reload()
            warn = (detail or "sent, unconfirmed: check its pane")
            self._set_inbox_notice(f"{warn[:1].upper()}{warn[1:]} · {action.title()} {label}", is_error=False, ttl=4.5)   # the warning first: a long label is cut, not it
        elif ok:
            self._inbox_reload()
            if self._inbox_expanded == ev_id:
                self._inbox_expanded = None
            verb = "Allowed" if action == "allow" else "Denied"
            self._set_inbox_notice(f"{verb} {label}", is_error=False, ttl=3.5)
        else:
            msg = detail or "Could not answer prompt"
            for prefix in ("kirx answer: not sent: ", "kirx answer: ", "kittymux answer: not sent: ", "kittymux answer: "):
                if msg.startswith(prefix):
                    msg = msg[len(prefix):]
                    break
            self._set_inbox_notice(msg, is_error=True, ttl=4.5)
        self.draw_screen()

    def _inbox_act(self, action: str, idx: int | None = None) -> None:
        """jump: focus the agent's window (the CLI resolves its kitty and the window manager, and marks the event read).
        allow / deny: safely answer a live-verified permission via `kittymux answer` (off the UI thread, never steals focus).
        dismiss: hide the event."""
        items = self._inbox_items()
        i = self._inbox_sel if idx is None else idx
        if action == "dismiss_all":
            ids = [e["id"] for e in items if isinstance(e.get("id"), str)]
        elif 0 <= i < len(items) and isinstance(items[i].get("id"), str):
            ids = [items[i]["id"]]
        else:
            return
        if action in ("allow", "deny"):
            ev = items[i]
            if self._inbox_answering:
                return
            if not kittymux_answer.can_allow_deny(ev):
                self._set_inbox_notice("Open its pane to answer", is_error=True, ttl=3.0)
                self.draw_screen()
                return
            if self._inbox_expanded != ev.get("id"):       # only the expanded card shows the whole request: open it, answer next time
                self._inbox_expanded = ev.get("id")
                self._set_inbox_notice(f"Read the request, then {'y' if action == 'allow' else 'n'} to {action}", is_error=False, ttl=4.0)
                self.draw_screen()
                return
            key = kittymux_answer.event_key(ev)
            expect = kittymux_answer.event_expect(ev)
            agent = kittymux_place.clean(str(ev.get("agent") or "Agent")).title()
            tab = kittymux_place.clean(str(ev.get("tab") or ""))
            label = f"{agent} · {tab}" if tab and tab.lower() != agent.lower() else agent
            root = Path(deck.__file__).resolve().parent.parent
            cmd = [str(root / "bin" / "kittymux"), "answer", key, action]
            cmd += ["--prompt-id", expect or ""]          # the prompt this event was made for; refused unless it is still on screen
            self._inbox_answering = True
            self._set_inbox_notice(f"Sending {action} to {label}…", is_error=False, ttl=kittymux_answer.WAIT_S)
            self.draw_screen()

            def _work():
                ok, detail = _run_answer(cmd, kittymux_answer.WAIT_S)
                self._post(self._inbox_answer_done, ids[0], label, action, ok, detail)

            threading.Thread(target=_work, daemon=True).start()
            return
        if action == "jump":
            root = Path(deck.__file__).resolve().parent.parent
            try:
                subprocess.Popen([str(root / "bin" / "kittymux"), "inbox", "jump", ids[0]], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                 stderr=subprocess.DEVNULL, start_new_session=True)
            except OSError:
                return
            if not _PANEL:
                self.quit_loop()
            else:
                self._release_grab()
            return
        kittymux_inbox.ack(str(_state_dir()), time.time(), ids=ids, status="dismissed")
        self._inbox_reload()
        self._inbox_sel = min(self._inbox_sel, max(0, len(self._inbox_items()) - 1))
        self._inbox_undo = (ids, time.monotonic() + _UNDO_S)
        if self._alive:
            self.asyncio_loop.call_later(_UNDO_S + 0.1, self._undo_expired)       # the offer goes away by itself: one redraw, no polling
        self.draw_screen()

    def _inbox_reload(self) -> None:
        self._replace_inbox(kittymux_inbox.load(str(_state_dir())))
        try:
            self._inbox_mtime = os.stat(kittymux_inbox.store_path(str(_state_dir()))).st_mtime
        except OSError:
            self._inbox_mtime = 0.0

    def _replace_inbox(self, events) -> None:
        """Retain identity while time/severity sorting moves rows under the selected event."""
        before = self._inbox_items()
        picked = before[self._inbox_sel].get("id") if 0 <= self._inbox_sel < len(before) else None
        self._inbox = events
        after = self._inbox_items()
        self._inbox_sel = next((i for i, e in enumerate(after) if e.get("id") == picked),
                               min(self._inbox_sel, max(0, len(after) - 1)))
        if self._inbox_expanded not in {e.get("id") for e in after}:
            self._inbox_expanded = None

    def _undo_live(self) -> bool:
        return bool(self._inbox_undo) and time.monotonic() < self._inbox_undo[1]

    def _undo_expired(self) -> None:
        if self._alive and self._inbox_undo and not self._undo_live():
            self._inbox_undo = None
            if getattr(self, "_view", "agents") == "inbox":
                self.draw_screen()

    def _inbox_undo_do(self) -> None:
        """`z`: bring back what the last dismissal hid (one step, for _UNDO_S seconds). The cards come back where the clock puts them."""
        if not self._undo_live():
            self._inbox_undo = None
            return
        ids, _ = self._inbox_undo
        self._inbox_undo = None
        kittymux_inbox.restore(str(_state_dir()), time.time(), ids)
        self._inbox_reload()
        self.draw_screen()

    def _load_side(self):
        """(history or None, inbox events or None, store mtime): the week of usage (only when that view is up) and the inbox (only when
        its file changed). Runs on the worker thread; never raises."""
        history = events = None
        mtime = self._inbox_mtime
        try:
            if getattr(self, "_view", "agents") == "usage":
                history = kittymux_meters.load_history(str(_state_dir()))
            try:
                mtime = os.stat(kittymux_inbox.store_path(str(_state_dir()))).st_mtime
            except OSError:
                mtime = 0.0
            if mtime != self._inbox_mtime:
                events = kittymux_inbox.load(str(_state_dir()))
        except Exception:
            _log_error()
        return history, events, mtime

    def _apply_side(self, history, events, mtime):
        if not self._alive:
            return
        changed = False
        if history is not None and history != self._usage_history:
            self._usage_history, changed = history, True
        if events is not None:
            badge_moved = kittymux_inboxview.unread(events) != kittymux_inboxview.unread(self._inbox)
            self._replace_inbox(events)
            self._inbox_mtime = mtime
            changed = changed or badge_moved or getattr(self, "_view", "agents") == "inbox"     # the deck only redraws when the badge moved
        if changed:
            self.draw_screen()

    def _request_usage(self, force=False):
        process = getattr(self, "_usage_process", None)
        if process is not None and process.poll() is None:
            return
        now = time.monotonic()
        if not force and now - getattr(self, "_usage_last", 0) < 60:
            return
        root = Path(deck.__file__).resolve().parent.parent
        env = dict(os.environ, KITTYMUX_HOME=str(root))
        try:
            self._usage_process = subprocess.Popen(["python3", str(root / "python/kittymux_usagecollect.py"), "--collect-only"],
                                                   env=env, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                                                   stderr=subprocess.DEVNULL, start_new_session=True)
            self._usage_last = now
        except OSError:
            pass

    def _set_view(self, view):
        if view != self._view:
            self._px_clear()
            self._panelpx_hover = None
        self._view = view
        self._help = False
        self._foot_hot = None
        if view != "settings":
            self._settings_asking = None             # a question left open does not wait for you in another view
        if view == "usage":
            self._request_usage()
        if view == "settings":
            self._request_rex_summary()
        if view == "agents":
            self._request_refresh()                   # the list is not collected while another view is up: catch it up now, not on the next tick
            self._schedule_spin()
        self.draw_screen()

    # ---- the three views share a tab strip, a footer and the resize handle ----
    def _ansi(self, line) -> str:
        return "".join(self._seg(sp.text, sp.fg, sp.bg, sp.bold, sp.dim) for sp in line)

    def _body_width(self, cols: int) -> int:
        return cols - 1 if self._can_drag() else cols                   # the last column is the resize handle

    def _tabs_line(self, width: int, hint: str = "") -> str:
        """The strip: four pills (the picked one carries its name, the others an icon and a count). `hint` rides at the right edge when the
        strip leaves room for it."""
        view = getattr(self, "_view", "agents")
        items = [("▦", "Agents", view == "agents", 0), ("◔", "Usage", view == "usage", 0),
                 ("✉", "Inbox", view == "inbox", kittymux_inboxview.unread(self._inbox)), ("⚙", "Settings", view == "settings", 0)]
        hint_w = _cells(hint) + 1 if hint else 0
        room = width - hint_w if hint and width - hint_w >= self.kit.tab_regions(items, width)[-1][1] + 2 else width      # the hint only rides along when the pills leave room
        regions = self.kit.tab_regions(items, room)
        self._tab_regions = [(a, b, name) for (a, b), name in zip(regions, ("agents", "usage", "inbox", "settings"))]
        line = self.kit.tabs(items, room)
        if room != width:
            line = line + [kittymux_ui.S(hint + " ", self.pal.faint, self.pal.bar)]
        return self._ansi(line)

    def _footer(self, lead: list, pairs: list, width: int) -> str:
        """Clickable keycaps after an optional lead (e.g. "+3 more"). Records where each drew so a click or a hover can find it; the one the
        pointer is on lights up."""
        pairs = [x if len(x) >= 3 else (x[0], x[1], None) for x in pairs]          # (key, label[, token[, short label]]): no token = a hint, not a button
        lead_w = kittymux_ui.line_cells(lead, self.kit.cells)
        hot = getattr(self, "_foot_hot", None)
        help_cap, help_w = [], 0
        if width - lead_w >= 18:                       # a small `?` at the right edge: always there, never squeezed out by the buttons
            p = self.pal
            lit = hot == _HELP_SLOT
            help_cap = [kittymux_ui.S(" ? ", p.on_accent if lit else self.kit.ink(p.text, p.card_hi), p.accent if lit else p.card_hi, bold=True)]
            help_w = 3
        line, regions = kittymux_agentsview.action_bar(self.kit, pairs, max(0, width - lead_w - (help_w + 1 if help_w else 0)), hot)
        self._foot_regions = [(x0 + lead_w, x1 + lead_w, token, i) for x0, x1, token, i in regions]
        if help_w:
            gap = width - lead_w - help_w - kittymux_ui.line_cells(line, self.kit.cells)
            line = line + [kittymux_ui.S(" " * max(0, gap), None, self.pal.bar)] + help_cap
            self._foot_regions.append((width - help_w, width, "?", _HELP_SLOT))
        return self._ansi(lead + line)

    def _press(self, token: str) -> None:
        """A click on a keycap does exactly what the key does: the same handler, a synthetic press."""
        self.on_key_event(types.SimpleNamespace(type=EventType.PRESS, key=token, mods=0, text=""))

    def _draw_handle(self, cols: int, rows_n: int) -> None:
        if self._can_drag():                      # the drag handle: lights up on hover / while dragging
            p = self.pal
            hot = getattr(self, "_drag", False) or getattr(self, "_handle_hot", False)
            for y2 in range(rows_n):
                self.write(set_cursor_position(cols - 1, y2) + self._seg("▕", fg=p.accent if hot else p.line, bg=p.bar))

    def _draw_body(self, cols: int, height: int, header, lines, scroll: int, footer) -> int:
        """Header row, tab strip, `lines` from `scroll`, footer keycaps. Returns the scroll actually used."""
        w, width = self.write, self._body_width(cols)
        page = max(1, height - 3)
        scroll = max(0, min(scroll, max(0, len(lines) - page)))
        w(set_cursor_position(0, 0) + self._ansi(header))
        w(set_cursor_position(0, 1) + self._tabs_line(width))
        blank = self._seg(" " * width, bg=self.pal.bar)
        for y in range(page):
            i = scroll + y
            w(set_cursor_position(0, y + 2) + (self._ansi(lines[i]) if i < len(lines) else blank))
        self._foot_y = height - 1
        w(set_cursor_position(0, height - 1) + self._footer([], footer, width))
        self._draw_handle(cols, height)
        self.flush()
        return scroll

    def _draw_help(self, cols, height, view):
        width = self._body_width(cols)
        header = self.kit.fit_line([kittymux_ui.S(" keys and gestures", self.kit.ink(self.pal.text, self.pal.bar), self.pal.bar, bold=True)], width, self.pal.bar)
        lines = kittymux_helpview.view(view, width, self.kit)
        self._draw_body(cols, height, header, lines, 0, [("esc", "back", "ESCAPE")])

    def _draw_usage(self, cols, height):
        width = self._usage_card_width(cols, height) if getattr(self, "_usage_overlay", False) else self._body_width(cols)
        trends = kittymux_usageview.trend_lines(self._usage_trends, max(1, width - 6))
        show_details = self._usage_details or getattr(self, "_usage_all", False)
        if getattr(self, "_usage_overlay", False) and getattr(self, "_usage_all", False):
            providers = [x for x in (self._usage_data.get("providers") if isinstance(self._usage_data, dict) else None) or [] if isinstance(x, dict)]
            body = [self.kit.blank(width, self.pal.bar)]
            for i in range(len(providers)):
                part = kittymux_usageview.view(self._usage_data, self._usage_history, width, i, self.kit,
                                               trends=trends, details=True)
                body += part.lines[1:] if len(part.lines) > 1 else part.lines
                body.append(self.kit.blank(width, self.pal.bar))
            head = kittymux_usageview.view(self._usage_data, self._usage_history, width, self._usage_sel, self.kit,
                                           trends=trends, details=False).header
            v = kittymux_usageview.View(head, body, [], self._usage_sel, len(providers))
        else:
            v = kittymux_usageview.view(self._usage_data, self._usage_history, width, self._usage_sel, self.kit,
                                        trends=trends, details=show_details)
        self._usage_sel = v.sel
        if getattr(self, "_usage_overlay", False):
            all_mode = getattr(self, "_usage_all", False)
            footer = ([("a", "summary", "A")] if all_mode else
                      [("j", "move"), ("⏎", "detail", "ENTER"), ("a", "all", "A"),
                       ("r", "refresh", "R"), ("esc", "close", "ESCAPE")])
            self._usage_scroll = self._draw_usage_overlay_body(cols, height, v.header, v.lines, getattr(self, "_usage_scroll", 0), footer)
        else:
            self._usage_scroll = self._draw_body(cols, height, v.header, v.lines, getattr(self, "_usage_scroll", 0),
                                                 [("r", "refresh", "R"), ("d", "details" if not self._usage_details else "hide", "D", "info" if not self._usage_details else "hide"), ("←→", "pick"), ("a", "agents", "A")])
        self._usage_regions = list(v.tiles)

    def _usage_card_width(self, cols: int, rows: int) -> int:
        """The width the Usage view is laid out at inside the overlay: the card's inside, or the whole window when it is too narrow."""
        x, y, w, h = kittymux_modal.card_rect(cols, rows, 1)
        return w if (w, h) == (cols, rows) else w - 2

    def _card_backdrop(self) -> int:
        """Around the card: the pane's own background (not the bar colour, which made the overlay look like a sidebar stretched over the
        pane). Not dimmed: kitty paints the window's padding in this colour, and a dimmed backdrop left a seam at the window's edge."""
        return self.pal.bg

    def _card_rim(self) -> int:
        """The card's edge: a faint line inside the card's own fill, like Rex's inner rim (white at 0.1 on dark), never the loud pane border."""
        p = self.pal
        return kittymux_theme.blend(p.text, p.bar, 0.16)

    def _draw_usage_overlay_body(self, cols, height, header, lines, scroll: int, footer, title: str = " Usage ") -> int:
        """A card centred over the pane, as tall as what it holds: rounded frame, the summary, the provider lines, the keys. A window narrower
        than a card gets the old full-window layout. Mouse coordinates are moved into the card (on_mouse_event), so every hit test is unchanged."""
        w, p = self.write, self.pal
        rect = kittymux_modal.card_rect(cols, height, len(lines))
        ox, oy, cw, ch = rect
        full = (cw, ch) == (cols, height)
        page = kittymux_modal.card_page(rect, full)
        self._usage_page = page
        scroll = max(0, min(scroll, max(0, len(lines) - page)))
        self._card = (ox, oy, cw, ch, full)
        w(set_cursor_visible(False))                  # a popover has no text cursor (the loop shows it again on exit)
        if full:
            width = cw
            w(set_cursor_position(0, 0) + self._ansi(header))
            label = kittymux_ui.S(" agent usage" if title == " Usage " else title.lower(), self.kit.ink(p.muted, p.bar), p.bar)
            w(set_cursor_position(0, 1) + self._ansi(self.kit.fit_line([label], width, p.bar)))
            blank = self._seg(" " * width, bg=p.bar)
            for y in range(page):
                i = scroll + y
                w(set_cursor_position(0, y + 2) + (self._ansi(lines[i]) if i < len(lines) else blank))
            self._foot_y = height - 1
            w(set_cursor_position(0, height - 1) + self._footer([], footer, width))
            self.flush()
            return scroll
        width = cw - 2
        back = self._seg(" " * cols, bg=self._card_backdrop())
        for y in range(height):
            w(set_cursor_position(0, y) + back)
        edge = self._card_rim()
        more = f" {scroll + 1}–{min(len(lines), scroll + page)} of {len(lines)} " if len(lines) > page else ""
        rule = max(0, width - 1 - _cells(title) - _cells(more))
        w(set_cursor_position(ox, oy) + self._seg("╭─", fg=edge, bg=p.bar) + self._seg(title, fg=self.kit.ink(p.text, p.bar), bg=p.bar, bold=True)
          + self._seg("─" * rule, fg=edge, bg=p.bar) + self._seg(more, fg=p.faint, bg=p.bar) + self._seg("╮", fg=edge, bg=p.bar))
        side = self._seg("│", fg=edge, bg=p.bar)
        blank = self._seg(" " * width, bg=p.bar)
        rows = [self._ansi(header)] + [self._ansi(lines[scroll + y]) if scroll + y < len(lines) else blank for y in range(page)] + [blank]
        for y, body in enumerate(rows):
            w(set_cursor_position(ox, oy + 1 + y) + side + body + side)
        self._foot_y = ch - 2                          # card coordinates: on_mouse_event moves the pointer into the card
        w(set_cursor_position(ox, oy + ch - 2) + side + self._footer([], footer, width) + side)
        w(set_cursor_position(ox, oy + ch - 1) + self._seg("╰" + "─" * width + "╯", fg=edge, bg=p.bar))
        self.flush()
        return scroll

    def _draw_inbox(self, cols, height):
        notice = self._inbox_notice_live()
        v = kittymux_inboxview.view(self._inbox, self._inbox_filter, self._inbox_sel, self._body_width(cols), self.kit,
                                   expanded=self._inbox_expanded, notice=notice)
        self._inbox_sel = v.sel
        page, top = max(1, height - 3), self._inbox_scroll
        items = self._inbox_items()
        cur = items[v.sel] if items else None
        follow = (cur.get("id") if cur else None, self._inbox_expanded)
        if v.cards and follow != self._inbox_follow:                       # manual scrolling survives redraws and fresh events
            y0, y1, _ = v.cards[v.sel]
            top = y0 if y1 - y0 > page else 0 if v.sel == 0 else len(v.lines) if v.sel == v.count - 1 else y0 if y0 < top else y1 - page if y1 > top + page else top
        self._inbox_follow = follow
        footer = [("⏎", "jump", "ENTER", "go"), ("x", "dismiss", "X"), ("d", "hide" if self._inbox_expanded else "details", "D"), ("j k", "move"), ("tab", "filter", "TAB")]
        if cur is not None and self._inbox_expanded == cur.get("id") and kittymux_answer.can_allow_deny(cur):
            # after jump and dismiss: a narrow footer drops from the end, and those two must stay (y and n still work as keys)
            footer = footer[:2] + [("y", "allow", "Y"), ("n", "deny", "N")] + footer[2:]
        if self._undo_live():                                             # the way back is offered where the hand just was, replacing what it does not need
            footer = [("z", "undo " + (f"{len(self._inbox_undo[0])} dismissed" if len(self._inbox_undo[0]) > 1 else "dismiss"), "Z")] + footer[:2]
        self._inbox_scroll = self._draw_body(cols, height, v.header, v.lines, top, footer)
        self._inbox_regions = (list(v.chips), list(v.cards), list(v.buttons))

    # ---- the Settings view: the switch catalog (kittymux_switches), edited as flag files in the state directory ----
    def _settings_rows(self) -> list:
        return kittymux_settingsview.rows(str(_state_dir()))

    def _settings_ids(self) -> list:
        return kittymux_settingsview.ids_in_order(self._rex_summary)

    def _settings_row(self, sw_id: str):
        return next((r for r in self._settings_rows() if r.sw.id == sw_id), None)

    def _settings_say(self, sw_id: str, text: str, tone: str = "ok") -> None:
        self._settings_notice = (sw_id, text, tone)

    def _settings_key(self, k: str, shifted: bool) -> None:
        ids = self._settings_ids()
        cur = ids[max(0, min(self._settings_sel, len(ids) - 1))]
        if k == "ESCAPE":
            if self._settings_asking:
                self._settings_asking = None
                self.draw_screen()
            else:
                self._set_view("agents")
            return
        if k == "Q":
            self.quit_loop()
            return
        if k in ("A",):
            self._set_view("agents")
            return
        self._settings_notice = None
        if k in ("J", "DOWN", "TAB") and not (k == "J" and shifted):
            self._settings_move(1)
        elif k in ("K", "UP"):
            self._settings_move(-1)
        elif k == "G":
            self._settings_sel, self._settings_asking = (len(ids) - 1 if shifted else 0), None
        elif k in (" ", "SPACE", "ENTER"):
            if self._settings_asking and k == "ENTER":
                self._settings_confirm()
                return
            self._settings_toggle(cur)
            return
        elif k == "P":
            self._settings_cycle_preset(-1 if shifted else 1)
            return
        elif k == "R":
            self._settings_reset(cur, group=shifted)
            return
        self.draw_screen()

    def _settings_move(self, delta: int) -> None:
        n = len(self._settings_ids())
        self._settings_sel = max(0, min(n - 1, self._settings_sel + delta))
        self._settings_asking = None

    def _settings_toggle(self, sw_id: str) -> None:
        if sw_id in kittymux_settingsview.server_ids(self._rex_summary):
            if self._rex_busy or sw_id == "rex-info":
                return
            if sw_id == "rex-stop":
                self._rex_stop_instance = self._rex_summary.instance
                self._settings_asking = sw_id
                self.draw_screen()
            else:
                self._settings_asking = None
                self._run_rex_action(sw_id, self._rex_summary.instance)
            return
        row = self._settings_row(sw_id)
        if row is None:
            return
        if row.sw.status == kittymux_switches.PLANNED:
            self._settings_say(sw_id, "Not built yet: nothing reads it today.", "error")
        elif kittymux_settingsview.locked(row):
            self._settings_say(sw_id, f"Held by {row.what} in your environment: kirX does not edit your shell.", "error")
        elif kittymux_settingsview.needs_confirm(row) and self._settings_asking != sw_id:
            self._settings_asking = sw_id
        else:
            self._settings_asking = None
            self._settings_set(sw_id, not row.on)
            return
        self.draw_screen()

    def _settings_confirm(self) -> None:
        sw_id, self._settings_asking = self._settings_asking, None
        if sw_id == "rex-stop":
            self._run_rex_action(sw_id, self._rex_stop_instance)
        elif sw_id:
            self._settings_set(sw_id, True)
        else:
            self.draw_screen()

    def _request_rex_summary(self) -> None:
        if self._rex_busy or self._rex_checking or time.monotonic() < self._rex_poll_after:
            return
        self._rex_checking = True

        def read():
            self._post(self._apply_rex_summary, kittymux_rex.server_summary())

        threading.Thread(target=read, daemon=True).start()

    def _apply_rex_summary(self, summary) -> None:
        self._rex_checking = False
        if not self._alive or self._rex_busy:
            return
        self._rex_summary = summary
        self._rex_poll_after = time.monotonic() + 5
        if self._view == "settings":
            self.draw_screen()

    def _run_rex_action(self, sid: str, instance: str) -> None:
        if self._rex_busy:
            return
        self._rex_busy = True
        self._settings_say(sid, "Working…")
        self.draw_screen()

        def run():
            error = kittymux_rex.server_action(sid.removeprefix("rex-"), instance)
            self._post(self._rex_action_finished, sid, error)

        threading.Thread(target=run, daemon=True).start()

    def _rex_action_finished(self, sid: str, error: str) -> None:
        if not self._alive:
            return
        self._rex_busy = False
        self._settings_notice = (sid, error, "error") if error else None
        self._rex_poll_after = 0.0
        self._request_rex_summary()
        if self._view == "settings":
            self.draw_screen()

    def _settings_set(self, sw_id: str, on: bool) -> None:
        try:
            kittymux_switches.set_switch(str(_state_dir()), sw_id, on)
        except OSError as e:
            self._settings_say(sw_id, f"Cannot save: {e.strerror or e}", "error")
        else:
            self._settings_say(sw_id, "Saved. Applying…")
            self._settings_changed()
        self.draw_screen()

    def _settings_cycle_preset(self, step: int) -> None:
        names = list(kittymux_settingsview.PRESET_NAMES)
        now = kittymux_settingsview.current_preset(self._settings_rows())
        name = names[(names.index(now) + step) % len(names)] if now in names else names[0 if step > 0 else -1]
        self._settings_preset(name)

    def _settings_preset(self, name: str) -> None:
        try:
            kittymux_features.apply_preset(str(_state_dir()), name)
        except (OSError, ValueError) as e:
            self._settings_say("", f"Cannot apply {name}: {getattr(e, 'strerror', None) or e}", "error")
        else:
            self._settings_say("", f"Preset {name} applied.")
            self._settings_changed()
        self.draw_screen()

    def _settings_reset(self, sw_id: str, group: bool = False) -> None:
        ids = [sw_id]
        if group:
            sw = kittymux_switches.get(sw_id)
            ids = [s.id for s in kittymux_switches.CATALOG if s.group == sw.group]
        try:
            gone = kittymux_switches.reset(str(_state_dir()), ids)
        except OSError as e:
            self._settings_say(sw_id, f"Cannot reset: {e.strerror or e}", "error")
        else:
            self._settings_say(sw_id, "Back to the default." if gone else "Already the default.")
            if gone:
                self._settings_changed()
        self.draw_screen()

    def _settings_changed(self) -> None:
        """Reload the running kitties once, after the last of a burst of changes (ten quick toggles are one reload), never on the UI thread."""
        if self._settings_apply_handle is not None:
            self._settings_apply_handle.cancel()
        self._settings_apply_handle = self.asyncio_loop.call_later(0.6, self._settings_apply)

    def _settings_apply(self) -> None:
        self._settings_apply_handle = None
        root = Path(deck.__file__).resolve().parent.parent

        def work() -> None:
            text = ""
            try:
                r = subprocess.run([str(root / "bin" / "kittymux"), "settings", "apply"], capture_output=True, text=True, timeout=20, stdin=subprocess.DEVNULL)
                text = (r.stdout or "").strip().splitlines()[-1] if r.returncode == 0 and (r.stdout or "").strip() else "Saved."
            except Exception:
                text = "Saved. The bar picks it up on its next redraw."
            self._post(self._settings_applied, text)

        threading.Thread(target=work, daemon=True).start()

    def _settings_applied(self, text: str) -> None:
        if not self._alive:
            return
        n = self._settings_notice
        if n and n[2] == "ok":
            self._settings_notice = (n[0], text, "ok")
        if getattr(self, "_view", "agents") == "settings":
            self._request_rex_summary()
            self.draw_screen()

    def _settings_click(self, x: int, y: int) -> None:
        rows_, pills, presets, buttons = self._settings_regions
        scroll = self._settings_scroll
        for x0, x1, by, act in buttons:
            if panelhit.hit_body_row(x, y, scroll, x0, x1, by):
                if act == "confirm":
                    self._settings_confirm()
                else:
                    self._settings_asking = None
                    self.draw_screen()
                return
        for x0, x1, py, name in presets:
            if panelhit.hit_body_row(x, y, scroll, x0, x1, py):
                self._settings_preset(name)
                return
        ids = self._settings_ids()
        for x0, x1, py, sw_id in pills:
            if panelhit.hit_body_row(x, y, scroll, x0, x1, py):
                self._settings_sel = ids.index(sw_id)
                self._settings_notice = None
                self._settings_toggle(sw_id)
                return
        for y0, y1, sw_id in rows_:
            if panelhit.hit_body_lines(y, scroll, y0, y1):
                if self._settings_sel != ids.index(sw_id):
                    self._settings_asking = None
                self._settings_sel = ids.index(sw_id)
                self._settings_notice = None
                self.draw_screen()
                return

    def _draw_settings(self, cols, height):
        rows_ = self._settings_rows()
        card = getattr(self, "_settings_card", False)
        width = self._usage_card_width(cols, height) if card else self._body_width(cols)
        v = kittymux_settingsview.view(rows_, self._settings_sel, width, self.kit, asking=self._settings_asking, notice=self._settings_notice, server=self._rex_summary)
        self._settings_sel = v.sel
        page, top = max(1, height - 3), self._settings_scroll
        if card:                                            # the card shows fewer rows than the window: follow the pick with ITS page
            rect = kittymux_modal.card_rect(cols, height, len(v.lines))
            page = kittymux_modal.card_page(rect, (rect[2], rect[3]) == (cols, height))
        picked = next(((y0, y1) for y0, y1, i in v.rows if i == v.ids[v.sel]), None)
        if picked:                                                         # keep the picked row (and what it opened) on screen
            y0, y1 = picked
            top = 0 if v.sel == 0 else y0 - 1 if y0 < top + 1 else y1 - page if y1 > top + page else top
        footer = [("␣", "toggle", "SPACE"), ("p", "preset", "P"), ("r", "reset", "R"), ("j k", "move"), ("esc", "close" if card else "back", "ESCAPE")]       # buttons first: a narrow panel drops from the right
        if card:
            self._settings_scroll = self._draw_usage_overlay_body(cols, height, v.header, v.lines, top, footer, title=" Settings ")
        else:
            self._settings_scroll = self._draw_body(cols, height, v.header, v.lines, top, footer)
        self._settings_regions = (list(v.rows), list(v.toggles), list(v.presets), list(v.buttons))

    def _apply(self, snap) -> None:
        self._collecting = False
        if not self._alive or snap is None:
            return
        keep = self.snap.rows[self.sel].tab_id if self.snap.rows else None
        hovered = self.preview_for if self._hover_pane[0] == self.sel else 0
        alive = {r.tab_id for r in snap.rows}
        if self._open is None:
            self._open = {r.tab_id for r in snap.rows if r.current and len(r.pane_rows) >= 2}      # the first look: your own tab is open, the rest are one line each
        self._open &= alive                      # a closed tab does not keep a seat
        snap = snap.with_open(self._open).with_grouping(self._by_state)        # panes appear under a split tab only when it is open: nothing moves under the pointer by itself
        self.full = snap                         # the unfiltered view; self.snap is what the `/` search leaves of it
        self.snap = snap.with_query(self.query) if self.query else snap
        snap = self.snap
        self._clear_pointer_hover()              # row indices changed under it
        if not snap.rows:
            self._request_preview()
            self.draw_screen()
            return
        if self._first:
            self._first = False
            self.sel = next((i for i, r in enumerate(snap.rows) if r.current), 0)
        elif keep is not None:
            self.sel = next((i for i, r in enumerate(snap.rows) if r.tab_id == keep),
                            min(self.sel, len(snap.rows) - 1))
        self._clamp(keep_scroll=True)
        if hovered:
            pane = next((i for i, p in enumerate(snap.rows[self.sel].pane_rows) if p.win_id == hovered), -1)
            if pane >= 0:
                self._hover_pane = (self.sel, pane)
        # A slow same-pane read must be allowed to finish before periodic refresh
        # invalidates it; actual selection changes still submit a new generation.
        self._request_preview(force=not self._preview_inflight)
        self.draw_screen()
        self._schedule_spin()

    # ---- working glyph: one redraw per step, only while something is working ----
    def _schedule_spin(self) -> None:
        if self._deckpx_on():                    # the spinner is a kitty animation; a timer here would spend idle CPU
            return
        if getattr(self, "_spin_pending", False) or not self._alive or getattr(self, "_view", "agents") != "agents":
            return
        if self._motion() and any(r.status == "working" for r in self.snap.rows):
            self._spin_pending = True
            # one redraw per step of the working glyph (kittymux_agents.SPINNER_FPS, every 3 s): a 10 Hz redraw here repainted
            # an unchanged screen and kept this kitty at about a quarter of a core while any agent worked
            self.asyncio_loop.call_later(1.0 / kittymux_agents.SPINNER_FPS, self._spin)

    def _motion(self) -> bool:
        """The `motion` switch, read at most once a second (a stat per frame would cost more than the frame)."""
        now = time.monotonic()
        if now - getattr(self, "_motion_at", -9.0) >= 1.0:
            self._motion_at = now
            try:
                self._motion_on = kittymux_features.enabled("motion", str(_state_dir()))
            except Exception:
                self._motion_on = True
        return self._motion_on

    def _spin(self) -> None:
        self._spin_pending = False
        if self._alive and getattr(self, "_view", "agents") == "agents" and self._motion() and any(r.status == "working" for r in self.snap.rows):
            self.draw_screen()
            self._schedule_spin()

    def _request_preview(self, force: bool = False, delay: bool = False) -> None:
        if not self._alive:
            return
        if not self.snap.rows:
            if self._preview_timer is not None:
                self._preview_timer.cancel()
                self._preview_timer = None
            self._preview_rects = ()
            self._preview_worker.invalidate()
            self._preview_inflight = False
            self.preview_for = 0
            self._preview_pid = 0
            self.preview = []
            return
        if self._deckpx_on() and self.screen_size.cols < 64:
            # the narrow pixel list shows no preview (the pane already shows its prompt): fetch none, and drop one already on its way
            if self._preview_timer is not None:
                self._preview_timer.cancel()
                self._preview_timer = None
            self._preview_worker.invalidate()
            self._preview_inflight = False
            self.preview = []
            return
        r = self.snap.rows[self.sel]
        row, pane = self._hover_pane
        wid = r.pane_rows[pane].win_id if row == self.sel and 0 <= pane < len(r.pane_rows) else r.win_id
        pid = int(getattr(r, "kitty_pid", 0) or 0)
        key = (pid, wid)
        cur = (getattr(self, "_preview_pid", 0), self.preview_for)
        if key == cur and not force:
            return
        if self._preview_timer is not None:
            self._preview_timer.cancel()
            self._preview_timer = None
        if key != cur:
            self._preview_worker.invalidate()
            self.preview = []
            self._preview_rects = ()
        self._preview_pid = pid
        self.preview_for = wid
        self._preview_inflight = True
        request = (wid, self.screen_size.rows, getattr(r, "source_tab_id", 0) or r.tab_id, r.panes > 1, pid)
        if delay:
            self._preview_timer = self.asyncio_loop.call_later(0.15, self._submit_preview, request)
        else:
            self._submit_preview(request)

    def _submit_preview(self, request):
        self._preview_timer = None
        if self._alive and (request[4], request[0]) == (getattr(self, "_preview_pid", 0), self.preview_for):
            self._preview_worker.submit(request)

    def _fetch_preview(self, request) -> list:
        wid, rows_n, tab_id, split, pid = request
        try:
            txt = _rc_for_kitty(pid, "get-text", "--extent", "screen", "--match", f"id:{wid}")
        except Exception:
            txt = ""
        lines = txt.rstrip().splitlines()
        lines = lines[-max(4, rows_n - 4):] if lines else ["(empty pane)"]
        if split:
            try:
                snap = json.loads(_rc_for_kitty(pid, "kitten", str(Path(deck.__file__).resolve().parent / "pane-snapshot.py"), str(tab_id)))
                return {"lines": lines, "rects": (snap or {}).get("rects", [])}
            except (ValueError, TypeError):
                pass
        return lines

    def _apply_preview(self, generation: int, lines: list) -> None:
        if self._alive and self._preview_worker.is_current(generation):
            self._preview_inflight = False
            self._preview_rects = tuple(tuple(r) for r in lines.get("rects", [])) if isinstance(lines, dict) else ()
            self.preview = (lines["lines"] if isinstance(lines, dict) else lines) or ["(empty pane)"]
            self.draw_screen()

    # ---- keyboard grab: a summoned panel (exclusive focus) gives the keys back when you are done ----
    def _summoned(self) -> bool:
        if not _PANEL:
            return False
        try:
            return kittymux_panelfocus.parse_mode((_state_dir() / "panel-mode").read_text()) == kittymux_panelfocus.SUMMONED
        except OSError:
            return False

    def _release_grab(self) -> None:
        """Hand the keyboard back (`mux-panel dock`), detached: it is a remote-control call and must never block the UI."""
        if not self._summoned():
            return
        root = Path(deck.__file__).resolve().parent.parent
        try:
            subprocess.Popen([str(root / "bin" / "mux-panel"), "dock"], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                             stderr=subprocess.DEVNULL, start_new_session=True)
        except OSError:
            pass

    def _take_view_request(self) -> None:
        """`kittymux settings open` asks the running panel to show a view by writing its name to `panel-view`: take it once and show it."""
        req = _state_dir() / "panel-view"
        try:
            name = req.read_text().strip()
            req.unlink()
        except OSError:
            return
        if name == "features":
            name = "settings"
        if name in ("agents", "usage", "inbox", "settings") and name != getattr(self, "_view", "agents"):
            self._set_view(name)

    def _schedule(self) -> None:
        if self._alive:
            self.asyncio_loop.call_later(_REFRESH_EVERY, self._tick)

    def _tick(self) -> None:
        if not self._alive:
            return
        if getattr(self, "_view", "agents") == "usage":
            self._request_usage()
        if _PANEL:
            self._take_view_request()
        if getattr(self, "_view", "agents") == "settings":
            self._request_rex_summary()
            self.draw_screen()                         # a flag file changed by `kittymux settings` or another panel shows here within a tick
        if _PANEL:
            summoned = self._summoned()
            if summoned and not getattr(self, "_was_summoned", False):
                self._last_key = time.monotonic()       # the idle clock starts when the summon does, not at the last key of an earlier visit
            self._was_summoned = summoned
            if kittymux_panelfocus.should_dock("summoned" if summoned else "docked", getattr(self, "_last_key", time.monotonic()), time.monotonic(),
                                               kittymux_panelfocus.idle_limit(os.environ.get("KITTYMUX_PANEL_IDLE_S"))):
                self._last_key = time.monotonic()      # one try per idle period; a failed dock tries again after another one
                self._release_grab()
        self._request_refresh()
        self._schedule()

    # ---- layout -----------------------------------------------------------
    def _geom(self):
        cols, rows = self.screen_size.cols, self.screen_size.rows
        bar_w = 36 if cols >= 64 else cols
        if self._can_drag():
            bar_w = min(bar_w, cols - 1)          # the last column is the resize handle
        return cols, rows, bar_w

    def _can_drag(self) -> bool:
        return _PANEL and bool(_PANEL_SOCK) and _PANEL_EDGE == "left"

    def _drawer_rows(self) -> int:
        """A narrow deck (the docked panel) has no room for a preview column, so it gets a drawer under the
        list instead: the hovered tab/pane's screen, like a link preview. 0 when the window is wide or short."""
        cols, rows = self.screen_size.cols, self.screen_size.rows
        return min(13, rows // 3) if cols < 64 and rows >= 24 else 0

    def _avail(self) -> int:
        return max(1, self.screen_size.rows - 3 - self._drawer_rows())   # 2 header lines + 1 footer line + the drawer

    def _clamp(self, *, keep_scroll: bool = False) -> None:
        n = len(self.snap.rows)
        self.sel = max(0, min(self.sel, n - 1)) if n else 0
        if not keep_scroll:
            self._user_scrolled = False
            self._px_user_scrolled = False
        if keep_scroll and getattr(self, "_user_scrolled", False):
            items = self._display_items()
            self.scroll = max(0, min(self.scroll, max(0, len(items) - 1)))
        else:
            self.scroll = deck.ensure_visible(self.snap.items, self.scroll, self.sel, self._avail())

    # ---- drawing ----------------------------------------------------------
    def _seg(self, text, fg=None, bg=None, bold=False, dim=False) -> str:
        return styled(kittymux_place.clean_line(text), fg=_C(fg) if fg is not None else None,
                      bg=_C(bg) if bg is not None else None, bold=bold, dim=dim)

    def _line(self, parts: list, width: int, bg: int) -> str:
        """parts: [(text, fg, bold)] → exactly `width` cells with row bg."""
        out, used = "", 0
        for text, fg, bold in parts:
            room = width - used
            if room <= 0:
                break
            t = deck.fit(text, room, _cells)
            out += self._seg(t, fg=fg, bg=bg, bold=bold)
            used += _cells(t)
        if used < width:
            out += self._seg(" " * (width - used), bg=bg)
        return out

    def _row_lines(self, r, selected: bool, bar_w: int) -> tuple[str, str]:
        home = os.path.expanduser("~")
        animate = self._motion()
        return (self._ansi(kittymux_agentsview.title_row(self.kit, r, selected, False, bar_w, animate)),
                self._ansi(kittymux_agentsview.context_row(self.kit, r, selected, False, bar_w, home,
                                                            (r.tab_id in (self._open or ())) if len(r.pane_rows) >= 2 else None)))

    def _pane_line(self, r, j: int, bar_w: int, hovered: bool) -> str:
        return self._ansi(kittymux_agentsview.pane_row(self.kit, r, j, hovered, bar_w, self._motion()))

    # ---- the pixel panel covers the cell bar (kittymux_layout.cover) ----------
    # When the panel lists one kitty, the pixel list repeats that kitty's bar, so the bar is hidden; with several kitties no bar is hidden.
    # Tied to the panel's pixel MODE, not the view on screen: flipping to Usage must not resize the user's panes. Settled for
    # COVER_SETTLE_S so a burst (a probe, a switch toggled twice) is one reload. A killed panel is undone by `mux-panel stop`
    # and by the scanner's sweep in the watched kitty.
    COVER_SETTLE_S = 0.8

    def _cover_target(self) -> int:
        try:
            pid = int(os.environ.get("KITTYMUX_TARGET_PID", "0")) if (_PANEL and _TARGET) else 0
        except ValueError:
            return 0
        rows = getattr(getattr(self, "snap", None), "rows", []) or []
        if rows and all(getattr(r, "kitty_pid", 0) in (0, pid) for r in rows):
            return pid          # one kitty: the pixel panel really is that bar's copy
        return 0                # several kitties: no single bar is the same list, so none is hidden

    def _want_cover(self) -> bool:
        """Cover while this panel can draw the pixel list: the switch on (read live, so turning it off in Settings gives the bar back at
        once), the graphics probe answered, and the last Agents draw fitted in pixels (a panel too small falls back to cells)."""
        if self._cover_target() <= 0:
            return False
        try:
            on = self._deckpx_enabled()
        except Exception:
            on = False
        return (on and getattr(self, "_gfx", None) == "ok" and bool(getattr(self, "_px_fits", False))
                and kittymux_layout.cover_switch_on(str(_state_dir())))

    def _sync_cover(self) -> None:
        want = self._want_cover()
        if want == getattr(self, "_cover_want", False):
            return
        self._cover_want = want
        handle = getattr(self, "_cover_timer", None)
        if handle is not None:
            handle.cancel()
        try:
            self._cover_timer = self.asyncio_loop.call_later(self.COVER_SETTLE_S, self._apply_cover)
        except Exception:
            self._cover_timer = None
            self._apply_cover()

    def _apply_cover(self) -> None:
        self._cover_timer = None
        pid = self._cover_target()
        prev = getattr(self, "_covered_pid", 0)
        want = bool(getattr(self, "_cover_want", False) and self._alive)
        if pid <= 0 or not want:
            target = prev if prev > 0 else pid
            if target <= 0:
                return
            try:
                changed = kittymux_layout.uncover(str(_state_dir()), target, os.getpid())
            except Exception:
                _log_error()
                self._cover_want = None                  # unknown: the next draw tries again
                return
            self._covered_pid = 0
            if changed:
                self._reload_target()
            return
        try:
            changed = kittymux_layout.cover(str(_state_dir()), pid, os.getpid())
        except Exception:
            _log_error()
            self._cover_want = None                  # unknown: the next draw tries again
            return
        self._covered_pid = pid
        if changed:
            self._reload_target()

    def _drop_cover(self) -> None:
        handle = getattr(self, "_cover_timer", None)
        if handle is not None:
            handle.cancel()
        self._cover_timer = None
        self._cover_want = False
        pid = getattr(self, "_covered_pid", 0) or self._cover_target()
        self._covered_pid = 0
        try:
            if pid > 0 and kittymux_layout.uncover(str(_state_dir()), pid, os.getpid()):
                self._reload_target()
        except Exception:
            _log_error()

    def _reload_target(self) -> None:
        """Re-read the watched kitty's config (its layout geninclude prints the cover). Never waits: the UI stays live."""
        try:
            subprocess.Popen(["kitty", "@", "--to", _TARGET, "load-config"], stdin=subprocess.DEVNULL,
                             stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
        except Exception:
            _log_error()

    # ---- pixel Agents list (opt-in `deckpx`; the cell list below is unchanged) ----
    def _pxmods(self):
        cached = getattr(self, "_px_mods", None)
        if cached is False:
            return None
        if cached:
            return cached
        try:
            # kitty replaces sys.path after the kitten loads, so a later import would miss the repo
            for _d in (_CONFIG_DIR, _source_dir()):
                if _d and _d not in sys.path:
                    sys.path.insert(0, _d)
            import kittymux_deckadapt
            import kittymux_deckpx
            import kittymux_decktransport
            self._px_mods = (kittymux_deckpx, kittymux_deckadapt, kittymux_decktransport)
        except Exception:
            _log_error()
            try:
                here = _source_dir()
                _log_line("deckpx path " + repr(sys.path[:6]))
                _log_line("deckpx source " + here + " exists=" + str(os.path.exists(os.path.join(here, "kittymux_deckadapt.py"))))
            except Exception:
                _log_error()
            self._px_mods = False
            return None
        return self._px_mods

    def _deckpx_enabled(self) -> bool:
        try:
            on = kittymux_switches.enabled("deckpx", str(_state_dir()))
        except Exception:
            on = False
        if on and not getattr(self, "_px_switch", False) and getattr(self, "_gfx", None) == "no":
            self._gfx = None                         # turned back on: ask the terminal once more
        self._px_switch = on
        return on

    def _deckpx_on(self) -> bool:
        return bool(getattr(self, "_px_active", False)) and getattr(self, "_view", "agents") in ("agents", "usage", "inbox") and not self._help

    def _draw_panel_px(self) -> bool:
        """Usage and Inbox share Agents' probe, resource cache, transport and teardown."""
        if not self._deckpx_enabled() or getattr(self, "_usage_overlay", False):
            return False                             # the Usage overlay is a cell card sized to what it holds (_draw_usage_overlay_body)
        mods = self._pxmods()
        if not mods:
            return False
        if self._gfx is None:
            self._gfx_probe()
            return False
        if self._gfx != "ok":
            return False
        import kittymux_panelpx as panelpx
        deckpx, _adapt, transport = mods
        cols, rows_n, _bar_w = self._geom()
        cw, ch = self.screen_size.cell_width or 1, self.screen_size.cell_height or 1
        width, height = self._body_width(cols) * cw, max(0, (rows_n - 1) * ch)
        self._px_fits = width >= 140 and height >= panelpx.HEADER_END + panelpx.FOOTER_H + 40
        if not self._px_fits:
            return False
        self._px_w, self._px_h = width, height
        view = self._view
        resources = getattr(self, "_px_res", None) or deckpx.Resources()
        self._px_res = resources
        scroll = self._panelpx_scroll[view]
        room = height - panelpx.HEADER_END - panelpx.FOOTER_H
        items = self._inbox_items() if view == "inbox" else []
        if view == 'inbox':
            self._inbox_sel = max(0, min(self._inbox_sel, len(items) - 1))
        selected = items[self._inbox_sel].get("id") if items else None
        now = time.time()
        notice = self._inbox_notice_live() if view == "inbox" else None
        def render(offset):
            if view == "usage":
                return panelpx.usage(self._usage_data, self._usage_history, self._usage_sel, self.pal, width, height,
                                     now=now, details=self._usage_details, scroll=offset,
                                     hover=self._panelpx_hover, resources=resources)
            return panelpx.inbox(self._inbox, self._inbox_filter, selected, self.pal, width, height,
                                 now=now, expanded=self._inbox_expanded, scroll=offset,
                                 hover=self._panelpx_hover, undo=self._undo_live(), notice=notice, resources=resources)
        # Snapshot signatures retain values, not mutable dictionaries owned by the collector.
        sig = (view, width, height, repr(self.pal), repr(self._usage_data if view == "usage" else self._inbox),
               repr(self._usage_history) if view == "usage" else self._inbox_filter,
               self._usage_sel if view == "usage" else selected, self._usage_details if view == "usage" else self._inbox_expanded,
               self._panelpx_hover, self._undo_live(), notice, int(now // 60), scroll)
        result = None
        if sig != self._px_sig or self._px is None:
            result = render(scroll)
            follow = (view, selected, self._inbox_expanded, width, height)
            if view == "inbox" and follow != self._panelpx_follow and result.selected_bounds:
                top, bottom = result.selected_bounds
                scroll = top if bottom - top > room or top < scroll else bottom - room if bottom > scroll + room else scroll
            self._panelpx_follow = follow
            scroll = max(0.0, min(scroll, max(0, result.content_height - room)))
            if scroll != self._panelpx_scroll[view]:
                result = render(scroll)
            self._panelpx_scroll[view] = scroll
            self._px_cancel_fade()
            self._px_step_stop()
            self._px_last = None
        self._foot_y, self._foot_regions = -1, []
        self.write(set_cursor_position(0, 0) + self._tabs_line(self._body_width(cols)))
        blank = self._seg(" " * self._body_width(cols), bg=self.pal.bar)
        for y in range(1, rows_n):
            self.write(set_cursor_position(0, y) + blank)
        self._draw_handle(cols, rows_n)
        if result is not None:
            if self._px is None:
                self._px = transport.Graphics(_PxOut(self), "auto")
            self._px.clear_spinner()
            surf = result.surface
            self._px.show(transport.rgba_of(surf), surf.get_width(), surf.get_height(), col=1, row=2, z=1)
            self._px_hits = result.hits
            self._px_sig = sig
        self._px_active = True
        self.flush()
        return True

    def _panelpx_click(self, mouse_event) -> None:
        hit = self._px_hit(mouse_event)
        if not hit:
            return
        kind, value = hit
        if kind == "key":
            self._press(value)
        elif kind == "provider" and self._view == "usage":
            self._usage_sel, self._usage_scroll = int(value), 0
            self._panelpx_scroll["usage"] = 0.0
            self.draw_screen()
        elif self._view == "inbox":
            if kind == "filter":
                self._inbox_filter, self._inbox_sel = value, 0
                self._panelpx_scroll["inbox"] = 0.0
                self.draw_screen()
                return
            items = self._inbox_items()
            index = next((i for i, e in enumerate(items) if e.get("id") == value), None)
            if index is None:
                return                                      # an event removed after drawing is not a different row
            self._inbox_sel = index
            if kind in ("jump", "dismiss", "allow", "deny"):
                self._inbox_act(kind, index)
            elif kind == "expand":
                self._inbox_key("D", False)
            else:
                self.draw_screen()

    def _px_clear(self) -> None:
        gfx = getattr(self, "_px", None)
        self._px_active = False
        self._px_hot_key = None
        self._px_sig = None
        self._px_hits = []
        self._px_last = None
        self._px_cancel_fade()
        self._px_step_stop()
        if gfx is None:
            return
        self._px = None
        try:
            gfx.close()
        except Exception:
            _log_error()

    def _clear_pointer_hover(self) -> None:
        self._hover_pane = (-1, -1)
        self._px_hover = None
        self._px_hpane = None

    def _gfx_probe(self) -> None:
        self._gfx = "wait"
        self.write("\x1b_Ga=q,i=999,f=24,s=1,v=1;AAAA\x1b\\")
        try:
            self.asyncio_loop.call_later(0.7, self._gfx_timeout)
        except Exception:
            self._gfx = "no"

    def _gfx_timeout(self) -> None:
        if getattr(self, "_gfx", None) == "wait":
            self._px_note("graphics probe timed out")
            self._gfx = "no"
            if self._alive:
                self.draw_screen()

    def _gfx_reply(self, apc) -> None:
        mods = self._pxmods()
        if not mods:
            return
        verdict = mods[1].graphics_verdict(apc, False)
        if verdict == "wait":
            return
        if verdict == "no" and getattr(self, "_gfx", None) != "wait":
            return
        self._gfx = verdict
        if verdict == "ok" and self._alive:
            self.draw_screen()

    def _px_note(self, msg: str) -> None:
        if getattr(self, "_px_noted", False):
            return
        self._px_noted = True
        _log_line("deckpx: " + msg)

    def _px_host(self) -> str:
        host = getattr(self, "_px_host_name", "")
        if not host:
            import socket
            host = ((os.environ.get("KITTYMUX_HOST") or socket.gethostname()).split(".")[0] or "this machine")   # KITTYMUX_HOST: a recording
            self._px_host_name = host
        return host

    def _px_frames(self, deckpx, transport, pal):
        """The working ring's STEP_FRAMES arcs, made once per colour: kitty steps them every STEP_MS, so at rest nothing runs."""
        if getattr(self, "_px_spin_key", None) != (pal.working, pal.bar):
            size, surfs = deckpx.ring_frames(pal, 1)
            self._px_spin_key, self._px_spin_frames = (pal.working, pal.bar), (size, [transport.rgba_of(f) for f in surfs])
        return self._px_spin_frames

    def _px_inside(self, mouse_event) -> bool:
        ch = self.screen_size.cell_height or 1
        return ch <= mouse_event.pixel_y < ch + getattr(self, "_px_h", 0) and 0 <= mouse_event.pixel_x < getattr(self, "_px_w", 0)

    def _px_hit(self, mouse_event):
        mods = self._pxmods()
        if not mods:
            return None
        ch = self.screen_size.cell_height or 1
        return mods[0].hit_at(self._px_hits, mouse_event.pixel_x, mouse_event.pixel_y - ch)

    def _draw_agents_chrome(self, cols, rows_n, bar_w) -> None:
        """Tab strip (or the search line), and the preview column on a wide window. The list, its key hints and the
        bottom are the image: no cell footer and no preview drawer under it."""
        p, w, snap = self.pal, self.write, self.snap
        self._foot_y, self._foot_regions = -1, []
        if self.searching or self.query:
            total = len(self.full.rows) if self.full is not None else len(snap.rows)
            line = [(" / ", p.accent, True), (self.query, p.text, True), ("▏" if self.searching else "", p.accent, False),
                    (f"   {len(snap.rows)}/{total}", p.faint, False)]
            w(set_cursor_position(0, 0) + self._line(line, bar_w, p.surface))
        else:
            w(set_cursor_position(0, 0) + self._tabs_line(bar_w))
        blank = self._seg(" " * bar_w, bg=p.bar)
        for yy in range(1, rows_n):
            w(set_cursor_position(0, yy) + blank)
        if cols >= 64:
            px = bar_w + 2
            pw = cols - px - 1
            for y2 in range(rows_n):
                w(set_cursor_position(bar_w, y2) + self._seg("▕", fg=p.line, bg=p.bar))
                w(set_cursor_position(bar_w + 1, y2) + " " * (cols - bar_w - 1))
            if snap.rows:
                r = snap.rows[self.sel]
                row, pane = self._hover_pane
                pd = r.pane_rows[pane] if row == self.sel and 0 <= pane < len(r.pane_rows) else None
                if pd is None and self.preview_for:
                    pd = next((c for c in r.pane_rows if c.win_id == self.preview_for), None)
                who = pd.title if pd else r.title
                w(set_cursor_position(px, 0) + self._seg(
                    deck.fit(f"{who or 'pane'} · {_short_home(pd.cwd if pd else r.cwd)}", pw, _cells), fg=p.faint))
                drawing = deck.numbered_layout(self._preview_rects, min(32, pw), min(10, max(5, r.panes * 3 + 1)), self.preview_for) if {rect[0] for rect in self._preview_rects} == {child.win_id for child in r.pane_rows} else []
                body = drawing + ([f"{r.panes} panes · [{next((i + 1 for i, child in enumerate(r.pane_rows) if child.win_id == self.preview_for), 1)}] preview"] if drawing else []) + self.preview
                for j, ln in enumerate(body[:rows_n - 2]):
                    w(set_cursor_position(px, j + 2) + self._seg(deck.fit(ln, pw, _cells), fg=p.muted))
        self._draw_handle(cols, rows_n)

    # the Agents view's key hints, most useful first (a narrow panel drops them from the right); the pixel list draws them itself
    _AGENT_KEYS = (("\u23ce", "jump", "ENTER"), ("/", "find", "/"), ("a", "join", "A"), ("t", "detach", "T"))

    def _draw_agents_px(self) -> bool:
        if not self._deckpx_enabled():
            return False
        mods = self._pxmods()
        if not mods:
            self._px_note("pixel modules did not import")
            return False
        deckpx, adapt, transport = mods
        if getattr(self, "_gfx", None) is None:
            self._gfx_probe()
            return False
        if self._gfx == 'wait':
            return False                       # normal startup; leave the warning slot for an actual timeout/failure
        if self._gfx != "ok":
            self._px_note(f"graphics probe is {self._gfx}")
            return False
        cols, rows_n, bar_w = self._geom()
        ss = self.screen_size
        cw, ch = ss.cell_width or 1, ss.cell_height or 1
        # the image runs from under the tab strip to the bottom: the key hints are its own pixels, and there is no preview
        # drawer (the pane already shows its prompt)
        px_w = min(getattr(ss, "width", 0) or bar_w * cw, bar_w * cw)
        px_h = max(0, (rows_n - 1) * ch)
        self._px_w, self._px_h = px_w, px_h
        self._px_fits = not (px_w < 40 or px_h < deckpx.HEADER_END + 40)
        if not self._px_fits:
            return False
        snap = self.snap
        model = adapt.to_model(snap, self.sel, self._hover_pane, self._px_host(), snap.current_session or self._px_host(),
                               project_of=self._collector.project_cached, rex_sessions=self._rex_local_sessions())
        self._px_model = model
        items = deckpx.body_items(model)
        keys = [(k, label) for k, label, _t in self._AGENT_KEYS]
        view_h = deckpx.body_bottom(px_h, keys) - deckpx.HEADER_END
        key = (self.sel, self._hover_pane)
        scroll = getattr(self, "_px_scroll", 0.0)
        if key != getattr(self, "_px_sel_key", None):
            if not getattr(self, "_px_user_scrolled", False):
                target = adapt.selected_target(model)
                if target:
                    scroll = deckpx.scroll_to_item(items, scroll, view_h, target[0], target[1])
            self._px_sel_key = key
        scroll = deckpx.clamp_scroll(scroll, deckpx.content_height(model), view_h)
        self._px_scroll = scroll
        frame = deckpx.Frame(hover=self._px_hover, hover_pane=self._px_hpane, scroll=scroll,
                             hot_key=getattr(self, "_px_hot_key", None))
        motion = self._motion()
        working = any(a.state == "working" or any(c.state == "working" for c in a.children) for a in model.agents) or any(s.state == "working" for s in model.spaces)
        tokens = (self.pal.bg, self.pal.fg, self.pal.bar, self.pal.accent, self.pal.working, self.pal.waiting,
                  self.pal.done, self.pal.alert, self.pal.text, self.pal.muted, self.pal.card, self.pal.card_hi)
        sig = (px_w, px_h, round(scroll, 1), frame.hover, frame.hover_pane, frame.hot_key, model, tokens, motion and working)
        self._draw_agents_chrome(cols, rows_n, bar_w)
        if sig != getattr(self, "_px_sig", None) or getattr(self, "_px", None) is None:
            hits: list = []
            slots: list = []
            resources = getattr(self, "_px_res", None) or deckpx.Resources()
            self._px_res = resources
            surf = deckpx.render(model, self.pal, px_w, px_h, 1, frame, hits=hits, resources=resources,
                                 spinners=slots if motion and working else None, keys=keys)
            if getattr(self, "_px", None) is None:
                self._px = transport.Graphics(_PxOut(self), "auto")
            states = _px_states(model)
            old = getattr(self, "_px_last", None)
            fade = (motion and old is not None and old[1] != states and old[0].get_width() == surf.get_width()
                    and old[0].get_height() == surf.get_height())
            self._px_last = (surf, states)
            if fade:
                # a state changed: cross-fade over ~FADE_MS in FADE_STEPS frames, then the real one. Hover and scroll never fade.
                self._px_fade(deckpx, transport, old[0], surf, slots)
            else:
                self._px_cancel_fade()
                self._px.show(transport.rgba_of(surf), surf.get_width(), surf.get_height(), col=1, row=2, z=1)
                self._px_place_rings(deckpx, transport, slots, cw, ch)
            self._px_hits = hits
            self._px_sig = sig
        self._px_active = True
        self.flush()
        return True

    def _px_place_rings(self, deckpx, transport, slots, cw, ch) -> None:
        if slots:
            size, frames = self._px_frames(deckpx, transport, self.pal)
            positions = [(round(cx - size / 2), round(cy + ch - size / 2)) for cx, cy, _r, _c in slots]
            self._px.spinner(frames, size, positions, (cw, ch), deckpx.STEP_MS, z=2)
            self._px_step_arm(deckpx)
        else:
            self._px.clear_spinner()
            self._px_step_stop()

    def _px_step_arm(self, deckpx) -> None:
        """One timer while a ring is placed: every STEP_MS it moves the rings a quarter turn. None at rest."""
        if getattr(self, "_px_step_handle", None) is None:
            self._px_step_handle = self.asyncio_loop.call_later(deckpx.STEP_MS / 1000.0, self._px_step_tick)

    def _px_step_stop(self) -> None:
        handle = getattr(self, "_px_step_handle", None)
        if handle is not None:
            handle.cancel()
        self._px_step_handle = None

    def _px_step_tick(self) -> None:
        self._px_step_handle = None
        mods = self._pxmods()
        gfx = getattr(self, "_px", None)
        if not self._alive or gfx is None or not mods or not gfx.spinner_ready:
            return
        deckpx = mods[0]
        self._px_step_n = (getattr(self, "_px_step_n", 0) + 1) % deckpx.STEP_FRAMES
        gfx.step(self._px_step_n + 1)
        self._px_step_arm(deckpx)

    def _px_cancel_fade(self) -> None:
        handle = getattr(self, "_px_fade_handle", None)
        if handle is not None:
            handle.cancel()
        self._px_fade_handle = None

    def _px_fade(self, deckpx, transport, old, new, slots) -> None:
        """Show old→new blends FADE_STEPS times, FADE_MS apart in all, then `new` with its rings. One short burst per
        state change: no timer outlives it."""
        self._px_cancel_fade()
        steps = max(1, deckpx.FADE_STEPS)
        gap = deckpx.FADE_MS / 1000.0 / (steps + 1)
        ss = self.screen_size
        cw, ch = ss.cell_width or 1, ss.cell_height or 1

        def step(k: int) -> None:
            self._px_fade_handle = None
            if not self._alive or getattr(self, "_px", None) is None or getattr(self, "_px_last", (None,))[0] is not new:
                return
            if k <= steps:
                blend = deckpx.crossfade(old, new, k / (steps + 1))
                self._px.show(transport.rgba_of(blend), blend.get_width(), blend.get_height(), col=1, row=2, z=1)
                if k == 1:
                    self._px.clear_spinner()
                self.flush()
                self._px_fade_handle = self.asyncio_loop.call_later(gap, step, k + 1)
                return
            self._px.show(transport.rgba_of(new), new.get_width(), new.get_height(), col=1, row=2, z=1)
            self._px_place_rings(deckpx, transport, slots, cw, ch)
            self.flush()

        step(1)

    def _px_click(self, mouse_event) -> None:
        hit = self._px_hit(mouse_event)
        model = getattr(self, "_px_model", None)
        mods = self._pxmods()
        if not hit or model is None or not mods:
            return
        kind, index = hit
        adapt = mods[1]
        if kind == "key":                                # a key hint does exactly what its key does
            token = self._AGENT_KEYS[index][2] if 0 <= index < len(self._AGENT_KEYS) else "?"
            self._press(token)
            return
        if kind == "search":
            self.searching = True
            self.draw_screen()
            return
        if kind == "space":
            return
        if kind == "needs":
            row, pane = adapt.first_waiting(model)
            if row < 0:
                return
            self.sel = row
            self._clear_pointer_hover()
            self.draw_screen()
            self._jump(row, pane)
            return
        rex_sid = adapt.hit_rex_session(model, kind, index)
        if rex_sid:
            self._open_rex_workspace(rex_sid)
            return
        row, pane = adapt.hit_target(model, kind, index)
        if row < 0:
            return
        if kind == "toggle":
            self._toggle_open(row)
            return
        self.sel = row
        if kind == "pane":
            self._hover_pane = (row, pane)
            self._px_hover, self._px_hpane = None, index
            self.draw_screen()
            self._jump(row, pane)
            return
        self._clear_pointer_hover()
        self.draw_screen()
        self._jump()

    def _px_move(self, mouse_event) -> None:
        if not self._px_inside(mouse_event):
            if self._px_hover is not None or self._px_hpane is not None or getattr(self, "_px_hot_key", None) is not None:
                self._px_hover = self._px_hpane = self._px_hot_key = None
                self.draw_screen()
            return
        hit = self._px_hit(mouse_event)
        hot = hit[1] if hit and hit[0] == "key" else None
        if hot != getattr(self, "_px_hot_key", None):     # the hint under the pointer lights up: a button before it is pressed
            self._px_hot_key = hot
            self.draw_screen()
            if hot is not None:
                return
        model = getattr(self, "_px_model", None)
        mods = self._pxmods()
        if not hit or model is None or not mods or hit[0] not in ("agent", "pane"):
            if self._px_hover is not None or self._px_hpane is not None:
                self._px_hover = self._px_hpane = None
                self.draw_screen()
            return
        kind, index = hit
        if kind == "agent" and mods[1].hit_rex_session(model, kind, index):
            if self._px_hover != index or self._px_hpane is not None or self._hover_pane != (-1, -1):
                self._px_hover, self._px_hpane, self._hover_pane = index, None, (-1, -1)
                self.draw_screen()
            return
        row, pane = mods[1].hit_target(model, kind, index)
        if row < 0:
            return
        if kind == "pane":
            hover, px_h, px_p = (row, pane), None, index
        else:
            hover, px_h, px_p = (-1, -1), index, None
        if row != self.sel or hover != self._hover_pane or px_h != self._px_hover or px_p != self._px_hpane:
            self.sel, self._hover_pane = row, hover
            self._px_hover, self._px_hpane = px_h, px_p
            self._request_preview(delay=True)
            self.draw_screen()

    @Handler.atomic_update
    def draw_screen(self) -> None:
        view = getattr(self, "_view", "agents")
        pixel = False
        if view in ("agents", "usage", "inbox") and not self._help and not (view == "usage" and getattr(self, "_usage_all", False)):
            try:
                pixel = bool(self._draw_agents_px() if view == "agents" else self._draw_panel_px())
            except Exception:
                _log_error()
                self._gfx = "no"
                self._px_clear()
        if not pixel:
            self._px_clear()
            self._tab_regions = []
        self._sync_cover()
        if pixel:
            return
        cols, rows_n, bar_w = self._geom()
        p = self.pal
        if self._help:
            self._draw_help(cols, rows_n, view)
            return
        if view == "usage":
            self._draw_usage(cols, rows_n)
            return
        if view == "inbox":
            self._draw_inbox(cols, rows_n)
            return
        if view == "settings":
            self._draw_settings(cols, rows_n)
            return
        w = self.write
        snap = self.snap
        # header: counts + hint
        waiting = sum(1 for r in snap.rows if deck.asks(r))          # a muted agent never counts as needing you
        working = sum(1 for r in snap.rows if r.status == "working")
        w(set_cursor_position(0, 0) + self._ansi(kittymux_agentsview.summary_row(self.kit, len(snap.rows), waiting, working, bar_w, self._motion())))
        if self.searching or self.query:
            total = len(self.full.rows) if self.full is not None else len(snap.rows)
            line = [(" / ", p.accent, True), (self.query, p.text, True), ("▏" if self.searching else "", p.accent, False),
                    (f"   {len(snap.rows)}/{total}", p.faint, False)]
            w(set_cursor_position(0, 1) + self._line(line, bar_w, p.surface))
        else:
            w(set_cursor_position(0, 1) + self._tabs_line(bar_w))
        # list (tabs + scrollable Persistent (Rex) section)
        avail = self._avail()
        y = 2
        blank = self._seg(" " * bar_w, bg=p.bar)
        items = self._display_items()
        self._rex_row_regions = []
        drawn = 0
        for off, it in deck.visible(items, self.scroll, avail):
            if it.kind == "header":
                w(set_cursor_position(0, y + off) + self._ansi(kittymux_agentsview.header_row(self.kit, it.label, it.count, it.current, bar_w, it.attn)))
                drawn = off + 1
            elif it.kind == "pane":
                w(set_cursor_position(0, y + off) + self._pane_line(
                    snap.rows[it.row], it.pane, bar_w, (it.row, it.pane) == self._hover_pane))
                drawn = off + 1
            elif it.kind == "rex":
                w(set_cursor_position(0, y + off) + self._ansi(
                    kittymux_agentsview.rex_row(
                        self.kit, it.label, it.rex_counts, it.rex_state, it.rex_attached,
                        it.rex_session == self._hover_rex_sid, bar_w, self._motion())))
                self._rex_row_regions.append((y + off, it.rex_session))
                drawn = off + 1
            else:
                l1, l2 = self._row_lines(snap.rows[it.row], it.row == self.sel, bar_w)
                w(set_cursor_position(0, y + off) + l1)
                w(set_cursor_position(0, y + off + 1) + l2)
                drawn = off + 2
        dr = self._drawer_rows()
        for yy in range(y + drawn, rows_n - dr):
            w(set_cursor_position(0, yy) + blank)
        shown = sum(1 for _o, it in deck.visible(items, self.scroll, avail) if it.kind in ("row", "rex"))
        hidden = sum(1 for it in items[self.scroll:] if it.kind in ("row", "rex")) - shown
        more = [kittymux_ui.S(f" +{hidden} more ", self.kit.ink(p.faint, p.bar, 3.0), p.bar)] if hidden > 0 else []
        self._foot_y = rows_n - 1 - dr
        # most useful first: a narrow panel drops buttons from the right
        w(set_cursor_position(0, self._foot_y) + self._footer(
            more, [("⏎", "jump", "ENTER"), ("/", "find", "/"), ("a", "join", "A"), ("t", "detach", "T")], bar_w))
        if not snap.rows and not self._rex_row_regions:
            for j, ln in enumerate(kittymux_agentsview.empty_rows(self.kit, bar_w, self.query)):
                w(set_cursor_position(0, 2 + j) + self._ansi(ln))
        if dr and snap.rows:                      # the preview drawer: what the hovered tab/pane shows right now
            r = snap.rows[self.sel]
            row, pane = self._hover_pane
            pd = r.pane_rows[pane] if row == self.sel and 0 <= pane < len(r.pane_rows) else None
            top = rows_n - dr
            w(set_cursor_position(0, top) + self._line([("─" * bar_w, p.line, False)], bar_w, p.bar))
            who = pd.title if pd else r.title
            w(set_cursor_position(0, top + 1) + self._line(
                [(" " + deck.fit(f"{who} · {_short_home(pd.cwd if pd else r.cwd)}", bar_w - 2, _cells), p.faint, True)], bar_w, p.bar))
            body = deck.tidy_preview(self.preview, dr - 2)
            for j in range(dr - 2):
                text = body[j] if j < len(body) else ""
                w(set_cursor_position(0, top + 2 + j) + self._line([(" " + text, p.muted, False)], bar_w, p.bar))
        # separator + preview
        if cols >= 64:
            px = bar_w + 2
            pw = cols - px - 1
            for y2 in range(rows_n):
                w(set_cursor_position(bar_w, y2) + self._seg("▕", fg=p.line, bg=p.bar))
                w(set_cursor_position(bar_w + 1, y2) + " " * (cols - bar_w - 1))
            if snap.rows:
                r = snap.rows[self.sel]
                row, pane = self._hover_pane
                pd = r.pane_rows[pane] if row == self.sel and 0 <= pane < len(r.pane_rows) else None
                if pd is None and self.preview_for:
                    pd = next((c for c in r.pane_rows if c.win_id == self.preview_for), None)
                who = pd.title if pd else r.title
                w(set_cursor_position(px, 0) + self._seg(
                    deck.fit(f"{who or 'pane'} · {_short_home(pd.cwd if pd else r.cwd)}", pw, _cells), fg=p.faint))
                drawing = deck.numbered_layout(self._preview_rects, min(32, pw), min(10, max(5, r.panes * 3 + 1)), self.preview_for) if {rect[0] for rect in self._preview_rects} == {child.win_id for child in r.pane_rows} else []
                body = drawing + ([f"{r.panes} panes · [{next((i + 1 for i, child in enumerate(r.pane_rows) if child.win_id == self.preview_for), 1)}] preview"] if drawing else []) + self.preview
                for j, ln in enumerate(body[:rows_n - 2]):
                    w(set_cursor_position(px, j + 2) + self._seg(deck.fit(ln, pw, _cells), fg=p.muted))
        self._draw_handle(cols, rows_n)
        self.flush()

    # ---- events -----------------------------------------------------------
    def _refilter(self) -> None:
        if self.full is None:
            return
        self.snap = self.full.with_query(self.query)
        self._clear_pointer_hover()
        self.sel = 0
        self._clamp()
        self._request_preview()
        self.draw_screen()

    def on_text(self, text: str, in_bracketed_paste: bool = False) -> None:
        """Typing while the `/` search is open: printable characters extend the query."""
        if not self.searching:
            return
        clean = "".join(ch for ch in text if ch.isprintable())
        if clean and len(self.query) < 60:
            self.query = (self.query + clean)[:60]
            self._refilter()

    def _search_key(self, k: str) -> bool:
        """Keys while the search is open. True when consumed."""
        n = len(self.snap.rows)
        if k == "ESCAPE":
            if self.query:
                self.query = ""
                self._refilter()
            else:
                self.searching = False
                self.draw_screen()
            return True
        if k == "BACKSPACE":
            self.query = self.query[:-1]
            self._refilter()
            return True
        if k == "ENTER":
            self.searching = False
            self._jump()
            return True
        if k in ("DOWN", "TAB"):
            self.sel = deck.step_row(self.sel, 1, n)
        elif k == "UP":
            self.sel = deck.step_row(self.sel, -1, n)
        else:
            return True                           # printable keys arrive through on_text
        self._clamp()
        self._request_preview()
        self.draw_screen()
        return True

    def on_key_event(self, key_event, in_bracketed_paste: bool = False) -> None:
        if key_event.type == EventType.RELEASE:   # press+release both arrive; act once
            return
        k = (key_event.key or "").upper()
        self._last_key = time.monotonic()
        if getattr(self, "_usage_overlay", False):
            self._usage_overlay_key(k)             # usage-only: u/i/s/? stay here, so one Esc still closes
            return
        if getattr(self, "_settings_card", False):
            mods = int(getattr(key_event, "mods", 0) or 0)
            if (k == "ESCAPE" and not self._settings_asking) or k == "Q" or (k == "C" and mods & 4):
                self.quit_loop()                   # one Esc closes the card (it has no other view to go back to)
            elif k not in ("A", "U", "I", "S", "?"):
                self._settings_key(k, bool(mods & 1))
            return
        view = getattr(self, "_view", "agents")
        if self._help:                                          # the `?` card: one keypress closes it, whatever the key
            self._help = False
            self.draw_screen()
            return
        if not self.searching and ((key_event.key or "") == "?" or getattr(key_event, "text", "") == "?" or ((key_event.key or "") == "/" and key_event.mods & 1)):
            self._help = True
            self.draw_screen()
            return
        if not self.searching and k == "U":
            self._set_view("agents" if view == "usage" else "usage")
            return
        if not self.searching and k == "I":
            self._set_view("agents" if view == "inbox" else "inbox")
            return
        if not self.searching and k == "S":
            self._set_view("agents" if view == "settings" else "settings")
            return
        if view == "usage":
            if k in ("A", "ESCAPE"):
                self._set_view("agents")
            elif k == "Q":
                self.quit_loop()
            elif k == "D":
                self._usage_details = not getattr(self, "_usage_details", False)
                self.draw_screen()
            elif k == "R":
                self._request_usage(force=True)
            elif k in ("LEFT", "H", "RIGHT", "L", "TAB") or (len(k) == 1 and k in "123456789"):
                self._usage_pick(k)
            elif k in ("J", "K", "UP", "DOWN", "PAGE_UP", "PAGE_DOWN"):
                delta = (-1 if k in ("K", "UP", "PAGE_UP") else 1) * (max(1, self.screen_size.rows - 3) if k.startswith("PAGE") else 1)
                if self._deckpx_on():
                    self._panelpx_scroll["usage"] = max(0.0, self._panelpx_scroll["usage"] + delta * self.screen_size.cell_height)
                else:
                    self._usage_scroll = max(0, self._usage_scroll + delta)
                self.draw_screen()
            return
        if view == "inbox":
            self._inbox_key(k, bool(key_event.mods & 1))
            return
        if view == "settings":
            self._settings_key(k, bool(key_event.mods & 1))
            return
        if self.searching:
            ch = getattr(key_event, "text", "") or (key_event.key if len(key_event.key or "") == 1 and not (key_event.mods & ~1) else "")
            if ch and k not in ("ESCAPE", "ENTER", "BACKSPACE", "TAB"):
                self.on_text(ch)                  # with kitty's keyboard protocol, typing arrives as key events with text
            else:
                self._search_key(k)
            return
        if (key_event.key or "") == "/":
            self.searching = True
            self.draw_screen()
            return
        if k == "ESCAPE" and self.query:          # a finished search stays applied until Esc clears it
            self.query = ""
            self._refilter()
            return
        if k in ("Q", "ESCAPE"):
            if not _PANEL or k == "Q":
                self.quit_loop()
            else:
                self._release_grab()
            return
        shifted = bool(key_event.mods & 1)
        n = len(self.snap.rows)
        if k in ("J", "DOWN", "TAB") and not (k == "J" and shifted):
            self.sel = deck.step_row(self.sel, 1, n)
        elif k in ("K", "UP") and not (k == "K" and shifted):
            self.sel = deck.step_row(self.sel, -1, n)
        elif k == "J" and shifted:
            self.sel = deck.step_group(self.snap.rows, self.sel, 1) if n else 0
        elif k == "K" and shifted:
            self.sel = deck.step_group(self.snap.rows, self.sel, -1) if n else 0
        elif k == "HOME":
            self.sel = 0
        elif k == "G" and not shifted:
            self._toggle_grouping()                    # Rex's "group by priority": by space <-> by state (Home is the first row)
            return
        elif k == "END" or (k == "G" and shifted):
            self.sel = max(0, n - 1)
        elif k == "M" and not shifted:
            self._toggle_mute(self.sel)
            return
        elif k == "ENTER":
            self._jump()
            return
        elif k in ("RIGHT", "L") and not shifted:
            self._toggle_open(self.sel, True)
            return
        elif k in ("LEFT", "H") and not shifted:
            self._toggle_open(self.sel, False)
            return
        elif k == "O" and not shifted:
            self._toggle_open(self.sel)
            return
        elif k == "A" and not shifted:
            self._absorb()
            return
        elif k == "T" and not shifted:
            self._promote()
            return
        else:
            return
        self._clear_pointer_hover()
        self._clamp()
        self._request_preview()
        self.draw_screen()

    # ---- drag the panel's inner edge to resize it ------------------------------
    def on_mouse_event(self, mouse_event) -> None:
        card = getattr(self, "_card", None) if (getattr(self, "_usage_overlay", False) or getattr(self, "_settings_card", False)) else None
        if card and not card[4]:
            ox, oy, cw, ch, _full = card
            inside = ox <= mouse_event.cell_x < ox + cw and oy <= mouse_event.cell_y < oy + ch
            if not inside:
                if mouse_event.type is MouseEventType.RELEASE and mouse_event.buttons & MouseButton.LEFT:
                    self.quit_loop()                   # a click beside a popover dismisses it
                elif getattr(self, "_foot_hot", None) is not None:
                    self._foot_hot = None
                    self.draw_screen()
                return
            cw_px, ch_px = self.screen_size.cell_width or 1, self.screen_size.cell_height or 1
            mouse_event = mouse_event._replace(cell_x=mouse_event.cell_x - ox - 1, cell_y=mouse_event.cell_y - oy,
                                               pixel_x=mouse_event.pixel_x - (ox + 1) * cw_px, pixel_y=mouse_event.pixel_y - oy * ch_px)
        if self._can_drag():
            cols = self.screen_size.cols
            over = deck.in_grab_zone(mouse_event.pixel_x // max(1, self.screen_size.cell_width), cols)
            if getattr(self, "_drag", False):
                # cell_x is clamped to the panel's own surface, so it can never say "wider";
                # the raw pixel position can (Wayland keeps delivering it during a drag)
                col = mouse_event.pixel_x // max(1, self.screen_size.cell_width)
                if mouse_event.type is MouseEventType.MOVE:
                    self._resize_panel(col)
                elif mouse_event.type is MouseEventType.RELEASE:
                    self._resize_panel(col, final=True)
                    self._drag = False
                    self.draw_screen()
                return
            if mouse_event.type is MouseEventType.PRESS and (mouse_event.buttons & MouseButton.LEFT) and over:
                self._drag = True
                self._throttle = deck.DragThrottle()
                self.draw_screen()
                return
            if mouse_event.type is MouseEventType.MOVE and over != getattr(self, "_handle_hot", False):
                self._handle_hot = over
                self._pointer("ew-resize" if over else "")     # the resize cursor, like a split border
                self.draw_screen()
        if getattr(self, "_usage_overlay", False) and mouse_event.buttons in (MouseButton.WHEEL_UP, MouseButton.WHEEL_DOWN):
            step = -3 if mouse_event.buttons == MouseButton.WHEEL_UP else 3
            self._usage_scroll = max(0, getattr(self, "_usage_scroll", 0) + step)
            self.draw_screen()
            return
        if self._deckpx_on() and not getattr(self, "_drag", False) and mouse_event.buttons in (MouseButton.WHEEL_UP, MouseButton.WHEEL_DOWN):
            cols = self.screen_size.cols
            over = self._can_drag() and deck.in_grab_zone(mouse_event.pixel_x // max(1, self.screen_size.cell_width), cols)
            if not over:
                step = -48 if mouse_event.buttons == MouseButton.WHEEL_UP else 48
                if self._view in ("usage", "inbox"):
                    self._panelpx_scroll[self._view] = max(0.0, self._panelpx_scroll[self._view] + step)
                else:
                    self._px_scroll = getattr(self, "_px_scroll", 0.0) + step
                    self._px_user_scrolled = True
                self.draw_screen()
                return
        if not self._deckpx_on() and getattr(self, "_view", "agents") == "agents" and not getattr(self, "_drag", False) and mouse_event.buttons in (MouseButton.WHEEL_UP, MouseButton.WHEEL_DOWN):
            items = self._display_items()
            if items:
                step = -2 if mouse_event.buttons == MouseButton.WHEEL_UP else 2
                self.scroll = max(0, min(self.scroll + step, max(0, len(items) - 1)))
                self._user_scrolled = True
                self.draw_screen()
                return
        super().on_mouse_event(mouse_event)

    def _pointer(self, shape: str) -> None:
        """Pointer-shape protocol (OSC 22): `=name` sets it, `=` alone puts the default back."""
        try:
            self.write(f"\x1b]22;={shape}\x1b\\")
            self.flush()
        except Exception:
            pass

    def _resize_panel(self, cell_x: int, final: bool = False) -> None:
        if not self._alive:
            return
        cols = deck.drag_columns(cell_x)
        if self._throttle.should_send(time.monotonic(), cols, final):
            self._resize_worker.submit((cols, final))

    def _perform_resize(self, request) -> None:
        cols, final = request
        try:
            r = subprocess.run(["kitten", "@", "--to", f"unix:{_PANEL_SOCK}", "resize-os-window",
                                "--action=os-panel", "--incremental", f"columns={cols}"],
                               capture_output=True, text=True, timeout=3)
            if r.returncode != 0 or os.environ.get("KITTYMUX_DEBUG"):
                _log_line(f"panel resize to {cols} rc={r.returncode} final={final} "
                          f"out={r.stdout.strip()[:100]!r} err={r.stderr.strip()[:200]!r}")
        except Exception:
            _log_error()
        finally:
            if final:
                try:
                    _state_dir().mkdir(parents=True, exist_ok=True, mode=0o700)
                    (_state_dir() / "panel-columns").write_text(str(cols))
                except OSError:
                    pass

    def _row_at(self, y: int) -> int:
        return deck.row_at(self._display_items(), self.scroll, self._avail(), y - 2)

    def _pane_at(self, y: int) -> tuple:
        return deck.pane_at(self._display_items(), self.scroll, self._avail(), y - 2)

    def _foot_hit(self, mouse_event):
        """(index, token) of the keycap under the pointer, else None."""
        if mouse_event.cell_y != getattr(self, "_foot_y", -1):
            return None
        for x0, x1, token, i in getattr(self, "_foot_regions", []):
            if x0 <= mouse_event.cell_x < x1:
                return i, token
        return None

    def on_mouse_move(self, mouse_event) -> None:
        if self._view in ("usage", "inbox") and self._deckpx_on():
            hot = self._px_hit(mouse_event) if self._px_inside(mouse_event) else None
            if hot != self._panelpx_hover:
                self._panelpx_hover = hot
                self._pointer("pointer" if hot else "")
                self.draw_screen()
            return
        hit = self._foot_hit(mouse_event)
        hot = hit[0] if hit else None
        if hot != getattr(self, "_foot_hot", None):
            self._foot_hot = hot                              # a keycap lights up under the pointer: it is a button before it is pressed
            self.draw_screen()
        if hit or getattr(self, "_view", "agents") != "agents":
            return
        if self._deckpx_on():
            self._px_move(mouse_event)
            return
        if mouse_event.cell_x >= self._geom()[2]:
            return
        rex_hit = next((sid for ry, sid in getattr(self, "_rex_row_regions", ()) if ry == mouse_event.cell_y), "")
        if rex_hit != getattr(self, "_hover_rex_sid", ""):
            self._hover_rex_sid = rex_hit
            self.draw_screen()
            if rex_hit:
                return
        idx = self._row_at(mouse_event.cell_y)
        hover = self._pane_at(mouse_event.cell_y) if idx < 0 else (-1, -1)
        if hover[0] >= 0:                                    # a child line: select its tab, preview THAT pane
            idx = hover[0]
        if idx >= 0 and (idx != self.sel or hover != self._hover_pane):
            self.sel, self._hover_pane = idx, hover
            self._request_preview(delay=True)
            self.draw_screen()

    def _row_under(self, mouse_event) -> int:
        """The tab row under the pointer in the Agents list (pixels or cells), else -1."""
        if mouse_event.cell_x >= self._geom()[2]:
            return -1
        if self._deckpx_on():
            hit = self._px_hit(mouse_event) if self._px_inside(mouse_event) else None
            model, mods = getattr(self, "_px_model", None), self._pxmods()
            if not hit or model is None or not mods or hit[0] not in ("agent", "pane", "toggle"):
                return -1
            return mods[1].hit_target(model, hit[0], hit[1])[0]
        row, _pane = self._pane_at(mouse_event.cell_y)
        return row if row >= 0 else self._row_at(mouse_event.cell_y)

    def on_click(self, mouse_event) -> None:
        x, y = mouse_event.cell_x, mouse_event.cell_y
        view = getattr(self, "_view", "agents")
        button = int(getattr(mouse_event, "buttons", 0) or 0)
        if button > 0 and button & int(getattr(MouseButton, "RIGHT", 4)):      # wheel "buttons" are negative
            # a right-click on a tab mutes (or unmutes) its agent, like `m`; it never jumps
            if view == "agents" and not self._help:
                row = self._row_under(mouse_event)
                if row >= 0:
                    self.sel = row
                    self._toggle_mute(row)
            return
        hit = self._foot_hit(mouse_event)
        if hit and not (self.searching and view == "agents"):
            self._press(hit[1])
            return
        if self._help:
            self._help = False
            self.draw_screen()
            return
        if not getattr(self, "_usage_overlay", False) and y == (0 if self._deckpx_on() else 1) and not self.searching:  # the tab strip: row 0 when the list is pixels, else under the summary
            for x0, x1, name in self._tab_regions:
                if x0 <= x < x1:
                    if name != view:
                        self._set_view(name)
                    return
            return
        if view in ("usage", "inbox") and self._deckpx_on():
            if self._px_inside(mouse_event):
                self._panelpx_click(mouse_event)
            return
        if view == "usage":
            scroll = self._usage_scroll
            for x0, x1, y0, y1, idx in self._usage_regions:
                if panelhit.hit_in_body(x, y, scroll, x0, x1, y0, y1):
                    self._usage_sel, self._usage_scroll = idx, 0
                    self.draw_screen()
                    return
            return
        if view == "settings":
            self._settings_click(x, y)
            return
        if view == "inbox":
            chips, cards, buttons = self._inbox_regions
            scroll = self._inbox_scroll
            for x0, x1, by, idx, act in buttons:
                if panelhit.hit_body_row(x, y, scroll, x0, x1, by):
                    self._inbox_sel = idx
                    self._inbox_act(act, idx)
                    return
            for x0, x1, filt in chips:
                if panelhit.hit_body_row(x, y, scroll, x0, x1, 0):
                    self._inbox_filter, self._inbox_sel = filt, 0
                    self.draw_screen()
                    return
            for y0, y1, idx in cards:
                if panelhit.hit_body_lines(y, scroll, y0, y1):
                    self._inbox_sel = idx
                    self.draw_screen()
                    return
            return
        if mouse_event.cell_x >= self._geom()[2]:
            return
        if self._deckpx_on() and self._px_inside(mouse_event):
            self._px_click(mouse_event)
            return
        rex_hit = next((sid for ry, sid in getattr(self, "_rex_row_regions", ()) if ry == y), "")
        if rex_hit:
            self._open_rex_workspace(rex_hit)
            return
        line_row, line = deck.row_line_at(self._display_items(), self.scroll, self._avail(), mouse_event.cell_y - 2)
        if line_row >= 0 and line == 1 and 1 <= x <= 3 and len(self.snap.rows[line_row].pane_rows) >= 2:
            self._toggle_open(line_row)                  # the ▸ / ▾ in front of the context line: open or close this tab's panes (it does not jump)
            return
        row, pane = self._pane_at(mouse_event.cell_y)
        if row >= 0:
            self.sel = row
            self._hover_pane = (row, pane) if pane >= 0 else (-1, -1)
            self._jump(row, pane)
            return
        idx = self._row_at(mouse_event.cell_y)
        if idx >= 0:
            self.sel = idx
            self._clear_pointer_hover()
            self._jump()

    def on_resize(self, new_size) -> None:
        self.screen_size = new_size
        self._px_clear()
        self._clamp()
        self.draw_screen()

    def _toggle_grouping(self) -> None:
        """`g`: the list by space (sessions, repos) or by state (Needs you -> Working -> Finished -> Idle). The selected tab stays selected."""
        keep = self.snap.rows[self.sel].tab_id if self.snap.rows else None
        self._by_state = not self._by_state
        _set_group_mode(self._by_state)
        if self.full is not None:
            self.full = self.full.with_grouping(self._by_state)
            self.snap = self.full.with_query(self.query) if self.query else self.full
        else:
            self.snap = self.snap.with_grouping(self._by_state)
        self._clear_pointer_hover()
        if keep is not None:
            self.sel = next((i for i, r in enumerate(self.snap.rows) if r.tab_id == keep), 0)
        self._px_scroll = 0.0
        self._clamp()
        self.draw_screen()

    def _kittymux_bin(self) -> str:
        root = Path(deck.__file__).resolve().parent.parent
        return str(root / "bin" / "kittymux")

    def _act_argv(self, argv: list) -> None:
        """Run a kittymux CLI action for a row of another kitty, off the UI thread; then release the grab."""
        def work() -> None:
            try:
                env = dict(os.environ)
                for key in ("KITTYMUX_TARGET", "KITTY_LISTEN_ON", "KITTY_PID", "KITTY_WINDOW_ID"):
                    env.pop(key, None)          # the row's own pid decides; never the panel's launch target
                subprocess.run([str(a) for a in argv], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL,
                               stderr=subprocess.DEVNULL, timeout=6, env=env, check=False)
            except Exception:
                _log_error()
            finally:
                self._post(self._after_action)
        threading.Thread(target=work, daemon=True).start()

    def _toggle_mute(self, row: int) -> None:
        """`m` or a right-click: mute (or unmute) the agents of that tab. Muted: listed with a bell-slash, no popup or bell, never "needs you"."""
        if not (0 <= row < len(self.snap.rows)):
            return
        r = self.snap.rows[row]
        want = not r.muted
        if _PANEL and getattr(r, "kitty_pid", 0):
            argvs = kittymux_paneltabs.mute_argvs(self._kittymux_bin(), r, want)
            if argvs:
                r.muted = want
                self._px_sig = None
                self.draw_screen()
                for argv in argvs:
                    self._act_argv(argv)
            return
        pid = _watched_kitty_pid()
        if pid <= 0:
            return
        ids = [p.win_id for p in r.pane_rows if p.agent] or list(r.win_ids or (r.win_id,))
        try:
            for wid in ids:
                kittymux_quiet.set_muted(str(_state_dir()), pid, wid, want)
        except OSError:
            _log_error()
            return
        for target in [r] + [p for p in r.pane_rows if p.win_id in ids]:
            target.muted = want                        # show it at once; the next collect agrees
        if not r.pane_rows:
            r.muted = want
        self._px_sig = None
        self.draw_screen()
        self._request_refresh()

    def _toggle_open(self, row: int, to=None) -> None:
        """Show or hide the panes of split tab `row`. Only a click on its ▸/▾ or →/←/o does this: hovering and an agent starting to ask never do."""
        if not (0 <= row < len(self.snap.rows)) or len(self.snap.rows[row].pane_rows) < 2:
            return
        tab = self.snap.rows[row].tab_id
        opened = tab in self._open
        want = (not opened) if to is None else bool(to)
        if want == opened:
            return
        (self._open.add if want else self._open.discard)(tab)
        self.full = self.full.with_open(self._open) if self.full is not None else None
        self.snap = self.snap.with_open(self._open)
        self._clear_pointer_hover()
        self.sel = next((i for i, r in enumerate(self.snap.rows) if r.tab_id == tab), self.sel)
        self._clamp()
        self._request_preview()
        self.draw_screen()

    def _act(self, *steps: tuple[str, ...], pid: int = 0) -> None:
        """Run remote-control steps for a deck action (promote, absorb, jump), then hand the keyboard back.

        In the docked panel the calls go over a socket with a 4 s timeout EACH and a join takes a moment: on the UI thread that froze every click and key
        for seconds after a pull. They run on a worker there. The overlay deck talks over its own tty channel, which only the loop thread may use, and it closes
        itself afterwards, so it runs them inline. The grab goes back afterwards in both cases: focus moved to another window, and an exclusive grab that stays
        up sends the user's next keys to the panel instead (up to IDLE_DOCK_S of 'my keyboard stopped working')."""
        if not _PANEL:
            for step in steps:
                _rc(*step)
            self.quit_loop()
            return

        def work() -> None:
            try:
                for step in steps:
                    _rc_for_kitty(pid, *step)
            except Exception:
                _log_error()
            finally:
                self._post(self._after_action)

        threading.Thread(target=work, daemon=True).start()

    def _after_action(self) -> None:
        if self._alive:
            self._release_grab()
            self._request_refresh()

    def _promote(self) -> None:
        """`t`: the hovered pane (else the tab's focused pane) of a split tab becomes its own tab — the keyboard/deck
        twin of dragging a pane's title bar onto the bar's empty space."""
        win = deck.promote_target(self.snap.rows, self.sel, self._hover_pane)
        if not win:
            return
        row = self.snap.rows[self.sel]
        self._act(("detach-window", "--match", f"id:{win}", "--target-tab", "new"), ("focus-window", "--match", f"id:{win}"),
                  pid=getattr(row, "kitty_pid", 0))

    def _absorb(self) -> None:
        """`a`: the selected tab's panes become splits of the tab you are in (reversible with
        ctrl+alt+shift+d on a pane). The emptied tab closes itself."""
        ids, target = deck.absorb_plan(self.snap.rows, self.sel)
        if not ids:
            return
        row = self.snap.rows[self.sel]
        here = next((r for r in self.snap.rows if r.current), None)
        pid = getattr(row, "kitty_pid", 0)
        if here is not None and pid and getattr(here, "kitty_pid", 0) not in (0, pid):
            return                      # a join cannot move panes between two kitty processes
        target = getattr(here, "source_tab_id", 0) or target if here is not None else target
        # One `detach-window` for every window splits the same pane again and again (7-column slivers). The join kitten places each pane next to its
        # old neighbour — the same mover `ctrl+alt+shift+j` uses, run from the selected tab's window so it moves THAT tab.
        self._act(("kitten", "--match", f"id:{ids[0]}", _JOIN_KIT, "--to", str(target), "--side", "auto"), ("focus-window", "--match", f"id:{ids[0]}"),
                  pid=pid)

    def _jump(self, row: int = -1, pane: int = -1) -> None:
        if not self.snap.rows:
            return
        r = self.snap.rows[self.sel if row < 0 else row]
        win = r.pane_rows[pane].win_id if 0 <= pane < len(r.pane_rows) else r.win_id
        if _PANEL and getattr(r, "kitty_pid", 0):
            argv = kittymux_paneltabs.jump_argv(self._kittymux_bin(), r, win)
            if argv:
                self._act_argv(argv)
            return
        steps = [("focus-tab", "--match", f"id:{r.tab_id}")]
        if win:
            steps.append(("focus-window", "--match", f"id:{win}"))
        self._act(*steps)


def _px_states(model) -> tuple:
    """What a cross-fade watches: each tab's and pane's state. Hover, scroll and selection are not in it."""
    return tuple((a.row, a.state, tuple(c.state for c in a.children)) for a in model.agents)


def _append_log(text: str) -> None:
    """Append to the error log, never letting it grow past 64 KB."""
    log = _state_dir() / "sidebar-kit-err.log"
    log.parent.mkdir(parents=True, exist_ok=True, mode=0o700)
    if log.exists() and log.stat().st_size > 64 * 1024:
        log.write_text("")
    fd = os.open(log, os.O_WRONLY | os.O_CREAT | os.O_APPEND, 0o600)
    with os.fdopen(fd, "a") as f:
        f.write(text)


def _log_line(text: str) -> None:
    try:
        _append_log(text + "\n")
    except Exception:
        pass


def _log_error() -> None:
    import traceback
    try:
        _append_log(traceback.format_exc())
    except Exception:
        pass


@kitten_ui(allow_remote_control=not _PANEL)   # panel mode talks to _TARGET over its socket
def main(args: list[str]) -> str:
    _RT.origin_args = list(args)
    _RT.usage_only = "--usage" in args
    _RT.settings_only = "--settings" in args
    loop = Loop()
    handler = Sidebar()
    try:
        loop.loop(handler)
    except UnicodeDecodeError as e:
        if not _split_write_on_exit(e):
            _log_error()
            raise
        try:
            _append_log("exit: kitty's loop could not decode a partly written redraw; the card closed anyway\n")
        except Exception:
            pass
    except Exception:
        _log_error()
        raise
    finally:
        handler.finalize()
    return ""


def _split_write_on_exit(e: UnicodeDecodeError) -> bool:
    """kitty's TUI loop keeps the rest of a partial os.writev, which can start inside a UTF-8 character, and decodes what is
    left when the loop has ended (`term_manager.extra_finalize = b''.join(self.write_buf).decode('utf-8')`): a UnicodeDecodeError
    there kills an exit that was already happening and leaves the card's window open (#80). Forgiven only when all of these hold,
    none of which needs kitty's source (frozen and .pyc-only builds have none):
      - the last frame is kitty's `loop` in kittens/tui/loop.py (or the frozen `kittens.tui.loop`);
      - that frame's `self.write_buf` is there and the bytes that failed are exactly its contents (no buffer: re-raised);
      - kitty's event loop has stopped (`self.asyncio_loop.is_running()` read and False), i.e. the loop is already finalising;
        no loop object, no callable is_running, or any error reading it: re-raised.
    When the source line is readable it must also be the extra_finalize one. The one assumption left: `loop` decodes write_buf
    exactly once, so these facts pin that line. Verified for kitty 0.49.0-0.51.1, and checked against the installed kitty by
    tests/test_sidebar.py KittyLoopGuardTests (run on every CI kitty), so a kitty that adds a second decode fails loudly."""
    import linecache
    tb = e.__traceback__
    while tb is not None and tb.tb_next is not None:
        tb = tb.tb_next
    if tb is None:
        return False
    frame, code = tb.tb_frame, tb.tb_frame.f_code
    where = code.co_filename.replace(os.sep, "/")
    if code.co_name != "loop" or not (where.endswith("kittens/tui/loop.py") or frame.f_globals.get("__name__") == "kittens.tui.loop"):
        return False
    me = frame.f_locals.get("self")
    buf = getattr(me, "write_buf", None)
    if not isinstance(buf, (list, tuple)):
        return False
    try:
        if b"".join(buf) != e.object:
            return False
    except TypeError:
        return False
    try:                                           # the loop's state must be read and say stopped: anything else re-raises
        if me.asyncio_loop.is_running() is not False:
            return False
    except Exception:
        return False
    line = linecache.getline(code.co_filename, tb.tb_lineno)
    return not line.strip() or "extra_finalize" in line


@result_handler()
def handle_result(args: list[str], answer: str, target_window_id: int, boss: BossType) -> None:
    pass
