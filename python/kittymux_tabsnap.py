"""tabs.json — every tab of every running kitty, for a panel or client drawn outside kitty (kuwai's Agents tab).

agents.json lists agents; a client that draws the tab strip also needs the tabs nobody's agent runs in, which tab is active, and how
many panes each has. The scanner (one pass per kitty) calls `publish` with that kitty's OS windows. The file is shared like
agents.json: this process replaces only its own entries and keeps entries whose kitty is still alive; mode 0600; atomic; and a
write is skipped when nothing but `t` would change, so a client that watches the file wakes only for real changes. Schema version
1 is docs/inbox.md. Pure: no kitty imports.
"""
from __future__ import annotations

import colorsys
import functools
import hashlib
import json
import os
import re

import kittymux_agents
import kittymux_agentsnap as snap
import kittymux_git
import kittymux_palette
import kittymux_place
import kittymux_target
import kittymux_theme

VERSION = 1
NAME = "tabs.json"
# Which pane speaks for the tab: what asks for you first, then trouble, then work, then the rest. A muted agent speaks only
# when nothing else in the tab does.
LEAD = ("waiting", "limited", "error", "working", "done", "idle")
_AGENT = re.compile(r"[a-z][a-z0-9-]{0,30}")
_CLASS = re.compile(r"[A-Za-z0-9._-]{1,64}")
_PALETTE = ("bg", "fg", "bar", "muted", "faint", "accent", "working", "waiting", "done", "alert")
_TAB_FIELDS = ("tab_id", "index", "active", "title", "cwd", "project", "branch", "hue", "panes", "agent", "agent_window", "brand", "state", "since",
               "progress", "question", "limit_reset", "muted", "needs_you", "action", "id", "kid", "members",
               "rex_backed", "rex_sessions")


def path_for(state_dir: str) -> str:
    return os.path.join(state_dir, NAME)


def _lead(windows: list) -> dict | None:
    """The pane whose agent speaks for the tab, or None when no pane runs an agent."""
    best, best_key = None, None
    for w in windows:
        state, agent = w.get("state"), str(w.get("agent") or "").strip().lower()
        if state not in LEAD or not _AGENT.fullmatch(agent):
            continue
        key = (bool(w.get("muted")), LEAD.index(state), 0 if w.get("active") else 1)
        if best_key is None or key < best_key:
            best, best_key = w, key
    return best


def palette_of(colors: dict) -> dict:
    """The kitty theme's tokens a client draws with (kittymux_theme.from_colors), as #rrggbb. {} when `colors` is empty."""
    if not colors:
        return {}
    try:
        pal = kittymux_theme.from_colors(colors)
    except Exception:
        return {}
    return {k: kittymux_theme._hex(getattr(pal, k)) for k in _PALETTE}


# ── a colour per project ──
HUE_SLOTS = 24                 # 15° apart before the state hues are kept clear

# A project colour is a TINT for the clients that draw tabs.json; kirX's own sidebar uses none.
_TINT_SAT = (0.30, 0.45)       # HLS saturation band (the accent's own, scaled down, clamped into it)
_TINT_LIGHT_ON_DARK = (0.58, 0.70)    # on a dark bar: between the muted and the bright text
_TINT_LIGHT_ON_LIGHT = (0.30, 0.42)   # on a light bar: mid-dark; the contrast nudge settles the rest


def hue_slot(name: str) -> int:
    """Which of HUE_SLOTS hues a project name gets. SHA-1, not hash(): Python salts str hashes per process,
    and a project must keep its colour across restarts for every reader of tabs.json."""
    return int.from_bytes(hashlib.sha1(name.encode("utf-8", "replace")).digest()[:4], "big") % HUE_SLOTS


AVOID_GAP = 24 / 360           # a project hue stays this far (as a fraction of the colour wheel) from every colour in `avoid`
_MIN_FREE_SLOTS = 8            # …unless that would leave fewer than this many hues: then only the first two `avoid` colours count


def _hls(rgb: int) -> tuple[float, float, float]:
    return colorsys.rgb_to_hls(((rgb >> 16) & 0xFF) / 255, ((rgb >> 8) & 0xFF) / 255, (rgb & 0xFF) / 255)


def _hue_gap(a: float, b: float) -> float:
    d = abs(a - b) % 1.0
    return min(d, 1.0 - d)


