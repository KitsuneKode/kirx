"""kittymux_meters — one model for every provider's usage (pure: no kitty imports, no I/O).

A collector returns rows (`label`, `pct`, `reset`, `text`, …, and numeric sidecars `rem_s`, `window_s`, `tok`, `cached`, `sess`, `turns`, `ago_s`,
`state`). The panel does not draw rows, it draws METERS, of four kinds, so a new provider needs no UI code:

  quota    {kind, label, pct, rem_s, window_s, clock}      a gauge: used share, time to reset, the window it belongs to
  counter  {kind, label, value, unit, series, chips}       a number
  state    {kind, label, text, tone}                       a chip; tone is calm | warm | hot | muted
  spend    {kind, label, amount, parts, text}              money, with the plan's share when the collector knows it

`meters()` reads the sidecars when a row has them and falls back to the row's label and text when it does not, so an old cache file written
before the sidecars existed still draws. Anything it cannot make sense of becomes a muted `state` meter with the text it was given
(cleaned), never a guess. Never raises, never returns a non-finite number."""
from __future__ import annotations

import math
import re
import unicodedata

import kittymux_place

PERIODS = {"5h": 5 * 3600, "day": 86400, "wk": 7 * 86400, "week": 7 * 86400, "mo": 30 * 86400}
LABEL_MAX = 12
_NOT_PLANS = {"not installed", "—", "no usage data", "collector error", "session totals · modified today"}
_UNITS = {"k": 1e3, "m": 1e6, "g": 1e9, "": 1.0}
_WAIT = re.compile(r"(?:(\d+)\s*d(?:ays?)?)?\s*(?:(\d+)\s*h(?:ours?)?)?\s*(?:(\d+)\s*m(?:in(?:ute)?s?)?)?\s*$")
_TOK = re.compile(r"([\d.]+)\s*([kKmMgG]?)\s*tok")
_CACHED = re.compile(r"\+\s*([\d.]+)\s*([kKmMgG]?)\s*cached")
_COUNT = re.compile(r"(\d+)\s*(sess|turns)")


def num(v) -> float | None:
    """A finite number or None (bools are not numbers here)."""
    if isinstance(v, bool) or not isinstance(v, (int, float)):
        return None
    try:
        f = float(v)
    except OverflowError:
        return None
    return f if math.isfinite(f) else None


def parse_wait(text) -> float | None:
    """'resets in 3h 50m' / 'in 4d 19h' / 'in 9m' / 'in 42 minutes' / 'resets now' → seconds. None when it is not a wait."""
    if not isinstance(text, str):
        return None
    t = text.strip().lower()
    if t.endswith("now") and "in " not in t:
        return 0.0
    i = t.rfind("in ")
    if i < 0:
        return None
    m = _WAIT.fullmatch(t[i + 3:].strip())
    if not m or not any(m.groups()):
        return None
    d, h, mm = (int(x) if x else 0 for x in m.groups())
    return float(d * 86400 + h * 3600 + mm * 60)


def _tokens(num_text: str, unit: str) -> float | None:
    try:
        return float(num_text) * _UNITS[unit.lower()]
    except (ValueError, KeyError):
        return None


MAX_ROWS = 64                      # rows read per provider: a cache can claim thousands, a card shows a handful
RAW_MAX = 1024                     # characters of any one field looked at before cleaning (cleaning and regexes cost by length)


def _label(raw) -> str:
    return kittymux_place.clean(str(raw if raw is not None else "")[:RAW_MAX])[:LABEL_MAX]


def _clean(raw, limit: int = 60) -> str:
    return kittymux_place.clean(str(raw if raw is not None else "")[:RAW_MAX])[:limit]


def quota(label: str, pct: float, rem_s=None, window_s=None, clock: bool = False) -> dict:
    return {"kind": "quota", "label": label, "pct": max(0.0, min(100.0, pct)), "rem_s": rem_s, "window_s": window_s, "clock": bool(clock)}


def state(label: str, text: str, tone: str = "muted") -> dict:
    return {"kind": "state", "label": label, "text": text, "tone": tone if tone in ("calm", "warm", "hot", "muted") else "muted"}


