# kittymux agent table — the one place that knows agent CLIs.
# Pure Python (no kitty imports). Glyphs live in the PUA icon font built by
# tools/build-icons.py (aider/crush/grok fall back to plain symbols).

import os
import re
from typing import Iterable, NamedTuple

import kittymux_state


class Agent(NamedTuple):
    glyph: str
    brand: int  # plain 0xRRGGBB


AGENTS: dict[str, Agent] = {
    "claude":       Agent("", 0xd97757),
    "codex":        Agent("", 0x10a37f),
    "cursor-agent": Agent("", 0x5b8ef4),
    "cursor":       Agent("", 0x5b8ef4),
    "gemini":       Agent("", 0x4e8cff),
    "opencode":     Agent("", 0xfab283),
    "amp":          Agent("", 0xf5c2e7),
    "devin":        Agent("", 0x8b5cf6),
    "agy":          Agent("\ue0ef", 0x3186ff),
    "antigravity":  Agent("\ue0ef", 0x3186ff),
    "aider":        Agent("✎", 0xa6e3a1),
    "crush":        Agent("♥", 0xf38ba8),
    "grok":         Agent("\ue0f1", 0xd0d0d0),
    "droid":        Agent("\ue0f0", 0xee6018),     # Factory
    "qwen":         Agent("\ue0f2", 0x615ced),
    "kimi":         Agent("\ue0f3", 0x1783ff),
    "goose":        Agent("\ue0f4", 0xe0a458),
    "kilo":         Agent("\ue0f5", 0xf0e442),
    "vibe":         Agent("\ue0f6", 0xfa520f),     # Mistral Vibe
    "junie":        Agent("\ue0f7", 0xfe315d),
    "auggie":       Agent("\ue0f8", 0x4fd1c5),
    "kiro-cli":     Agent("\ue0fa", 0x9046ff),
    "kiro":         Agent("\ue0fa", 0x9046ff),
}
# The one map from an agent CLI to the SVG in assets/icons (tools/build-icons.py). Notify PNGs stay
# named by the agent (assets/notify/<agent>.png): a shell copies the SVG, the desktop notification does not.
# aider and crush have no mark. Everything that names a brand file calls brand_of; do not keep a second table.
BRANDS: dict[str, str] = {
    "claude": "claude",
    "codex": "openai",
    "cursor-agent": "cursor",
    "cursor": "cursor",
    "gemini": "googlegemini",
    "opencode": "opencode",
    "amp": "amp",
    "devin": "devin",
    "agy": "antigravity",
    "antigravity": "antigravity",
    "grok": "grok",
    "droid": "factorydroid",
    "qwen": "qwen",
    "kimi": "kimi",
    "goose": "goose",
    "kilo": "kilo",
    "vibe": "mistralvibe",
    "junie": "junie",
    "auggie": "auggie",
    "kiro-cli": "kiro",
    "kiro": "kiro",
}
FALLBACK = Agent("⚡", 0x94e2d5)
MASCOT_GLYPH = "\ue0f9"      # the kittymux mascot (assets/icons/kittymux.svg → the icon font)


def brand_of(agent: str) -> str:
    """Basename of this agent's mark in assets/icons, or "" when we have none (aider, crush, a tool prompt)."""
    return BRANDS.get(str(agent or "").strip().lower(), "")


def compact_age(seconds) -> str:
    """"" under a minute, then 5m, 59m, 2h, 47h, 3d — short enough to sit beside a state glyph in a narrow bar."""
    try:
        s = float(seconds)
    except (TypeError, ValueError):
        return ""
    if s < 60:
        return ""
    return f"{int(s // 60)}m" if s < 3600 else f"{int(s // 3600)}h" if s < 172800 else f"{int(s // 86400)}d"


def countdown(seconds) -> str:
    """Time left, rounded to the NEAREST unit (an age floors: "at least 5m"; a countdown that floors says 1h when the agent
    beside it says "resets in 2h"). Never under 1m: it is about to lift."""
    s = max(float(seconds), 60.0)
    if s < 3570:
        return f"{max(1, round(s / 60))}m"
    if s < 172800:
        return f"{max(1, round(s / 3600))}h"
    return f"{round(s / 86400)}d"


