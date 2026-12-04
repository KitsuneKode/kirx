"""Usage collection, coordination, history, and publication (no UI)."""
import importlib.util
import json
import math
import os
import queue
import re
import sys
import threading
import copy
import time
from pathlib import Path
from datetime import date, datetime, timedelta

# -- locate the project + collectors ------------------------------------------

MUX_HOME = Path(os.environ.get("KITTYMUX_HOME", Path(__file__).resolve().parent.parent)).resolve()
COLLECTORS = MUX_HOME / "python" / "collectors"
sys.path.insert(0, str(COLLECTORS))  # collectors import _common from here

import _common as C  # noqa: E402

# Preferred display order; unknown collectors sort alphabetically after.
_ORDER = ["codex", "claude", "cursor", "devin"]


def load_collectors() -> list:
    """Import every collectors/*.py except _-prefixed helpers."""
    mods = []
    for f in sorted(COLLECTORS.glob("*.py")):
        if f.stem.startswith("_"):
            continue
        try:
            spec = importlib.util.spec_from_file_location(f.stem, f)
            mod = importlib.util.module_from_spec(spec)
            spec.loader.exec_module(mod)
            if callable(getattr(mod, "collect", None)):
                mods.append(mod)
        except Exception:  # a broken collector never kills the HUD
            continue
    return mods


_DAILY_KEYS = {"claude": "claude_fresh", "devin": "devin_tok"}


def _counter(value) -> bool:
    return (isinstance(value, (int, float)) and not isinstance(value, bool)
            and math.isfinite(value) and value >= 0)


def _history() -> dict:
    try:
        hist = json.loads(C.HIST.read_text())
    except (OSError, json.JSONDecodeError):
        return {}
    if not isinstance(hist, dict):
        return {}
    clean = {}
    for stamp, entry in hist.items():
        try:
            date.fromisoformat(stamp)
        except (ValueError, TypeError):
            continue
        if not isinstance(entry, dict):
            continue
        entry = dict(entry)
        # Old Claude counters were rolling weekly totals, and old Devin values
        # were rounded display text. They cannot be recovered as exact daily burn.
        legacy = {}
        for key in (*_DAILY_KEYS.values(), "burn"):
            if entry.get("_daily_version") != 2 or not _counter(entry.get(key)):
                if key in entry:
                    legacy[key] = entry.pop(key)
        if legacy:
            prior = entry.get("_legacy_counters")
            entry["_legacy_counters"] = {**(prior if isinstance(prior, dict) else {}), **legacy}
        clean[stamp] = entry
    return clean


def _record_history(providers: list) -> None:
    from kittymux_usagehistory import record
    record(str(C.STATE_DIR), providers)
    hist = _history()
    for p in providers:
        metric = p.get("daily") or {}
        key = _DAILY_KEYS.get(p["name"])
        if not isinstance(metric, dict) or not key or not _counter(metric.get(key)):
            continue
        stamp = metric.get("day")
        try:
            date.fromisoformat(stamp)
        except (ValueError, TypeError):
            continue
        # Attribute delayed loader results to their collection date, not drain time.
        day = hist.setdefault(stamp, {})
        day["_daily_version"] = 2
        day[key] = metric[key]
        day["burn"] = sum(day.get(k, 0) for k in _DAILY_KEYS.values())
    C.write_private(C.HIST, json.dumps(hist))


def _sparkline(hist_key: str) -> str:
    hist = _history()
    days = sorted(hist)[-7:]
    vals = [float(hist[d].get(hist_key) or 0) for d in days]
    if not vals or max(vals) == 0:
        return ""
    blocks = "▁▂▃▄▅▆▇█"
    return "".join(blocks[min(7, round(v / max(vals) * 7))] for v in vals)


def _read_object(path: Path) -> dict:
    try:
        data = json.loads(path.read_text())
        return data if isinstance(data, dict) else {}
    except (OSError, ValueError, UnicodeError):
        return {}


def _stamp(value) -> float:
    return float(value) if isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(value) else 0.0


