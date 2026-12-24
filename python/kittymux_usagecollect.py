"""Usage collection, coordination and publication. What it finds is shown by the usage page (`kittymux_pages.usage`)."""
import importlib.util
import json
import math
import os
import re
import sys
import copy
import time
from pathlib import Path
from datetime import date, datetime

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
    raise SystemExit("kittymux_usagecollect: use --collect-only")


if __name__ == "__main__":
    main()