def _row_to_meters(row: dict) -> list[dict]:
    label = _label(row.get("label"))
    pct = num(row.get("pct"))
    text = _clean(row.get("text"))
    if pct is not None:
        rem = num(row.get("rem_s"))
        if rem is None:
            rem = parse_wait(row.get("reset"))
        window = num(row.get("window_s")) or PERIODS.get(label.lower())
        if label.lower() == "cap":                                    # Claude's cap: 100 % while it lasts, with the time it lasts
            return [state("cap", "limit hit", "hot")] + ([] if rem is None else [{"kind": "quota", "label": "cap", "pct": 100.0, "rem_s": max(0.0, rem), "window_s": None, "clock": False}])
        return [quota(label, pct, None if rem is None else max(0.0, rem), window, bool(row.get("clock")))]
    st = _clean(row.get("state"), 24)
    low = text.lower()
    tok = num(row.get("tok"))
    if tok is None:
        m = _TOK.search(text)
        tok = _tokens(*m.groups()) if m else None
    if tok is not None and low and ("tok" in low or row.get("tok") is not None):
        cached = num(row.get("cached"))
        if cached is None:
            cm = _CACHED.search(text)
            cached = _tokens(*cm.groups()) if cm else None
        counts = dict((u, int(n)) for n, u in _COUNT.findall(text))
        sess = num(row.get("sess"))
        sess = counts.get("sess") if sess is None else int(sess)
        turns = num(row.get("turns"))
        turns = counts.get("turns") if turns is None else int(turns)
        chips = []
        if sess:
            chips.append(f"{sess} session{'' if sess == 1 else 's'}")
        if turns:
            chips.append(f"{turns} turns")
        if cached:
            chips.append(f"+{_short(cached)} cache")
        return [{"kind": "counter", "label": label, "value": tok, "unit": "tok", "series": None, "chips": chips}]
    if label.lower() == "spend" or row.get("stack") is not None:
        stack = [v for v in (num(x) for x in (row.get("stack") or [])) if v is not None and v > 0] if isinstance(row.get("stack"), list) else []
        return [{"kind": "spend", "label": "spend", "amount": None, "parts": stack, "text": text}]
    if label.lower() == "today" and ("lines" in low or num(row.get("lines")) is not None):
        m = re.search(r"(\d+)\s*lines", text)
        ai = re.search(r"(\d+)\s*%\s*AI", text)
        lines = num(row.get("lines"))
        ai_pct = num(row.get("ai_pct"))
        chip = f"{round(ai_pct)}% AI" if ai_pct is not None else f"{ai.group(1)}% AI" if ai else ""
        return [{"kind": "counter", "label": "today", "value": lines if lines is not None else float(m.group(1)) if m else 0.0,
                 "unit": "lines", "series": None, "chips": [chip] if chip else []}]
    if label.lower() == "plan" and ("·" in text or row.get("plan")):
        plan, status = _clean(row.get("plan"), 20), _clean(row.get("status"), 20)
        if not plan:
            plan, _, status = (x.strip() for x in text.partition("·"))
        return [state("plan", plan or "?", "muted"), state("status", status or "?", "calm" if status.lower() in ("active", "trialing") else "warm")]
    if low.startswith("window closed") or low == "idle" or st == "closed":
        return [state(label or "5h", "closed" if low != "idle" else "idle", "muted")]
    if label.lower() == "cap" or low.startswith("limit hit"):
        return [state("cap", ("hit " + text.split("hit", 1)[1].strip()) if "hit" in text else text, "warm")]
    if label.lower() in ("last",) and text:
        return [state("last", text, "muted")]
    if not text and not label:
        return []
    return [state(label or "info", text or "?", "muted")]


def _short(n: float) -> str:
    return f"{n / 1e9:.1f}G" if n >= 1e9 else f"{n / 1e6:.1f}M" if n >= 1e6 else f"{n / 1e3:.0f}k" if n >= 1e3 else str(int(n))


def meters(provider) -> list[dict]:
    """Every meter a provider has, quotas first, then counters, states, spend. Never raises."""
    if not isinstance(provider, dict):
        return []
    out: list[dict] = []
    for row in (provider.get("rows") if isinstance(provider.get("rows"), list) else [])[:MAX_ROWS]:
        if isinstance(row, dict):
            try:
                out += _row_to_meters(row)
            except Exception:
                continue
    order = {"quota": 0, "counter": 1, "state": 2, "spend": 3}
    return sorted(out, key=lambda m: order.get(m["kind"], 9))      # sorted() is stable: the collector's order holds within a kind


def plan_of(provider) -> str:
    """A short plan name (codex's `plus`) from `note`; a sentence in `note` is a status, not a plan."""
    note = _clean(provider.get("note") if isinstance(provider, dict) else "", 20)
    return "" if not note or note.lower() in _NOT_PLANS or " " in note else note


def summary(provider) -> dict:
    """What the provider strip needs: `status` (ok | pending | error | missing | empty), the worst used share, and a tone."""
    if not isinstance(provider, dict):
        return {"name": "?", "status": "empty", "worst": None, "tone": "muted", "plan": ""}
    name = _clean(provider.get("name") or "provider", 20).lower()
    note = _clean(provider.get("note"), 40).lower()
    ms = meters(provider)
    status = ("pending" if provider.get("pending") else "error" if provider.get("err") or note == "collector error"
              else "missing" if note == "not installed" else "ok" if ms else "empty")
    shares = [m["pct"] for m in ms if m["kind"] == "quota" and not m.get("clock")]
    worst = max(shares) if shares else None
    if worst is not None:
        tone = "hot" if worst >= 100 else "warm" if worst >= 80 else "calm"
    elif any(m["kind"] == "state" and m["tone"] == "hot" for m in ms):
        tone = "hot"
    elif any(m["kind"] == "state" and m["tone"] == "warm" for m in ms):
        tone = "warm"
    else:
        tone = "calm" if status == "ok" else "muted"
    return {"name": name, "status": status, "worst": worst, "tone": tone, "plan": plan_of(provider)}