def _collect_local(name: str, fn, started: float) -> dict:
    path = C.usage_memo("local", name)
    try:
        with C.usage_lock("local", name):
            memo = _read_object(path)
            if _stamp(memo.get("collected_at")) >= started and isinstance(memo.get("provider"), dict):
                return copy.deepcopy(memo["provider"])
            result = dict(fn())
            result["collected_at"] = time.time()
            C.write_private(path, json.dumps({"collected_at": result["collected_at"], "provider": result}))
            return result
    except C.UsageLockBusy as busy:
        memo = _read_object(path).get("provider")
        if isinstance(memo, dict):
            return copy.deepcopy(memo)
        if isinstance(busy, C.UsageLockUnavailable):
            return dict(fn())                  # no lock to take and nothing cached: a local scan only reads, so run it uncoordinated
        return {"name": name, "rows": [], "note": "refresh already running", "collected_at": 0}


def _latest_live(cached: dict, name: str) -> dict:
    memo = _read_object(C.usage_memo("live", name))
    published = _read_object(C.CACHE).get("live")
    published = published.get(name, {}) if isinstance(published, dict) else {}
    candidates = [v for v in (cached, memo, published) if isinstance(v, dict)]
    return max(candidates, key=lambda v: _stamp(v.get("attempt_ts", v.get("ts"))), default={})


def _fetch_live(fn, cached: dict, name: str | None = None) -> dict:
    name = name or getattr(fn, "__module__", "source")
    try:
        with C.usage_lock("live", name):
            cached = _latest_live(cached, name)
            result = _fetch_live_owned(fn, cached)
            C.write_private(C.usage_memo("live", name), json.dumps(result))
            return result
    except C.UsageLockBusy:
        return _latest_live(cached, name)  # Keep original age; no fabricated attempt.


def _fetch_live_owned(fn, cached: dict) -> dict:
    if C.live_fresh(cached):
        return cached
    try:
        return fn(cached) or C.live_failure(cached, "usage unavailable")
    except Exception as e:
        # Exception messages may contain request bodies/credentials.
        return C.live_failure(cached, f"collector error ({type(e).__name__})")


def collect() -> dict:
    started = time.time()
    providers = []
    mods = load_collectors()
    for mod in mods:
        try:
            providers.append(_collect_local(mod.__name__.rsplit(".", 1)[-1], mod.collect, started))
        except Exception:
            providers.append({"name": mod.__name__, "rows": [],
                              "note": "collector error"})
    providers.sort(key=lambda p: (
        _ORDER.index(p["name"]) if p["name"] in _ORDER else len(_ORDER),
        p["name"]))
    live = {}
    if C.LIVE:
        try:
            cached = json.loads(C.CACHE.read_text()).get("live", {})
        except (OSError, json.JSONDecodeError):
            cached = {}
        # Opt-in network refresh — only collectors that implement live().
        # Module stem is the provider key: claude.py -> "claude".
        for mod in mods:
            live_fn = getattr(mod, "live", None)
            if not callable(live_fn):
                continue
            name = mod.__name__.rsplit(".", 1)[-1]
            result = _fetch_live(live_fn, cached.get(name) or {}, name)
            live[name] = result
            provider = next((p for p in providers if p["name"] == name), None)
            if provider is not None:
                _apply_live(provider, result)
    return {"ts": time.time(), "providers": providers, "live": live}


