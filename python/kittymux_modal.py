"""One modal overlay per tab: pick the largest pane to host it, remember the origin pane for actions.

Pure helpers (no kitty imports); unit-tested in tests/test_modal.py."""
from __future__ import annotations

MODAL_VAR = "kittymux_modal"
MODAL_KIND_VAR = "kittymux_modal_kind"


def marker_argv(kind: str) -> list[str]:
    """Remote-control words that mark this overlay. kitty's command is `set-user-vars NAME=VALUE`."""
    return ["set-user-vars", f"{MODAL_VAR}=1", f"{MODAL_KIND_VAR}={kind}"]

_KIND_HINTS = {
    "activity": ("kittymux-activity", "--activity"),          # before palette: its cmdline also names palette-kit.py
    "themes": ("kittymux-themes", "--themes"),                # before palette: its cmdline also names palette-kit.py
    "goto": ("kittymux-goto", "--goto"),                      # before palette: its cmdline also names palette-kit.py
    "forwards": ("kittymux-forwards", "--forwards"),          # before palette: its cmdline also names palette-kit.py
    "palette": ("palette-kit.py",),
    "peek": ("peek-kit.py",),
    "settings": ("kittymux-settings", "--settings"),        # before usage: its cmdline also names sidebar-kit.py
    "usage": ("kittymux-usage", "sidebar-kit.py", "--usage"),
}

_CMDLINE_MARKS = tuple(h for hints in _KIND_HINTS.values() for h in hints)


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
    if kind in _KIND_HINTS:
        return kind
    text = _cmdline(window)
    for name, hints in _KIND_HINTS.items():
        if any(h in text for h in hints):
            return name
    title = ""
    if isinstance(window, dict):
        title = str(window.get("title") or "")
    else:
        title = str(getattr(window, "title", "") or "")
    for name, hints in _KIND_HINTS.items():
        if any(h in title for h in hints):
            return name
    return "unknown"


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
        if is_dock(w) or is_overlay(w):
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
        if kind not in _KIND_HINTS:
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
    """The user's pane: `focused_id` when it is a real pane, else the first focused eligible pane."""
    try:
        want = int(focused_id) if focused_id is not None else None
    except (TypeError, ValueError):
        want = None
    eligible = {wid: w for wid, w, _ in _eligible_panes(windows)}
    if want is not None and want in eligible:
        return want
    for w in windows or []:
        if _window_id(w) in eligible and (isinstance(w, dict) and w.get("is_focused") or getattr(w, "is_active", False)):
            return _window_id(w)
    if eligible:
        return next(iter(eligible))
    return None


def modal_plan(windows, origin_id: int | None, kind: str) -> dict:
    """What to do when opening modal `kind` from `origin_id` in a tab with these `windows`.

    Returns {"action": "toggle", "close": [ids]} or {"action": "open", "host": int, "origin": int, "close": [ids]}.
    """
    kind = kind if kind in _KIND_HINTS else "palette"
    try:
        origin = int(origin_id) if origin_id is not None else None
    except (TypeError, ValueError):
        origin = None
    origin = origin_pane_id(windows, origin)
    if origin is None:
        return {"action": "noop"}
    modals = existing_modals(windows)
    same = [m for m in modals if m.get("kind") == kind]
    if same:
        return {"action": "toggle", "close": [m["id"] for m in same]}
    host = largest_pane(windows, origin_id=origin) or origin
    return {"action": "open", "host": host, "origin": origin, "close": [m["id"] for m in modals]}

# ---- the floating card a modal draws (Usage today): sized to what it holds, never stretched over the pane ----
CARD_MAX_COLS = 64          # wide enough for a provider's meters; past this a card only gets emptier
CARD_FULL_BELOW = 48        # narrower than this, the whole window is the card (like Rex on a narrow screen)
CARD_CHROME_ROWS = 5        # border, header, label, footer, border: the rows a card spends on itself


def card_rect(cols: int, rows: int, body_rows: int) -> tuple[int, int, int, int]:
    """(x, y, width, height) of a card holding `body_rows` lines, in cells, inside a `cols` x `rows` window.

    Horizontally centred, a little above the middle (a popover's optical centre), never closer than one cell to
    the window's edge, never taller than the window. A window too narrow for a card gets the whole window."""
    cols, rows, body_rows = max(1, int(cols)), max(1, int(rows)), max(0, int(body_rows))
    if cols < CARD_FULL_BELOW or rows < CARD_CHROME_ROWS + 3:
        return 0, 0, cols, rows
    width = min(CARD_MAX_COLS, cols - 4)
    height = min(body_rows + CARD_CHROME_ROWS, rows - 2)
    x = (cols - width) // 2
    y = max(1, (rows - height) * 2 // 5)
    return x, y, width, height


def card_page(rect: tuple[int, int, int, int], full: bool) -> int:
    """How many body lines fit in the card (`full`: the card is the whole window and draws no border)."""
    return max(1, rect[3] - (3 if full else CARD_CHROME_ROWS))


PALETTE_MAX_COLS = 62       # Rex's palette is a narrow panel: a mark, a title, its detail and a shortcut; wider only spreads them
PALETTE_CHROME_ROWS = 4     # border, search, rule, border (the key hints ride in the bottom border)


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


def palette_list_room(cols: int, rows: int) -> int:
    """The most list lines the palette card can show in this window."""
    x, y, w, h = palette_rect(cols, rows, 10_000)
    return max(1, h - (3 if (w, h) == (max(1, int(cols)), max(1, int(rows))) else PALETTE_CHROME_ROWS))