@functools.lru_cache(maxsize=512)
def project_hue(name: str, accent: int, bg: int, minimum: float = 4.5, avoid: tuple = ()) -> int:
    """A colour for a project: the theme's own accent with its hue turned by the project's slot, so every theme
    gets a matching family (never a fixed palette). Saturation and lightness follow the accent but are held to a
    calm tint band (_TINT_*), then it is nudged until it reads on `bg` at the given WCAG ratio — a hue is a second
    cue next to the project's name, never the only one. On a theme with no lightness room it degrades toward
    the text colour rather than failing.

    `avoid` lists colours a project must not be mistaken for — the caller passes the state colours
    (waiting, alert, working, done): a folder glyph must not read as "needs you" or "running". Slots whose hue
    falls within AVOID_GAP of one of them (grey ones have no hue and are ignored) are skipped; the project's
    slot then indexes into the slots that are left."""
    h0, light, sat = _hls(accent)
    taken = [_hls(c)[0] for c in avoid if _hls(c)[2] >= 0.15]
    free = list(range(HUE_SLOTS))
    for kept in (taken, taken[:2]):
        free = [s for s in range(HUE_SLOTS) if all(_hue_gap((h0 + s / HUE_SLOTS) % 1.0, t) >= AVOID_GAP for t in kept)]
        if len(free) >= _MIN_FREE_SLOTS:
            break
    else:
        free = free or list(range(HUE_SLOTS))
    h = (h0 + free[hue_slot(name) % len(free)] / HUE_SLOTS) % 1.0
    lo, hi = _TINT_LIGHT_ON_DARK if kittymux_theme.luminance(bg) < 0.4 else _TINT_LIGHT_ON_LIGHT
    r2, g2, b2 = colorsys.hls_to_rgb(h, min(hi, max(lo, light)), min(_TINT_SAT[1], max(_TINT_SAT[0], sat * 0.55)))
    candidate = (round(r2 * 255) << 16) | (round(g2 * 255) << 8) | round(b2 * 255)
    return kittymux_theme.ensure_contrast(candidate, bg, minimum)


def _hue(project: str, colors: dict) -> str:
    """The project's own colour, from the live theme (project_hue), or ""."""
    if not project or not colors:
        return ""
    try:
        pal = kittymux_theme.from_colors(colors)
        return kittymux_theme._hex(project_hue(project, pal.accent, pal.surface_hi,
                                                                 avoid=(pal.waiting, pal.alert, pal.working, pal.done)))
    except Exception:
        return ""


def _tab(kitty_pid: int, index: int, spec: dict, home: str, previous: dict, now: float, colors: dict | None = None) -> dict | None:
    tid = snap._wid(spec.get("tab_id"))
    windows = [w for w in (spec.get("windows") or []) if isinstance(w, dict) and snap._wid(w.get("window_id")) is not None]
    if tid is None or not windows:
        return None
    members = []
    for w in windows:
        wid = snap._wid(w.get("window_id"))
        if wid is None:
            continue
        kind = w.get("kind") if w.get("kind") in ("pane", "dock", "overlay") else "pane"
        kid = str(w.get("kid") or "")
        if not kittymux_target.KID.fullmatch(kid):
            kid = ""
        m_agent = str(w.get("agent") or "").strip().lower()
        m_state = str(w.get("state") or "")
        raw_t = w.get("title") or spec.get("title") or ""
        full_t = snap._text(raw_t, 512)
        m = {"window_id": wid, "active": bool(w.get("active")), "kind": kind, "kid": kid,
             "title": snap._text(raw_t, 80),
             "id": kittymux_target.address(kitty_pid, wid),
             "agent": m_agent if _AGENT.fullmatch(m_agent) else "",
             "state": m_state if m_state in LEAD else "", "muted": bool(w.get("muted"))}
        if full_t != m["title"]:
            m["full_title"] = full_t
        members.append(m)
    active_member = next((m for m in members if m["active"] and m["kind"] == "pane"), None)
    if active_member is None:
        active_member = next((m for m in members if m["kind"] == "pane"), None)
    target_wid = active_member["window_id"] if active_member is not None else snap._wid(windows[0].get("window_id"))
    active = next((w for w in windows if snap._wid(w.get("window_id")) == target_wid), windows[0])
    action = kittymux_palette.validate_action({"op": "jump", "pid": kitty_pid, "w": str(target_wid)}) if active_member is not None else None
    if active_member is not None and action is None:
        return None
    cwd_raw = str(active.get("cwd") or spec.get("cwd") or "")
    project = branch = ""
    if cwd_raw:
        try:
            info = kittymux_git.info(cwd_raw)
            facts = kittymux_place.facts(cwd_raw, info, home)
            project, branch = snap._text(facts.project, 80), snap._text(facts.branch, 80)
        except Exception:
            pass
    lead = _lead(windows)
    state = lead.get("state") if lead else ""
    agent = str(lead.get("agent") or "").strip().lower() if lead else ""
    muted = bool(lead.get("muted")) if lead else False
    reason = snap._text(lead.get("reason") or "", 160) if lead else ""
    row = {
        "tab_id": tid,
        "index": index,
        "active": bool(spec.get("active")),
        "title": snap._text(spec.get("title") or "", 80),
        "cwd": snap._text(snap._short_cwd(cwd_raw, home), 240),
        "project": project,
        "branch": branch,
        "hue": _hue(project, colors or {}),
        "panes": sum(1 for m in members if m["kind"] == "pane"),
        "agent": agent,
        "agent_window": snap._wid(lead.get("window_id")) if lead else None,      # what `kittymux mute --pid P --window W` mutes
        "brand": kittymux_agents.brand_of(agent) if agent else "",
        "state": state,
        "since": None,
        "progress": snap._progress(lead.get("progress")) if lead else None,
        "question": reason if state == "waiting" and reason else None,
        "limit_reset": snap._epoch(lead.get("limit_reset")) if state == "limited" else None,
        "muted": muted,
        "needs_you": state in kittymux_agents.NEEDS_YOU and not muted,
        "action": action,
        "id": active_member["id"] if active_member else "",
        "kid": active_member["kid"] if active_member else "",
        "members": members,
        "rex_backed": any(bool(w.get("rex_block")) for w in windows),
        "rex_sessions": list(dict.fromkeys(
            snap._text(w.get("rex_session") or "", 80) for w in windows
            if w.get("rex_block") and snap._text(w.get("rex_session") or "", 80)
        )),
    }
    old = previous.get(tid)
    since = old.get("since") if isinstance(old, dict) and old.get("state") == state else None
    row["since"] = since if isinstance(since, (int, float)) and not isinstance(since, bool) else (round(float(now), 1) if state else None)
    return {k: row[k] for k in _TAB_FIELDS}


