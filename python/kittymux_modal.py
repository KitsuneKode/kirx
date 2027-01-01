"""One modal overlay per tab: pick the largest pane to host it, remember the origin pane for actions.

Pure helpers (no kitty imports); unit-tested in tests/test_modal.py."""
from __future__ import annotations

import base64
import re

MODAL_VAR = "kittymux_modal"
MODAL_KIND_VAR = "kittymux_modal_kind"


def marker(kind: str) -> str:
    """What this overlay writes to mark itself (OSC 1337 SetUserVar: no round trip to kitty)."""
    return "".join(f"\x1b]1337;SetUserVar={name}={base64.b64encode(value.encode()).decode()}\x07" for name, value in ((MODAL_VAR, "1"), (MODAL_KIND_VAR, kind)))


PAGES = ("palette", "activity", "inbox", "usage", "settings", "keys", "themes", "goto", "forwards", "running", "projects")      # what may be opened from outside
KINDS = PAGES + ("request", "session", "tab", "project", "folders")
ALIAS = {"inbox": "activity"}      # what waits for you is one page
_HINT = "palette-kit.py"


def word_after(args, flag: str) -> str:
    """The word that follows `flag` in a kitten's arguments, or ""."""
    args = [str(a) for a in args or []]
    return args[args.index(flag) + 1] if flag in args[:-1] else ""


_SGR = re.compile(r"\x1b\[[0-9;:]*m")
_ESC = re.compile(r"\x1b(?:\[[0-?]*[ -/]*[@-~]|[\]P_^X][^\x07\x1b]*(?:\x07|\x1b\\)?|[ -/]*[0-~])")
_CTRL = re.compile(r"[\x00-\x09\x0b-\x1a\x1c-\x1f\x7f-\x9f]")


def dimmed(text: str) -> str:
    """`text` (a pane's screen from kitty, with its colours) as it lies behind the card: dim, ready to print from the top left. Only its
    colours stay: no link, title, cursor move or control character of the program that wrote it reaches the overlay."""
    out = _ESC.sub(lambda m: m.group() if _SGR.fullmatch(m.group()) else "", text or "")
    out = _SGR.sub(lambda m: "\x1a" + m.group()[1:] + "\x1a[2m", _CTRL.sub("", out)).replace("\x1b", "").replace("\x1a", "\x1b")
    return "\x1b[0;2m" + out.rstrip("\n").replace("\n", "\r\n") + "\x1b[0m"


def _as_dict(window) -> dict | None:
    return window if isinstance(window, dict) else None


def _window_id(window) -> int | None:
    if isinstance(window, dict):
        wid = window.get("id")
    else:
        wid = getattr(window, "id", None)
    try:
        out = int(wid)
    except (TypeError, ValueError):
        return None
    return out if out > 0 and not isinstance(wid, bool) else None


def _user_vars(window) -> dict:
    if isinstance(window, dict):
        uv = window.get("user_vars")
        return uv if isinstance(uv, dict) else {}
    uv = getattr(window, "user_vars", None)
    return uv if isinstance(uv, dict) else {}


def _cmdline(window) -> str:
    if isinstance(window, dict):
        cmd = window.get("cmdline")
    else:
        cmd = getattr(window, "cmdline", None)
        if not cmd:
            child = getattr(window, "child", None)
            cmd = getattr(child, "cmdline", None) if child is not None else None
    if isinstance(cmd, list):
        return " ".join(str(x) for x in cmd)
    return str(cmd or "")


def is_dock(window) -> bool:
    """A docked chrome window, not a normal pane."""
    d = _as_dict(window)
    if d is not None:
        if d.get("kind") == "dock":
            return True
        wt = str(d.get("window_type") or d.get("type") or "")
        return wt == "dock" or bool(d.get("is_dock"))
    import kittymux_target
    return kittymux_target.window_kind(window) == "dock"


def is_overlay(window) -> bool:
    d = _as_dict(window)
    if d is not None:
        if d.get("is_overlay") or d.get("overlay_window_id"):
            return True
        return str(_user_vars(window).get(MODAL_VAR)) == "1"
    return getattr(window, "overlay_parent", None) is not None or str(_user_vars(window).get(MODAL_VAR)) == "1"


def modal_kind_of(window) -> str | None:
    """The modal kind of an overlay window, or None."""
    if not is_overlay(window):
        return None
    kind = str(_user_vars(window).get(MODAL_KIND_VAR) or "").strip()
    if kind in KINDS:
        return kind
    text = _cmdline(window)
    if _HINT not in text:
        return "unknown"
    page = word_after(text.split(), "--page")
    return page if page in KINDS else "palette"


def replace_reader(boss, reader, origin, kitten, args=()):
    """Find and the card use different readers. Wait for the old one to release input and restore the pane."""
    parent = reader.overlay_parent
    tab = reader.tabref()

    def removed(_reader):
        if boss.active_tab is tab and boss.active_window is parent and boss.window_id_map.get(origin.id) is origin:
            boss.run_kitten_with_metadata(kitten, args=args, window=origin)

    reader.actions_on_removal.append(removed)
    boss.mark_window_for_close(reader)


def origin_of(window) -> int:
    """The pane an open card acts on: the `--origin` it was started with, else 0."""
    word = word_after(_cmdline(window).split(), "--origin")
    return int(word) if word.isdigit() else 0