def _publish(data: dict, live_enabled: bool = True) -> dict:
    """Publish a monotonic merge; delayed HUD results cannot roll back the cache."""
    with C.usage_lock("publish", timeout=0):
        previous = _read_object(C.CACHE)
        previous_providers = {p.get("name"): p for p in previous.get("providers", []) if isinstance(p, dict)}
        old_live = previous.get("live") if isinstance(previous.get("live"), dict) else {}
        new_live = data.get("live") if isinstance(data.get("live"), dict) else {}
        live = {}
        for name in (old_live.keys() | new_live.keys()) if live_enabled else ():
            choices = [v for v in (old_live.get(name), new_live.get(name)) if isinstance(v, dict)]
            if not choices:
                continue
            winner = copy.deepcopy(max(choices, key=lambda v: _stamp(v.get("attempt_ts", v.get("ts")))))
            success = max(choices, key=lambda v: _stamp(v.get("ts")))
            if _stamp(success.get("ts")) > _stamp(winner.get("ts")):
                winner.update(ts=success["ts"], rows=copy.deepcopy(success.get("rows", [])))
            live[name] = winner
        providers = []
        for incoming in data.get("providers", []):
            name = incoming.get("name")
            old = previous_providers.get(name)
            if old and (incoming.get("pending") or _stamp(old.get("collected_at", previous.get("ts"))) >
                        _stamp(incoming.get("collected_at", data.get("ts")))):
                selected, source_live = old, old_live.get(name, {})
            else:
                selected, source_live = incoming, new_live.get(name, {})
            provider = copy.deepcopy(selected)
            # Published HUD rows have their private markers stripped. Identify
            # those old live rows through the associated live snapshot too.
            old_rows = source_live.get("rows", []) if isinstance(source_live, dict) else []
            provider["rows"] = [r for r in provider.get("rows", []) if not r.get("_live") and
                                {k:v for k,v in r.items() if not k.startswith("_")} not in old_rows]
            if live.get(name) and not provider.get("pending"):
                _apply_live(provider, live[name])
            providers.append(provider)
        result = {"ts": max(_stamp(data.get("ts")), _stamp(previous.get("ts"))),
                  "providers": providers, "live": live}
        _record_history(providers)
        C.write_private(C.CACHE, json.dumps(_sanitise(result)))
        return result


def get_data(force: bool) -> dict:
    if not force and C.CACHE.is_file():
        try:
            d = json.loads(C.CACHE.read_text())
            if time.time() - d.get("ts", 0) < C.TTL:
                return d
        except (json.JSONDecodeError, OSError):
            pass
    d = collect()
    try:
        return _publish(d, live_enabled=C.LIVE)
    except C.UsageLockBusy:
        return d  # Another writer owns publication; never block a reader/UI.


# ---------- progressive loader ------------------------------------------------
# Collectors run one thread each; the overlay paints a skeleton instantly and
# merges rows as they land. Order is fixed so rows never jump — a provider's
# content just fills in. Live fetches (the slow tail) run in parallel and
# merge last. Anything still pending past STUCK_S is reported "timed out".

STUCK_S = 10.0
_SPIN = "◐◓◑◒"


def _skeleton(name: str) -> dict:
    return {"name": name, "rows": [], "note": "scanning…", "pending": True}


def _apply_live(p: dict, lv: dict) -> None:
    # _live markers make re-merging idempotent: a refresh replaces the old
    # live rows in place instead of stacking duplicates.
    if lv.get("error"):
        p["live_error"] = "live unavailable: " + lv["error"]
    else:
        p.pop("live_error", None)
    if lv.get("rows"):
        p["rows"] = [r for r in p["rows"]
                     if not r.get("_live") and r["label"] != "5h"]
        p["rows"] = [dict(r, _live=1, _live_ts=lv.get("ts")) for r in lv["rows"]] + p["rows"]


def _sanitise(d: dict) -> dict:
    return {"ts": d["ts"], "live": d.get("live") or {},
            "providers": [
                {k: ([{rk: rv for rk, rv in r.items() if not rk.startswith("_")}
                      for r in v] if k == "rows" else v)
                 for k, v in p.items()
                 if not k.startswith("_") and k != "pending"}
                for p in d["providers"]]}