def _window(kitty_pid: int, spec: dict, home: str, previous: dict, now: float) -> dict | None:
    if not isinstance(spec, dict):
        return None
    osw = snap._wid(spec.get("os_window_id"))
    if osw is None:
        return None
    wm_class = str(spec.get("wm_class") or "kitty")
    colors = spec.get("colors") if isinstance(spec.get("colors"), dict) else {}
    tabs = []
    for spec_tab in spec.get("tabs") or []:
        if isinstance(spec_tab, dict):
            row = _tab(kitty_pid, len(tabs) + 1, spec_tab, home, previous, now, colors)
            if row is not None:
                tabs.append(row)
    return {"key": f"o{kitty_pid}.{osw}", "kitty_pid": kitty_pid, "os_window_id": osw,
            "wm_class": wm_class if _CLASS.fullmatch(wm_class) else "kitty", "focused": bool(spec.get("focused")),
            "session": snap._text(spec.get("session") or "", 80), "title": snap._text(spec.get("title") or "", 200),
            "geometry": geometry_of(spec.get("geometry")), "palette": palette_of(colors), "tabs": tabs}


def _num(value, lo: float, hi: float):
    return value if isinstance(value, (int, float)) and not isinstance(value, bool) and lo <= value <= hi else None


def bar_reserves_space(bar, central) -> bool:
    """The terminal has stepped aside for this bar. A zero bar, or one that overlaps the terminal, is not on screen:
    a client must not cover the shell. No central rectangle means we cannot check, so the bar is kept."""
    if not (isinstance(bar, (list, tuple)) and len(bar) == 4 and all(_num(v, 0, 1 << 16) is not None for v in bar)):
        return False
    left, top, right, bottom = (int(v) for v in bar)
    if right - left < 8 or bottom - top < 8:
        return False
    if not (isinstance(central, (list, tuple)) and len(central) == 4 and all(_num(v, 0, 1 << 16) is not None for v in central)):
        return True
    cl, ct, cr, cb = (int(v) for v in central)
    if left <= 1 and cl + 1 >= right - 1:
        return True
    if cr <= left + 1 < right:
        return True
    if top <= 1 and ct + 1 >= bottom - 1:
        return True
    if cb <= top + 1 < bottom:
        return True
    return False