PROVIDER_OF = {"claude": "claude", "codex": "codex", "cursor-agent": "cursor", "cursor": "cursor", "devin": "devin"}   # agent CLI name -> usage provider


def hint(provider) -> str:
    """One short phrase about how much room a provider has, for a list where you CHOOSE an agent: the worst quota (`5h 99% used`), `limit hit`
    when something is exhausted, nothing when there is no limit to measure. Plain text, safe to print."""
    if not isinstance(provider, dict):
        return ""
    quotas = [m for m in meters(provider) if m["kind"] == "quota" and not m.get("clock")]
    if not quotas:
        return ""
    worst = max(quotas, key=lambda m: m["pct"])
    if worst["pct"] >= 100:
        return "limit hit" + (f", resets {_span(worst['rem_s'])}" if worst.get("rem_s") else "")
    label = worst["label"] or "quota"
    return f"{label} {round(worst['pct'])}% used"


def _span(seconds) -> str:
    m = int((num(seconds) or 0) // 60)
    d, rem = divmod(m, 1440)
    h, mm = divmod(rem, 60)
    return f"{d}d {h}h" if d and h else f"{d}d" if d else f"{h}h {mm}m" if h and mm else f"{h}h" if h else f"{max(m, 1)}m"


def hints_for(providers, agents) -> dict:
    """{agent name: hint} for the agents in `agents` whose provider is in `providers` (the usage cache's list) and has something to say."""
    by_name = {}
    for p in providers if isinstance(providers, list) else []:
        if isinstance(p, dict):
            by_name[_clean(p.get("name"), 20).lower()] = p
    out = {}
    for agent in agents:
        h = hint(by_name.get(PROVIDER_OF.get(agent, "")))
        if h:
            out[agent] = h
    return out


MIN_USED = 3
MIN_WINDOW_SHARE = .05
MIN_OBSERVED_S = 600
MAX_SAMPLE_AGE = 900


def pace(used, remaining, window, sample_age=0):
    """Tone, fraction of time left, seconds to exhaustion at the observed rate.
    A reset and a duration together identify the start. No elapsed time means no rate.
    """
    used, remaining, window, age = map(num, (used, remaining, window, sample_age))
    if used is None or used < 0:
        return "muted", None, None
    used = min(100, used)
    if not remaining or not window or age is None or not 0 <= age <= MAX_SAMPLE_AGE or remaining <= 0 or remaining + age >= window:
        return ("hot" if used == 100 else "muted"), None, None
    marker = remaining / window
    if used == 100:
        return "hot", marker, None
    # Only time before the observation contributed to the measured rate.
    # Reading the cache later cannot extend a forecast's deadline.
    observed = window - remaining - age
    if used < MIN_USED or observed < max(MIN_OBSERVED_S, window * MIN_WINDOW_SHARE):
        return "muted", None, None
    if (100 - used) * window >= 100 * (remaining + age):
        return "calm", marker, None
    end = observed * (100 - used) / used - age
    if end <= 0:
        return "muted", None, None  # only a new observation can confirm exhaustion
    return ("hot" if end <= 1800 else "warm"), marker, end


def display_name(value, limit=48):
    """Check the entire input before truncating. A clipped address still identifies someone."""
    if not isinstance(value, str):
        return ""
    value = "".join(c for c in value if unicodedata.category(c) != "Cs" and
                    c not in "\u061c\u200e\u200f\u202a\u202b\u202c\u202d\u202e\u2066\u2067\u2068\u2069")
    normalized = unicodedata.normalize("NFKC", value)
    return "" if "@" in normalized or "%40" in normalized else _clean(value, limit)


def accounts(provider):
    """Local default plus configured folders, or the shared cache's own list, never its flattened rows."""
    source = provider.get("accounts")
    if not isinstance(source, list):
        extra = provider.get("extra_accounts")
        source = [provider] + (extra if isinstance(extra, list) else [])
    for i, account in enumerate(source[:32]):
        if not isinstance(account, dict) or summary(account)["status"] == "missing":
            continue
        plan = display_name(account.get("plan") or account.get("note"), 24)
        if not account.get("plan"):
            plan = plan_of({"note": plan})
        rows = account.get("rows")
        if not plan and isinstance(rows, list):
            plan = next((display_name(r.get("plan"), 24) for r in rows[:MAX_ROWS]
                         if isinstance(r, dict) and r.get("plan")), "")
        label = display_name(account.get("label"))
        yield account, label or plan or f"Account {i+1}", plan