class Loader:
    """Fan-out collector threads; UI drains .q between keypresses."""

    def __init__(self, mods: list) -> None:
        self.mods = mods
        self.q: queue.Queue = queue.Queue()
        self.pending: set[str] = set()
        self.live_pending: set[str] = set()
        self.since: dict[str, float] = {}
        self.local_done = False
        self.started = 0.0
        self.live = C.LIVE
        self.publish_pending = False

    def alive(self) -> bool:
        return bool(self.pending or self.live_pending)

    def start(self, live: bool) -> None:
        now = time.time()
        self.started = now
        self.live = live
        for mod in self.mods:
            name = mod.__name__.rsplit(".", 1)[-1]
            self.pending.add(name)
            self.since[name] = now
            threading.Thread(target=self._run_local, args=(name, mod.collect),
                             daemon=True).start()
        if live:
            try:
                cached = json.loads(C.CACHE.read_text()).get("live", {})
            except (OSError, json.JSONDecodeError):
                cached = {}
            for mod in self.mods:
                live_fn = getattr(mod, "live", None)
                if not callable(live_fn):
                    continue
                name = mod.__name__.rsplit(".", 1)[-1]
                self.live_pending.add(name)
                self.since[name] = now
                threading.Thread(target=self._run_live,
                                 args=(name, live_fn, cached.get(name) or {}),
                                 daemon=True).start()

    def _run_local(self, name: str, fn) -> None:
        try:
            res = _collect_local(name, fn, self.started)
        except Exception as e:  # a broken collector never kills the HUD
            res = {"name": name, "rows": [], "note": "error",
                   "err": str(e)[:48] or type(e).__name__}
        self.q.put(("local", name, res))

    def _run_live(self, name: str, fn, cached: dict) -> None:
        self.q.put(("live", name, _fetch_live(fn, cached, name)))


def _provider_order(mods: list) -> list[str]:
    names = [m.__name__.rsplit(".", 1)[-1] for m in mods]
    return [n for n in _ORDER if n in names] + \
        sorted(n for n in names if n not in _ORDER)


def _seed(live: bool, mods: list) -> tuple[dict, "Loader"]:
    """Best instant state: fresh cache → done; stale cache → paint it while a
    loader refreshes; no cache → skeletons."""
    names = _provider_order(mods)
    data = {"ts": 0.0, "providers": [_skeleton(n) for n in names], "live": {}}
    loader = Loader(mods)
    try:
        cached = json.loads(C.CACHE.read_text())
    except (OSError, json.JSONDecodeError):
        cached = None
    if cached and time.time() - cached.get("ts", 0) < C.TTL:
        return cached, loader  # fresh — nothing to load
    if cached and cached.get("providers"):
        by_name = {p.get("name"): p for p in cached["providers"]
                   if isinstance(p, dict)}
        data["providers"] = [by_name.get(n) or _skeleton(n) for n in names]
        data["ts"] = cached["ts"]
        data["live"] = cached.get("live") or {}
    loader.start(live)
    return data, loader


def _drain(loader: Loader, data: dict) -> None:
    """Apply everything the loader delivered; mark stuck collectors."""
    changed = loader.publish_pending
    while True:
        try:
            kind, name, res = loader.q.get_nowait()
        except queue.Empty:
            break
        changed = True
        p = next((x for x in data["providers"] if x["name"] == name), None)
        if kind == "local":
            loader.pending.discard(name)
            if p is not None:
                p.clear()
                p.update(res)
            lv = (data["live"] or {}).get(name)
            if p is not None and lv and loader.live:
                _apply_live(p, lv)
        else:
            loader.live_pending.discard(name)
            data.setdefault("live", {})[name] = res
            if p is not None and not p.get("pending"):
                _apply_live(p, res)
    now = time.time()
    for name in list(loader.pending):
        if now - loader.since.get(name, now) > STUCK_S:
            loader.pending.discard(name)
            p = next((x for x in data["providers"] if x["name"] == name), None)
            if p is not None:
                p.clear()
                p.update({"name": name, "rows": [], "note": "timed out",
                          "err": "took too long"})
            changed = True
    for name in list(loader.live_pending):
        if now - loader.since.get(name, now) > STUCK_S + 2:
            loader.live_pending.discard(name)
            lv = C.live_failure((data.get("live") or {}).get(name) or {},
                                "request timed out")
            data.setdefault("live", {})[name] = lv
            p = next((x for x in data["providers"] if x["name"] == name), None)
            if p is not None and not p.get("pending"):
                _apply_live(p, lv)
            changed = True
    if changed:
        if not loader.pending and not loader.local_done:
            loader.local_done = True
            data["ts"] = time.time()
        try:
            published = _publish(data, live_enabled=loader.live)
            data.update(published)
            loader.publish_pending = False
        except C.UsageLockBusy:
            loader.publish_pending = True  # Retry on the next UI tick, never wait.