def geometry_of(spec) -> dict | None:
    """The OS window's bar, for a client that draws over it: framebuffer size (`vw`, `vh`), logical size (`width`, `height`), `scale`
    (framebuffer pixels per logical pixel), the bar's `edge` (left/right/top/bottom) and `bar` [left, top, right, bottom] in framebuffer
    pixels, the `cell` size and the background `opacity`. None when kitty gave nothing usable; `bar` None when the bar is hidden."""
    if not isinstance(spec, dict):
        return None
    vw, vh = _num(spec.get("vw"), 1, 1 << 16), _num(spec.get("vh"), 1, 1 << 16)
    w, h = _num(spec.get("width"), 1, 1 << 16), _num(spec.get("height"), 1, 1 << 16)
    if not (vw and vh and w and h):
        return None
    out = {"vw": int(vw), "vh": int(vh), "width": int(w), "height": int(h), "scale": round(vw / w, 4), "edge": "", "bar": None,
           "cell": None, "opacity": None}
    cell = spec.get("cell")
    if isinstance(cell, (list, tuple)) and len(cell) == 2 and all(_num(c, 1, 4096) for c in cell):
        out["cell"] = [int(c) for c in cell]
    op = _num(spec.get("opacity"), 0, 1)
    out["opacity"] = round(float(op), 3) if op is not None else None
    bar = spec.get("bar")
    if isinstance(bar, (list, tuple)) and len(bar) == 4 and all(_num(v, 0, 1 << 16) is not None for v in bar):
        l, t, r, b = (int(v) for v in bar)
        if r > l and b > t:
            out["bar"] = [l, t, r, b]
            if b - t >= vh - 1 and r - l < vw:
                out["edge"] = "left" if l == 0 else "right"
            else:
                out["edge"] = "top" if t == 0 else "bottom"
        if not bar_reserves_space(out["bar"], spec.get("central")):
            out["bar"] = None
            out["edge"] = ""
    return out


MAX_BYTES = 1 << 20       # a tabs.json larger than this is not ours (hundreds of tabs fit in a fraction): never parse it on kitty's main thread


def _load(path: str):
    """The document at `path`, read at most MAX_BYTES; None when missing, unreadable, too large or not JSON."""
    try:
        with open(path, "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return None
        return json.loads(raw.decode("utf-8"))
    except (OSError, ValueError, UnicodeError):
        return None


def _read(path: str, doc=None) -> list:
    doc = _load(path) if doc is None else doc
    rows = doc.get("windows") if isinstance(doc, dict) else None
    return [r for r in rows if isinstance(r, dict)] if isinstance(rows, list) else []


def publish(state_dir: str, kitty_pid: int, specs, now: float, alive=None, home: str | None = None) -> bool | None:
    """Replace this kitty's OS windows in tabs.json. True when the file was replaced, False when nothing changed (or it failed),
    None when another kitty holds the lock right now (the caller tries again next pass). Never raises, never waits for a lock:
    it runs on kitty's main thread. The rows (and their git lookups) are built BEFORE the lock, so the lock covers only the merge."""
    try:
        pid = snap._pid(kitty_pid)
        if pid is None:
            return False
        home = home if home is not None else os.path.expanduser("~")
        check = alive or snap._alive
        import fcntl
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        dest = path_for(state_dir)
        previous = {t.get("tab_id"): t for w in _read(dest) if w.get("kitty_pid") == pid for t in (w.get("tabs") or []) if isinstance(t, dict)}
        fresh = [w for w in (_window(pid, s, home, previous, now) for s in (specs or [])) if w is not None]
        lock = os.open(os.path.join(state_dir, "tabs.lock"), os.O_RDWR | os.O_CREAT, 0o600)
        try:
            try:
                fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                return None
            current = _load(dest)                      # read once under the lock: the rows to keep AND what to compare against
            old = _read(dest, current if current is not None else {})
            rows = [w for w in old if snap._keep(w, pid, check)] + fresh
            rows.sort(key=lambda w: (str(w.get("key") or "")))
            tabs = [t for w in rows for t in (w.get("tabs") or []) if isinstance(t, dict)]
            doc = {"version": VERSION, "t": round(float(now), 1), "windows": rows,
                   "needs_you": sum(1 for t in tabs if t.get("needs_you"))}
            if isinstance(current, dict) and snap._signature(current) == snap._signature(doc):
                return False
            snap._write(dest, json.dumps(doc, ensure_ascii=False, separators=(",", ":")) + "\n")
            return True
        finally:
            fcntl.flock(lock, fcntl.LOCK_UN)
            os.close(lock)
    except Exception:
        return False


def in_front(state_dir: str, kitty_pid: int, window_id: int) -> bool:
    """Is this window's tab the one its OS window shows? True also when the file does not know."""
    try:
        with open(path_for(state_dir), encoding="utf-8") as f:
            windows = json.load(f)["windows"]
        tab = next(t for w in windows if w["kitty_pid"] == kitty_pid for t in w["tabs"] if any(m["window_id"] == window_id for m in t["members"]))
        return bool(tab["active"])
    except (OSError, ValueError, KeyError, TypeError, StopIteration):
        return True