_AGED_STATES = ("waiting", "limited", "error", "done", "working")


def state_age(state: str, ts_state, now: float, minimum: float = 60.0, reset_at=None, wall=None) -> str:
    """How long the tab has been in its current state, as compact text — only for states where it matters (waiting / limited / done / working) and from `minimum` seconds on (a
    reply that took 8 s is not news). `ts_state` and `now` are the same monotonic clock (the scanner runs inside the kitty that draws the bar).
    A LIMITED tab whose reset time is known says when it lifts instead ("↻12m": what you can act on, not how long ago it hit); `reset_at` and `wall` are epoch seconds."""
    if state not in _AGED_STATES:
        return ""
    if state == "limited" and reset_at is not None and wall is not None:
        try:
            remaining = float(reset_at) - float(wall)
        except (TypeError, ValueError):
            remaining = 0.0
        if remaining > 0:
            return "\u21bb" + countdown(remaining)
    try:
        age = float(now) - float(ts_state)
    except (TypeError, ValueError):
        return ""
    return compact_age(age) if age >= minimum else ""


def font_fingerprint(font_path: str) -> str | None:
    """size + content hash of the icon font: what a kitty loaded is identified by WHAT the file holds, not by when it was last written."""
    import hashlib
    try:
        with open(font_path, "rb") as f:
            data = f.read()
    except OSError:
        return None
    return f"{len(data)}:{hashlib.sha256(data).hexdigest()[:20]}"


def glyph_font_loaded(font_path: str, process_start: float, remembered: dict | None = None) -> bool:
    """Has THIS kitty loaded the current icon font? kitty reads fonts once, at start, so a glyph added by a later install draws as a box until that kitty restarts.

    Judged by content. `remembered` is a dict that lives as long as the kitty process: the first time it is asked, the file's fingerprint is stored — but only if the file is
    not newer than the process (then it IS what kitty loaded; a newer file may hold glyphs kitty never saw, so nothing is remembered and the glyph stays hidden). Later calls
    compare the file now with that fingerprint: a re-install of the SAME font (every `kittymux upgrade` used to rewrite the file and bump its timestamp, hiding the mascot in
    every running kitty) changes nothing; a font with new glyphs differs, so the new glyph is held back until a restart. Without `remembered`, the timestamp rule alone applies."""
    try:
        newer_than_process = os.stat(font_path).st_mtime > process_start + 3.0       # /proc start time is only 1 s accurate
    except OSError:
        return False
    if remembered is None:
        return not newer_than_process
    now = font_fingerprint(font_path)
    if "fp" not in remembered:
        remembered["fp"] = "" if newer_than_process else (now or "")
    return bool(now) and now == remembered["fp"]


# Short, common words: matched only as the command itself (`kilo`) or as the script a runtime/shell
# runs (`node /…/bin/kilo`), never as just any argument (`nvim vibe`, `cat goose`).
_STRICT = frozenset({"droid", "qwen", "kimi", "goose", "kilo", "vibe", "junie", "auggie", "kiro"})
_RUNTIMES = frozenset({"node", "nodejs", "bun", "deno", "python", "python3", "uv", "uvx", "npx", "bunx", "sh", "bash", "zsh"})


def command_argv(argv: Iterable[str]) -> tuple[list[str], int]:
    """(the program's own argv, how many leading tokens were the relay). `mux-pty -- agent …` is the
    transport: the agent is what follows `--`. The shift is an index into the original argv."""
    args = [str(a) for a in argv]
    if args and os.path.basename(args[0]).lower() == "mux-pty" and "--" in args:
        shift = args.index("--") + 1
        return args[shift:], shift
    return args, 0