# ---------- render ----------

# UI chrome follows the live kitty theme; provider brand colours stay fixed.
import kittymux_theme  # noqa: E402

_PAL = kittymux_theme.palette_from_kitty()


def _h(rgb: int) -> str:
    return f"{rgb & 0xFFFFFF:06x}"


C_BORDER, C_DIM, C_TXT, C_NAME = _h(_PAL.line), _h(_PAL.faint), _h(_PAL.text), _h(_PAL.info)
C_OK, C_WARN, C_BAD, C_CLOCK = _h(_PAL.done), _h(_PAL.waiting), _h(_PAL.alert), _h(_PAL.accent)

_GLYPHS = {"claude": "\ue0d8", "codex": "\ue0d9",
           "cursor": "\ue0da", "gemini": "\ue0db",
           "opencode": "\ue0dc", "amp": "\ue0dd",
           "devin": "\ue0de",
           "aider": "✎", "crush": "♥", "grok": "✗"}


# Brand accent per provider — names/glyphs get this; values keep severity.
_BRAND = {"claude": "d97757", "codex": "10a37f", "cursor": "5b8ef4",
          "devin": "8b5cf6", "gemini": "4796e3", "opencode": "9ca3af",
          "amp": "f59e0b"}
_TRACK = _h(kittymux_theme.blend(_PAL.text, _PAL.bg, 0.12))  # unfilled bar segment
_ELAPSED = _h(_PAL.muted)  # window-elapsed fill (surface2)
_SEGS = tuple(_h(c) for c in (_PAL.done, _PAL.waiting, _PAL.accent, _PAL.alert))  # spend-stack colors


def _rgb(h: str, p: int) -> str:
    return f"\033[38;2;{int(h[0:2], 16) * p // 100};" \
           f"{int(h[2:4], 16) * p // 100};{int(h[4:6], 16) * p // 100}m"


def _bg(h: str) -> str:
    return f"\033[48;2;{int(h[0:2], 16)};{int(h[2:4], 16)};{int(h[4:6], 16)}m"


_ANSI_RE = re.compile(r"\x1b\[[0-9;]*m")


def _vlen(s: str) -> int:
    return len(_ANSI_RE.sub("", s))


def _pad(s: str, w: int) -> str:
    return s + " " * max(0, w - _vlen(s))


def _trunc(s: str, w: int) -> str:
    """ANSI-aware hard truncate — escapes pass through, visible cells capped."""
    out, n, i = [], 0, 0
    while i < len(s) and n < w:
        if s[i] == "\x1b":
            m = _ANSI_RE.match(s, i)
            if m:
                out.append(m.group(0))
                i = m.end()
                continue
        out.append(s[i])
        n += 1
        i += 1
    return "".join(out)


def _sev(r: dict) -> str:
    """maxed → at/over the cap; high → ≥80%; warn → ≥60%; ok otherwise."""
    pct = r.get("pct")
    if r.get("clock") or not isinstance(pct, (int, float)):
        return "ok"
    return "maxed" if pct >= 95 else "high" if pct >= 80 \
        else "warn" if pct >= 60 else "ok"


def _maxed(providers: list) -> list[str]:
    """Providers with at least one exhausted quota."""
    return [p["name"] for p in providers
            if any(_sev(r) == "maxed" for r in p["rows"])]


def _bar_color(pct: float) -> str:
    return C_OK if pct < 60 else C_WARN if pct < 85 else C_BAD


def _bar(pct: float, w: int = 10, fill: str | None = None) -> str:
    """SGR background-color cells — no glyph dependency, always crisp."""
    f = max(0, min(w, round(min(100.0, pct) / 100 * w)))
    return _bg(fill or _bar_color(pct)) + " " * f + _bg(_TRACK) + " " * (w - f) + "\033[0m"