def pane_area(window) -> int:
    """Pixel area when geometry is there, else columns × lines."""
    d = _as_dict(window)
    if d is not None:
        geom = d.get("geometry")
        if isinstance(geom, dict):
            w = geom.get("width") or geom.get("w")
            h = geom.get("height") or geom.get("h")
            try:
                wi, hi = int(w), int(h)
                if wi > 0 and hi > 0:
                    return wi * hi
            except (TypeError, ValueError):
                pass
        try:
            cols = int(d.get("columns") or 0)
            lines = int(d.get("lines") or 0)
        except (TypeError, ValueError):
            cols, lines = 0, 0
        return max(0, cols) * max(0, lines)
    try:
        geom = window.geometry
        return max(0, int(geom.right - geom.left)) * max(0, int(geom.bottom - geom.top))
    except Exception:
        try:
            return max(0, int(window.screen.columns)) * max(0, int(window.screen.lines))
        except Exception:
            return 0


def _eligible_panes(windows):
    for w in windows or []:
        if is_dock(w) or is_overlay(w) or (w.get("kirx_minimised") if isinstance(w, dict) else getattr(w, "_kirx_min", None)):
            continue
        wid = _window_id(w)
        if wid is not None:
            yield wid, w, pane_area(w)


def largest_pane(windows, origin_id: int | None = None) -> int | None:
    """The largest visible pane in `windows`, tie-breaking toward `origin_id`."""
    best_id, best_area, best_pref = None, -1, False
    try:
        origin = int(origin_id) if origin_id is not None else None
    except (TypeError, ValueError):
        origin = None
    for wid, _w, area in _eligible_panes(windows):
        pref = origin is not None and wid == origin
        if area > best_area or (area == best_area and pref and not best_pref):
            best_id, best_area, best_pref = wid, area, pref
    return best_id


def existing_modals(windows) -> list[dict]:
    """Open kittymux modal overlays in this tab, newest last. Only windows that are OURS: an overlay of a kind we open (marked
    with MODAL_VAR, or a real kitty overlay whose kind we recognise). A pane that merely runs `vim palette-kit.py`, or an overlay
    of some other kitten (kind "unknown"), is never in this list, because the plan closes what it returns."""
    out = []
    for w in windows or []:
        if not is_overlay(w):
            continue
        kind = modal_kind_of(w)
        if kind not in KINDS:
            continue
        wid = _window_id(w)
        if wid is None:
            continue
        out.append({"id": wid, "kind": kind})
    return out


def origin_window_id(args, fallback_target_id: int) -> int:
    """The pane actions should target: explicit `--origin <id>` from the kitten args, else `fallback_target_id`."""
    if not isinstance(args, (list, tuple)):
        return int(fallback_target_id)
    it = iter(args)
    for token in it:
        if token == "--origin":
            nxt = next(it, "")
            if str(nxt).isdigit():
                return int(nxt)
    try:
        return int(fallback_target_id)
    except (TypeError, ValueError):
        return 0


def origin_pane_id(windows, focused_id: int | None) -> int | None:
    """Resolve only within the supplied group. A stale explicit id is never a focus guess."""
    eligible = {wid for wid, _, _ in _eligible_panes(windows)}
    by_id = {_window_id(w): w for w in windows or ()}
    if focused_id is None:
        return next((wid for wid in eligible if getattr(by_id[wid], "is_active", False)
                     or isinstance(by_id[wid], dict) and by_id[wid].get("is_focused")), None)
    try:
        wid = int(focused_id)
    except (TypeError, ValueError):
        return None
    visited = set()
    while wid in by_id and wid not in visited:
        if wid in eligible:
            return wid
        visited.add(wid)
        w = by_id[wid]
        wid = w.get("overlay_parent") if isinstance(w, dict) else _window_id(getattr(w, "overlay_parent", None))
    return None


def modal_plan(windows, origin_id: int | None, kind: str) -> dict:
    """What to do when opening modal `kind` from `origin_id` in a tab with these `windows`.

    Returns {"action": "toggle", "close": [ids]} or {"action": "open", "host": int, "origin": int, "close": [ids]}.
    """
    kind = kind if kind in KINDS else "palette"
    try:
        origin = int(origin_id) if origin_id is not None else None
    except (TypeError, ValueError):
        origin = None
    origin = origin_pane_id(windows, origin)
    if origin is None:
        return {"action": "noop"}
    modals = existing_modals(windows)
    by_id = {_window_id(w): w for w in windows}
    moved = {m["id"] for m in modals if origin_of(by_id[m["id"]]) not in (0, origin)}
    same = [m for m in modals if m["kind"] == kind and m["id"] not in moved]
    if same:
        return {"action": "toggle", "close": [m["id"] for m in same]}
    # Even the text fallback must not pull focus back to the previous pane.
    host = origin if moved else largest_pane(windows, origin_id=origin) or origin
    return {"action": "open", "host": host, "origin": origin, "close": [m["id"] for m in modals]}


CARD_FULL_BELOW = 48        # narrower than this, the whole window is the card
PALETTE_MAX_COLS = 62       # Rex's palette is a narrow panel: a mark, a title, its detail and a shortcut; wider only spreads them
PALETTE_CHROME_ROWS = 4     # the search field, a blank row, a blank row, the help and the keys


def palette_rect(cols: int, rows: int, list_rows: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of the command palette card holding `list_rows` list lines: centred across, high on the screen
    (a sixth of the way down, like Spotlight or Rex's palette, so the list grows downward under your eyes), never taller than the
    window. A window too narrow for a card gets the whole window."""
    cols, rows, list_rows = max(1, int(cols)), max(1, int(rows)), max(1, int(list_rows))
    if cols < CARD_FULL_BELOW or rows < PALETTE_CHROME_ROWS + 4:
        return 0, 0, cols, rows
    width = min(PALETTE_MAX_COLS, cols - 4)
    y = max(1, rows // 6)
    height = min(list_rows + PALETTE_CHROME_ROWS, rows - y - 1)
    return (cols - width) // 2, y, width, max(PALETTE_CHROME_ROWS + 1, height)