def agent_in(cmdline_args: Iterable[str], user_vars=None, status=None) -> str | None:
    """The known agent CLI this command line runs, else None. Ordinary agent names match any
    argument's basename (lowercased); the short common ones in _STRICT only where a command goes."""
    args, _shift = command_argv(cmdline_args)
    if "rex" in args and "attach" in args:
        i = args.index("rex")
        if i in (1, 2) and args[i + 1:i + 2] == ["attach"] and os.path.basename(args[i - 1]) in ("kittymux", "kirx"):
            # A target, label or socket name in the attach argv is never an agent command.
            import kittymux_psp
            uv = user_vars or {}
            rec = status or kittymux_psp.read_var(uv) or {}
            for value in (rec.get("app"), rec.get("id")):
                name = str(value or "").lower().split("/", 1)[0]
                if name in AGENTS:
                    return name
            if uv.get("kittymux_rex_session") and uv.get("kittymux_rex_block") == args[-1]:
                name = str(uv.get("kittymux_rex_agent") or "").lower()
                return name if name in AGENTS else None
            return None
    for i, arg in enumerate(args):
        name = os.path.basename(arg).lower()
        if name not in AGENTS:
            continue
        if name in _STRICT and not (i == 0 or (i == 1 and os.path.basename(args[0]).lower() in _RUNTIMES)):
            continue
        return name
    return None


STATES = ("working", "waiting", "limited", "error", "done", "idle")
NEEDS_YOU = ("waiting", "limited")      # states that ask for the user (jump queue, notifications, counts)
PICKER_STATES = ("waiting", "limited", "error", "working", "done")


def picker_state(state: str) -> str:
    """The join picker's row mark. `error` is kept (it has a glyph); idle and unknown are blank."""
    return state if state in PICKER_STATES else ""
SCAN_FRESH = 8.0                        # seconds: how old the watcher's own verdict may be and still be trusted


def resolve_status(entry: dict | None, has_agent: bool, now: float,
                   stale_after: float = 15.0) -> str:
    """Status of a pane's agent: working | waiting | limited | error | done | idle | "" (no agent).

    The watcher (pane-state.py + kittymux_state.py) resolves each agent pane from what is
    on its screen plus agent hooks, and stores the verdict as `state` with a `ts_scan`
    heartbeat. While that heartbeat is fresh the verdict is the answer — one source of truth
    for the tab bar, the deck, the panel and the jump queue. If the watcher is not scanning
    (older install, timer lost) we degrade gracefully: an explicit hook status, else recent
    title activity. A quiet title is NEVER read as "waiting" — silence is not evidence.
    Everything is ignored once no agent process is in the pane, so a crash can never leave
    a ghost "working" marker."""
    if not has_agent:
        return ""
    entry = entry or {}
    state = entry.get("state")
    if state in STATES and 0 <= now - float(entry.get("ts_scan") or 0) < SCAN_FRESH:
        return state
    explicit = entry.get("status")
    if explicit in STATES:
        return explicit
    ts = float(entry.get("ts_title") or 0)
    return "working" if ts and (now - ts) < 6.0 else "idle"


def fresh_verdict(entry: dict | None, now: float) -> str:
    """The scanner's verdict for a pane, or "" when it is absent, stale, or the pane has no agent."""
    entry = entry or {}
    state = entry.get("state")
    if state in STATES and 0 <= now - float(entry.get("ts_scan") or 0) < SCAN_FRESH:
        return state
    return ""


def identify(window: dict) -> tuple[str | None, str | None]:
    """(agent name, tool name) for a `kitty @ ls` window, from its foreground processes. A tool is
    only reported when no agent runs there."""
    procs = window.get("foreground_processes") or []
    for proc in procs:
        name = agent_in(proc.get("cmdline") or [], window.get("user_vars"))
        if name:
            return name, None
    return None, tool_in(p.get("cmdline") or [] for p in procs)


def pane_chips(panes: dict, window_ids: Iterable, now: float, limit: int = 4) -> list[tuple[str, str]]:
    """[(agent name, state)] for the agent panes of one tab, in window order — what the bar shows
    for a split tab instead of "N panes". Panes without a fresh scanner verdict (plain shells,
    unscanned) are left out."""
    out = []
    for wid in window_ids:
        entry = panes.get(str(wid)) or {}
        state = fresh_verdict(entry, now)
        if state and entry.get("agent") in AGENTS:
            out.append((entry["agent"], state))
    return out[:limit]