def _stack_bar(parts: list[float], w: int = 12) -> str:
    """Proportional segments (e.g. cursor included vs bonus spend)."""
    total = sum(parts) or 1
    out, used = [], 0
    for i, v in enumerate(parts):
        n = (w - used) if i == len(parts) - 1 else round(v / total * w)
        n = max(0, min(n, w - used))
        used += n
        out.append(_bg(_SEGS[i % len(_SEGS)]) + " " * n)
    out.append(_bg(_TRACK) + " " * (w - used))
    return "".join(out) + "\033[0m"


# Period length in seconds for rows that can show a "window elapsed" bar.
_PERIODS = {"5h": 5 * 3600, "day": 86400, "wk": 7 * 86400, "mo": 30 * 86400}
_SPARK_KEYS = {"claude": "claude_fresh", "devin": "devin_tok"}


def _week_chart(hist_key: str, brand: str) -> list[tuple[str, str]]:
    """Two-row weekly chart: weekday initials over per-day burn blocks."""
    if not hist_key:
        return []
    hist = _history()
    today = datetime.fromtimestamp(time.time()).date()
    days = [(today - timedelta(days=i)).isoformat() for i in range(6, -1, -1)]
    vals = []
    for d in days:
        try:
            vals.append(float((hist.get(d) or {}).get(hist_key) or 0))
        except (TypeError, ValueError):
            vals.append(0.0)
    peak = max(vals)
    if peak == 0:
        return []
    blocks = "▁▂▃▄▅▆▇█"
    letters = " ".join("MTWTFSS"[time.strptime(d, "%Y-%m-%d").tm_wday] for d in days)
    bars = " ".join(blocks[min(7, round(v / peak * 7))] for v in vals)
    return [(f"   week    {letters}", C_DIM),
            (f"   {'':<7} {_rgb(brand, 100)}{bars}\033[0m", C_TXT)]


def _live_tag(data: dict) -> str:
    return " · live" if any(v.get("rows") for v in (data.get("live") or {}).values()
                           if isinstance(v, dict)) else ""


def _headline(p: dict) -> tuple[list[dict], dict | None]:
    """Split a provider's rows into quota rows and the headline text row."""
    pcts = [r for r in p["rows"] if "pct" in r]
    texts = [r for r in p["rows"] if "pct" not in r]
    return pcts, (texts[0] if texts else None)


def build_summary(data: dict, sel: int, status: str = "",
                  spin: str = "◐") -> list[tuple[str, str]]:
    """One scannable row per provider; sel marks the focused row with ▸."""
    age = int(time.time() - data["ts"]) if data.get("ts") else 0
    tag = status or (f"cached {age}s" if data.get("ts") else "loading")
    maxed = _maxed(data["providers"])
    badge = _rgb(C_BAD, 100) + f"✗ {'/'.join(maxed)} maxed " + "\033[0m" \
        if maxed else ""
    rows = [(" Usage", C_TXT),
            (f" Provider limits  ·  {badge}{tag}{_live_tag(data)}", C_DIM),
            ("", C_DIM)]
    for i, p in enumerate(data["providers"]):
        mark = "▸" if i == sel else " "
        sev_worst = "maxed" if p["name"] in maxed else "ok"
        brand = _BRAND.get(p["name"], C_NAME)
        name = _pad(f"{_rgb(C_BAD if sev_worst == 'maxed' else brand, 100)}"
                    f"{_GLYPHS.get(p['name'], '·')} {p['name']}\033[0m", 10)
        if p.get("pending"):
            rows.append((f" {mark} {name} {spin} {p.get('note') or 'scanning…'}",
                         C_DIM))
            continue
        if p.get("err"):
            rows.append((f" {mark} {name} {p.get('err')}", C_BAD))
            continue
        pcts, text = _headline(p)
        if not pcts:
            tail = (text or {}).get("text") or p.get("note") or "—"
            if p.get("live_error"):
                tail += " · " + p["live_error"]
            color = C_BAD if sev_worst == "maxed" or "limit hit" in tail else C_DIM
            rows.append((f" {mark} {name} {tail}", color))
            continue
        r0 = pcts[0]
        color = C_BAD if _sev(r0) == "maxed" else \
            C_CLOCK if r0.get("clock") else _bar_color(r0["pct"])
        tail = r0["label"] + (" elapsed" if r0.get("clock") else
                              " exhausted" if _sev(r0) == "maxed" else "")
        if r0.get("reset"):
            tail += f" · {r0['reset']}"
        # Secondary quotas: the most exhausted surfaces first, in its own colour.
        rest = sorted(pcts[1:], key=lambda r: _sev(r) == "maxed", reverse=True)
        for r in rest[:2]:
            s = f"{r['label']} {r['pct']:.0f}%" + (" elapsed" if r.get("clock") else "")
            if _sev(r) == "maxed":
                tail += f" · {_rgb(C_BAD, 100)}{s} exhausted\033[0m{_rgb(color, 100)}"
            else:
                tail += f" · {s}"
        if p.get("live_error"):
            tail += " · " + p["live_error"]
        fill = C_BAD if _sev(r0) == "maxed" else C_WARN if _sev(r0) == "warn" else C_CLOCK
        rows.append((f" {mark} {name} {_bar(r0['pct'], 12, fill)} "
                     f"{r0['pct']:>3.0f}%", color))
        rows.append((f"     {tail}", C_DIM))
        rows.append(("", C_DIM))
    spark = _sparkline("burn")
    if spark:
        rows.append((f"   7d burn  {spark}", C_DIM))
    rows.append(("", C_DIM))
    rows.append((" j/k move · ⏎ detail · a all · r refresh · q", C_DIM))
    return rows


def build_detail(p: dict, spin: str = "◐") -> list[tuple[str, str]]:
    """All rows for one provider — the old dense section, scoped down."""
    brand = _BRAND.get(p["name"], C_NAME)
    name = _GLYPHS.get(p["name"], "·") + " " + p["name"]
    rows = [(f" {name} ", brand), ("", C_DIM)]
    if p.get("pending") or p.get("err"):
        note = f"{spin} {p.get('note') or 'scanning…'}" \
            if p.get("pending") else p.get("err") or "error"
        rows.append((f"   {note}", C_DIM if p.get("pending") else C_BAD))
        rows.append(("", C_DIM))
        rows.append((" h/← back · r refresh · q", C_DIM))
        return rows
    for r in p["rows"]:
        label = r["label"]
        if "pct" in r:
            sev = _sev(r)
            reset = f" · {r['reset']}" if r.get("reset") else ""
            word = " elapsed" if r.get("clock") else " exhausted" if sev == "maxed" else ""
            color = C_BAD if sev == "maxed" else \
                C_CLOCK if r.get("clock") else _bar_color(r["pct"])
            fill = C_BAD if sev == "maxed" else brand
            rows.append((f"   {label:<7} {_bar(r['pct'], 12, fill)} "
                         f"{r['pct']:.0f}%{word}{reset}", color))
            rem = r.get("rem_s") or 0
            period = _PERIODS.get(label)
            if period and rem > 0 and not r.get("clock"):
                el = max(0.0, min(1.0, 1 - rem / period)) * 100
                rows.append((f"   {'win':<7} {_bar(el, 12, _ELAPSED)} {el:.0f}% elapsed", C_DIM))
        elif "stack" in r:
            rows.append((f"   {label:<7} {_stack_bar(r['stack'])} {r.get('text', '')}", C_TXT))
        else:
            hit = label == "cap" or "limit hit" in (r.get("text") or "")
            rows.append((f"   {label:<7} {r.get('text', '')}",
                         C_BAD if hit else C_TXT))
    if not p["rows"]:
        rows.append((f"   {p.get('note') or '—'}", C_DIM))
    if p.get("note") and p["rows"]:
        rows.append((f"   {p['note']}", C_DIM))
    if p.get("live_error"):
        rows.append((f"   {p['live_error']}", C_DIM))
    chart = _week_chart(_SPARK_KEYS.get(p["name"], ""), brand)
    if chart:
        rows += chart
    else:
        spark = _sparkline("burn")
        if spark:
            rows.append((f"   7d      {spark}", C_DIM))
    rows.append(("", C_DIM))
    rows.append((" h/← back · r refresh · q", C_DIM))
    return rows