def tab_verdict(panes: dict, window_ids: Iterable, active_id, active_has_agent: bool, now: float,
                stale_after: float = 15.0) -> tuple[str, str]:
    """(state, window id) for a whole tab: its panes rolled up, most important state first
    (limited > waiting > error > working > done > idle). A split asking a question must light the tab
    even when another pane has focus. The active pane keeps its full fallback chain
    (hooks, title); the others count only on a fresh scanner verdict. Ties go to the active pane."""
    active_id = str(active_id)
    best_state, best_wid = "", ""
    for wid in [active_id] + [str(w) for w in window_ids if str(w) != active_id]:
        entry = panes.get(wid)
        if wid == active_id:
            state = resolve_status(entry, active_has_agent, now, stale_after)
        else:
            state = fresh_verdict(entry, now)
        if kittymux_state.PRIORITY.get(state, 0) > kittymux_state.PRIORITY.get(best_state, 0):
            best_state, best_wid = state, wid
    return best_state, best_wid


def merge_scan(panes: dict | None, scan: dict | None) -> dict:
    """panes-<pid>.json (hook status, title activity) + scan-<pid>.json (the scanner's verdicts)
    → one entry per window, ready for resolve_status/resolve_msg. Inputs are not modified."""
    out = {k: dict(v) for k, v in (panes or {}).items() if isinstance(v, dict)}
    for wid, v in (scan or {}).items():
        if not isinstance(v, dict):
            continue
        e = out.setdefault(str(wid), {})
        e["wid"] = str(wid)                                  # consumers that only hold the entry (the bar) can look the window up elsewhere
        for k in ("state", "reason", "agent", "ts_scan", "ts_state", "reset_at", "activity"):
            if k in v:
                e[k] = v[k]
    return out


def load_panes(panes_path: str) -> dict:
    """Read panes-<pid>.json and its sibling scan-<pid>.json (same directory) and merge them.
    Missing or unreadable files just contribute nothing."""
    import json

    def _read(path: str) -> dict:
        try:
            with open(path, encoding="utf-8") as f:
                data = json.load(f)
            return data if isinstance(data, dict) else {}
        except (OSError, ValueError):
            return {}

    head, tail = os.path.split(panes_path)
    scan_path = os.path.join(head, tail.replace("panes-", "scan-", 1)) if tail.startswith("panes-") else ""
    return merge_scan(_read(panes_path), _read(scan_path) if scan_path else {})


# Shape + colour: state must be readable without colour vision, and calm — no orbs.
#   working  a quarter-turning circle ◐◓◑◒ that steps every 3 s (calm: never a continuous spin)
#   waiting  a bold "!"   (the only one that asks for you)
#   limited  a bold "⊘"   (usage limit / quota exhausted — nothing will happen until you act)
#   error    a "✕"        (the agent reported a failure; the message stays; not a completion)
#   done     a dim "✓"    (finished while you were away; clears when you look)
#   unread   a faint "•"  (output arrived in a tab that has no agent)
# A circle filling a quarter at a time: it reads as work turning over. The braille dots
# it replaced (⠋⠙⠹…) sat tiny and grey at the row's end and read as a "⋮" menu button.
SPINNER = "◐◓◑◒"
# status icons agents put in front of their window title (spinners, bullets, Droid's ⛬) — most fonts
# have no glyph for them (a box in the bar), and the bar draws its own state mark and agent logo
_TITLE_PREFIX = re.compile(r"^[\s⠁-⣿✳✻✽✦•●◐◓◑◒∙·⛬.-]+")


def strip_title_prefix(title: str) -> str:
    return _TITLE_PREFIX.sub("", title or "").strip()