def build_all(data: dict, status: str = "", spin: str = "◐") -> list[tuple[str, str]]:
    """The classic dense dump — everything at once, one key away."""
    tag = f" · {status}" if status else ""
    rows = [(f" agent usage · all{tag}{_live_tag(data)} ", C_NAME), ("", C_DIM)]
    for p in data["providers"]:
        brand = _BRAND.get(p["name"], C_NAME)
        name = _pad(f"{_rgb(brand, 100)}{_GLYPHS.get(p['name'], '·')} {p['name']}\033[0m", 10)
        if p.get("pending"):
            rows.append((f"   {name} {spin} {p.get('note') or 'scanning…'}",
                         C_DIM))
            continue
        if p.get("err"):
            rows.append((f"   {name} {p.get('err')}", C_BAD))
            continue
        if not p["rows"]:
            rows.append((f"   {name} {p.get('live_error') or p.get('note') or '—'}", C_DIM))
            continue
        for i, r in enumerate(p["rows"]):
            note = f" · {p['note']}" if i == 0 and p.get("note") else ""
            if i == 0 and p.get("live_error"):
                note += " · " + p["live_error"]
            if "pct" in r:
                sev = _sev(r)
                reset = f" · {r['reset']}" if r.get("reset") else ""
                word = " elapsed" if r.get("clock") else " exhausted" if sev == "maxed" else ""
                color = C_BAD if sev == "maxed" else \
                    C_CLOCK if r.get("clock") else _bar_color(r["pct"])
                fill = C_BAD if sev == "maxed" else brand
                rows.append((f"   {name} {r['label']} {_bar(r['pct'], 10, fill)} "
                             f"{r['pct']:.0f}%{word}{reset}{note}", color))
            elif "stack" in r:
                rows.append((f"   {name} {r['label']} {_stack_bar(r['stack'])} {r.get('text', '')}{note}", C_TXT))
            else:
                hit = r["label"] == "cap" or "limit hit" in (r.get("text") or "")
                rows.append((f"   {name} {r['label']} {r.get('text', '')}{note}",
                             C_BAD if hit else C_TXT))
    spark = _sparkline("burn")
    if spark:
        rows.append((f"   7d burn  {spark}", C_DIM))
    rows.append(("", C_DIM))
    rows.append((" a summary · r refresh · q", C_DIM))
    return rows



def _respawn(loader: Loader, data: dict) -> Loader:
    """New loader for 'r'/auto-refresh: errored or empty providers go back
    to skeletons; populated rows stay visible while fresh data loads."""
    loader = Loader(loader.mods)
    for p in data["providers"]:
        if p.get("pending") or p.get("err") \
                or (not p["rows"] and p.get("note") in (None, "scanning…")):
            name = p["name"]
            p.clear()
            p.update(_skeleton(name))
    loader.start(C.LIVE)
    return loader


def main(argv=None) -> None:
    argv = argv if argv is not None else sys.argv[1:]
    if "--collect-only" in argv:
        d = collect()
        deadline = time.monotonic() + 1.5
        while True:
            try:
                _publish(d, live_enabled=C.LIVE)
                return
            except C.UsageLockBusy:
                if time.monotonic() >= deadline:
                    raise SystemExit(1)
                time.sleep(0.1)
    if "--once" in argv:
        for text, fg in build_all(get_data(force=False)):
            print(f"{_rgb(fg, 100)}{text}")
        print("\033[0m", end="")
        return
    raise SystemExit("kittymux_usagecollect: use --collect-only or --once")

if __name__ == "__main__":
    main()