_NAMES = {"claude": ("claude code", "claude"), "agy": ("antigravity", "agy"), "cursor-agent": ("cursor agent", "cursor-agent", "cursor"),
          "droid": ("factory droid", "droid"), "vibe": ("mistral vibe", "vibe"), "kiro-cli": ("kiro cli", "kiro-cli", "kiro"),
          "kiro": ("kiro", "kiro cli")}


def strip_agent_prefix(title: str, agent: str | None) -> str:
    """Drop a leading "<agent>: " from a title — the agent's logo already says it ("devin: Review PRs" →
    "Review PRs"). Left alone when nothing but the name would remain."""
    if not agent or not title:
        return title
    names = sorted(_NAMES.get(agent, (agent,)), key=len, reverse=True)
    m = re.match(r"^\s*(?:%s)\s*[:\-–—]\s*(.+)$" % "|".join(re.escape(n) for n in names), title, re.I)
    return m.group(1).strip() if m and m.group(1).strip() else title

def is_default_title(title: str, agent: str | None) -> bool:
    """True when a window title is only the agent's own product name ("Claude Code", "Codex CLI") — what a freshly resumed agent, or one that never
    names its conversation, sets. It says nothing about THIS conversation, so the bar shows the project instead."""
    if not agent or not title:
        return False
    t = re.sub(r"\s+", " ", title).strip().lower()
    for name in _NAMES.get(agent, (agent,)):
        n = name.lower()
        if t in (n, n + " code", n + " cli", n + " agent"):
            return True
    return False


def product_label(agent: str) -> str:
    """The words drawn for an agent that has not named this conversation ("Claude Code", "Codex"). The same names `is_default_title` knows."""
    if agent in _STYLED:
        return _STYLED[agent]
    raw = _NAMES.get(agent, (str(agent).replace("-", " "),))[0]
    return " ".join(part[:1].upper() + part[1:] for part in raw.split())


_STYLED = {"opencode": "OpenCode", "kiro-cli": "Kiro CLI", "kiro": "Kiro"}      # products whose own spelling is not a plain capital


# The short word each state is called wherever there is room for a word (the pixel panel, a pane header's pill).
STATE_WORDS = {"working": "Working", "waiting": "Needs you", "done": "Finished", "error": "Error", "limited": "Limited",
               "idle": "Idle"}
STATE_GLYPH = {"working": SPINNER[0], "waiting": "!", "limited": "⊘", "error": "✕", "done": "✓", "unread": "•"}
# Calm: the working glyph STEPS once every 3 s (the same beat as the panel's ring), it never spins. A 10 fps spinner redrew the
# whole bar ten times a second while any agent worked (about 70% of a core under software GL, measured by tests/shot_premium.sh).
SPINNER_FPS = 1 / 3.0


def state_glyph(state: str, now: float | None = None, animate: bool = True) -> str:
    """Glyph for a state; `working` animates with the clock (pass `now` in tests). `animate=False` (the `motion` switch off) is one still frame."""
    if state == "working" and animate:
        import time as _t
        t = _t.monotonic() if now is None else now
        return SPINNER[int(t * SPINNER_FPS) % len(SPINNER)]
    return STATE_GLYPH.get(state, "")


_CTRL = {c: " " for c in list(range(0, 32)) + [127] + list(range(0x80, 0xA0))}


def sanitize_text(text, limit: int = 120) -> str:
    """One line, control characters replaced, bounded. Text that arrives from a terminal
    user variable is drawn straight into the tab bar — never trust it."""
    return " ".join(str(text).translate(_CTRL).split())[:limit]


def resolve_msg(entry: dict | None, status: str) -> str:
    """The one-line reason an agent needs you / finished: the hook's message, else the line the
    watcher spotted on screen (the prompt's question, the limit notice). '' otherwise."""
    if status not in ("waiting", "done", "limited", "error"):
        return ""
    entry = entry or {}
    if status == "error":
        # The scanner's reason is the OSC 7501 failure. A hook `msg` from an earlier waiting turn stays
        # until a later hook clears it, and must not hide the failure.
        return sanitize_text(entry.get("reason") or entry.get("msg") or "")
    return sanitize_text(entry.get("msg") or (entry.get("reason") if status != "done" else "") or "")


# ── quiet glyphs for non-agent tools ─────────────────────────────────────────
# Agents get their brand logo; well-known tools get their real logo rendered
# quiet (kittymux icons font, BMP mirrors U+E0E1+). Tools without a logo keep a
# small muted Nerd Font glyph; a plain shell gets nothing. Order = priority:
# an editor beats the node process it spawned.
TOOLS: dict[str, str] = {}
for _glyph, _names in (
    ("\ue0e9", ("nvim", "vim", "vi", "hx", "helix", "micro", "nano", "emacs")),
    ("\ue0e8", ("git", "lazygit", "tig", "gitui")),
    ("\ue0e2", ("docker", "docker-compose", "podman", "lazydocker")),
    ("\ue0e3", ("kubectl", "k9s", "helm", "kubectx", "kubens", "stern")),
    ("\uf233", ("ssh", "mosh", "mosh-client")),
    ("\ue0ea", ("psql", "pgcli")),
    ("\ue76e", ("mysql", "mycli", "sqlite3", "redis-cli")),
    ("\uf080", ("htop", "btop", "top", "glances", "nvtop")),
    ("\uf02d", ("man", "less", "bat")),
    ("\ue0e4", ("cargo", "rustc")),
    ("\ue0e5", ("go",)),
    ("\ue0e6", ("python", "python3", "ipython", "uv", "uvx", "pytest", "pip", "pip3")),
    ("\ue0e7", ("node", "npx")),
    ("\ue0e1", ("bun", "bunx")),
    ("\ue0eb", ("deno",)),
    ("\ue0ee", ("npm",)),
    ("\ue0ec", ("pnpm",)),
    ("\ue0ed", ("yarn",)),
    ("\uf233", ("t3", "t3code")),           # T3 Code's server (`t3`, which execs the app's t3code binary)
):
    for _n in _names:
        TOOLS[_n] = _glyph
_TOOL_RANK = {name: i for i, name in enumerate(TOOLS)}

# The same tools' marks as assets/icons basenames, for the pixel tab bar (kittymux_barpx). A tool missing here (ssh, btop,
# man…) gets the drawn shell prompt rather than a made-up logo.
TOOL_MARKS: dict[str, str] = {}
for _mark, _names in (
    ("neovim", ("nvim", "vim", "vi", "hx", "helix", "micro", "nano", "emacs")),
    ("git", ("git", "lazygit", "tig", "gitui")),
    ("docker", ("docker", "docker-compose", "podman", "lazydocker")),
    ("kubernetes", ("kubectl", "k9s", "helm", "kubectx", "kubens", "stern")),
    ("postgresql", ("psql", "pgcli")),
    ("rust", ("cargo", "rustc")),
    ("go", ("go",)),
    ("python", ("python", "python3", "ipython", "uv", "uvx", "pytest", "pip", "pip3")),
    ("nodedotjs", ("node", "npx")),
    ("bun", ("bun", "bunx")),
    ("deno", ("deno",)),
    ("npm", ("npm",)),
    ("pnpm", ("pnpm",)),
    ("yarn", ("yarn",)),
    ("t3code", ("t3", "t3code")),
):
    for _n in _names:
        TOOL_MARKS[_n] = _mark

# A program whose mark is a brand (an app, not a language or a tool): its tile wears the brand, like an agent's.
TOOL_TINTS = {"t3code": 0x3B2A8C}
_WRAPPERS = {"env", "sudo", "doas", "command", "exec", "nohup", "time"}


def tool_in(cmdlines: Iterable[Iterable[str]]) -> str | None:
    """Best-known tool among the foreground processes' command lines, else None.

    Only the program itself counts (argv[0], or the program after a `--` wrapper
    separator or after env/sudo-style wrappers) — never arbitrary arguments, so
    `git commit -m vim` is git, not vim."""
    best: str | None = None
    for cmdline in cmdlines:
        argv, _shift = command_argv(cmdline)
        if "--" in argv:                         # `trmw --profile x -- nvim file`
            argv = argv[argv.index("--") + 1:]
        while argv and os.path.basename(argv[0]).lower() in _WRAPPERS:
            argv = argv[1:]
        if not argv:
            continue
        name = os.path.basename(argv[0]).lower().lstrip("-")
        if name in TOOLS and (best is None or _TOOL_RANK[name] < _TOOL_RANK[best]):
            best = name
    return best


_SHELLS = frozenset({"zsh", "bash", "sh", "fish", "dash", "nu", "ksh", "tcsh", "xonsh", "elvish"})
# options of a wrapper that take the next word as their value: `sudo -u root htop` runs htop, not "root"
_WRAPPER_VALUE_OPTS = {"sudo": {"-u", "-g", "-C", "-D", "-h", "-p", "-r", "-t", "-U", "-T"}, "doas": {"-u", "-C"},
                       "env": {"-u", "-C", "-S", "--unset", "--chdir"}, "time": {"-f", "-o", "--format", "--output"}}
_LAUNCHERS = _WRAPPERS | {"trmw"}               # programs whose own `--` separates them from the program they start
# a word fit to be drawn in a pane label: short and plain; never code, an assignment, a path with spaces or a credential-shaped token
_SAFE_WORD = re.compile(r"[A-Za-z][A-Za-z0-9._+:-]{0,23}")
_KEYLIKE = re.compile(r"(?=[A-Za-z0-9]*\d)(?=[A-Za-z0-9]*[A-Za-z])[A-Za-z0-9]{12,}")


def _program_words(cmdline) -> list[str]:
    """argv of the program a pane runs: without the relay (`mux-pty --`), a launcher's `--`, and env/sudo-style wrappers with their options."""
    argv, _shift = command_argv(cmdline or [])
    while argv:
        head = os.path.basename(argv[0]).lower()
        if head not in _LAUNCHERS:
            break
        rest = argv[1:]
        if "--" in rest and head not in _WRAPPERS:
            argv = rest[rest.index("--") + 1:]
            continue
        takes = _WRAPPER_VALUE_OPTS.get(head, set())
        i = 0
        while i < len(rest):
            tok = rest[i]
            if tok == "--":
                i += 1
                break
            if tok.startswith("-"):
                i += 2 if tok in takes else 1
            elif head == "env" and "=" in tok:
                i += 1
            else:
                break
        argv = rest[i:]
    return argv


def _safe_word(word: str) -> str:
    """`word` when it is fit to show in a label, else '' (kittymux_journal's redaction has the last word on credential shapes)."""
    if not word or not _SAFE_WORD.fullmatch(word) or _KEYLIKE.search(word):
        return ""
    try:
        import kittymux_journal
        if kittymux_journal.redact_argv([word])[0] != word:
            return ""
    except Exception:
        return ""
    return word


def running_label(window: dict) -> str:
    """What runs in a pane, in a word or two: an agent's product name ("Codex"), else the foreground program and its first
    non-flag argument when that word is plain ("pnpm dev", "nvim README.md"), else the shell ("zsh"). '' when kitty reports no
    process. Never an inline script, an assignment or anything credential-shaped: the label is drawn in the panel."""
    procs = (window or {}).get("foreground_processes") or []
    for proc in procs:
        name = agent_in(proc.get("cmdline") or [], window.get("user_vars"))
        if name:
            return product_label(name)
    shell = ""
    for proc in reversed(procs):
        argv = _program_words(proc.get("cmdline"))
        if not argv:
            continue
        prog = _safe_word(os.path.basename(argv[0]).lstrip("-"))
        if not prog:
            continue
        if prog.lower() in _SHELLS:
            shell = shell or prog
            continue
        word = ""
        for arg in argv[1:]:
            if arg == "--":
                break
            if arg.startswith("-"):
                if arg in ("-c", "-e", "--eval", "--command"):
                    break                                    # what follows is code: show the program alone
                continue
            word = os.path.basename(arg.rstrip("/")) if "/" in arg else arg
            break
        word = _safe_word(word)
        return f"{prog} {word}".strip()
    return shell
