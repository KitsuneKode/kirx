# kittymux switches — every on/off setting in one catalog.
#
# Pure Python, no kitty imports. A switch is DATA: what a person calls it, one sentence about it, its default, how much it can change, and how it was spelled
# before this module existed (an environment variable and a flag file whose names are older than the catalog). `resolve` answers "on or off, and why"; `set_switch`
# writes at most one flag file. The Settings view and `kirx settings` all read this, so none of them owns a file name.
#
# Precedence, unchanged: environment variable > flag file in the state directory > default. If both flag files exist the `-off` one wins.
# `tests/test_switches.py` keeps the OLD inline expressions as the specification and checks the catalog against them for every combination.

from __future__ import annotations

import os
from dataclasses import dataclass

NONE, NETWORK, FOCUS, RESUME = "none", "network", "focus", "resume"
LIVE, PLANNED = "live", "planned"

GROUPS = ("Sidebar and tabs", "Notifications", "Safety and recovery", "Opt-in")

_GENERIC_OFF = frozenset({"0", "off", "false", "no"})
_GENERIC_ON = frozenset({"1", "on", "true", "yes"})
OFF_CHOICES = ("never", "off")     # the choice that is the plain switch turned off: same file, same environment values


@dataclass(frozen=True)
class Switch:
    id: str
    group: str
    label: str                     # what a person calls it
    help: str                      # one sentence, at most 90 characters
    default: bool
    status: str = LIVE             # LIVE | PLANNED (saved, nothing reads it yet)
    risk: str = NONE               # what turning it ON changes beyond the screen: NETWORK | FOCUS | RESUME
    consequence: str = ""          # shown before a risky switch is turned on
    # how it was spelled before the catalog (unset = the generic spelling)
    env: tuple[str, ...] = ()      # environment variables, first one set (to a value that means something) wins
    env_off: frozenset = _GENERIC_OFF
    env_on: frozenset = _GENERIC_ON
    flag_off: str = ""             # file in the state directory that switches it off
    flag_on: str = ""              # file that switches it on
    asked: bool = False            # kirX asks for it once: each answer leaves a file, and with neither file nobody has answered yet
    choices: tuple[tuple[str, str], ...] = ()      # (value, label) of a setting with more than on and off; the first is the default. See `choice`

    def env_names(self) -> tuple[str, ...]:
        return self.env or ("KITTYMUX_" + self.id.upper().replace("-", "_"),)

    def off_file(self) -> str:
        return self.flag_off or f"{self.id}-off"

    def on_file(self) -> str:
        return self.flag_on or f"{self.id}-on"

    def file_for(self, value: str) -> str:
        """The flag file that says `value` of a setting with choices; "" for the default."""
        return "" if value == self.choices[0][0] else self.off_file() if value in OFF_CHOICES else f"{self.id}-{value}"


def _legacy_off(var: str, flag: str) -> dict:
    """A default-on switch as it was always spelled: only the value `0` turns it off, only the file `<x>-off`."""
    return dict(env=(var,), env_off=frozenset({"0"}), env_on=frozenset(), flag_off=flag)


def _legacy_on(var: str, values: tuple[str, ...], flag: str) -> dict:
    """A default-off switch as it was always spelled: only the listed values turn it on, only the file `flag`."""
    return dict(env=(var,), env_on=frozenset(values), env_off=frozenset(), flag_on=flag)


CATALOG: tuple[Switch, ...] = (
    # ── Bar ────────────────────────────────────────────────────────────────────────────────────────────────────────────
    Switch("pxbar", "Sidebar and tabs", "Drawn sidebar", "Draw the sidebar as a picture. Off, or when nothing here can draw: plain text cells.", True),
    Switch("hide-single-tab", "Sidebar and tabs", "Hide a lone tab", "Hide the drawn top or bottom bar when only one tab is open.", False),
    Switch("cards", "Sidebar and tabs", "Pane cards", "Rounded panes with the left sidebar or rail. Requires the native encoder.", False),
    Switch("card-focus-color", "Sidebar and tabs", "Coloured focus outline", "Use kitty’s active border colour for the focused pane card.", False),
    Switch("panetitle", "Sidebar and tabs", "Task in pane headers", "Each pane's header names its task, folder and state (needs kitty 0.49.2).", True),
    Switch("titles", "Sidebar and tabs", "Tidy tab names", "A tab is called by its task or project, never by an agent's reply.", True),
    # ── Notifications ──────────────────────────────────────────────────────────────────────────────────────────────────
    Switch("notify", "Notifications", "Needs-you popups", "A desktop notification when an agent you are not looking at needs you.", True,
           **_legacy_off("KITTYMUX_NOTIFY", "notify-off")),
    Switch("notify-done", "Notifications", "Completion popups", "A notification when a run of 15 seconds or more finishes.", True,
           **_legacy_off("KITTYMUX_NOTIFY_DONE", "notify-done-off")),
    Switch("bell", "Notifications", "Bell", "A window-manager flash when an agent needs you (skipped where it would steal focus).", True,
           **_legacy_off("KITTYMUX_BELL", "bell-off")),
    Switch("notify-private", "Notifications", "Private notifications", "Popups and the inbox say that something happened, never what was on screen.", False,
           **_legacy_on("KITTYMUX_NOTIFY_PRIVATE", ("1",), "notify-private")),
    Switch("ring", "Notifications", "Mark the pane that needs you", "In plain cells, the divider beside a pane that needs you takes the bell colour.", True),
    Switch("sudo", "Notifications", "Password prompts", "A notification when sudo, doas, su or pkexec waits in a pane you are not in.", True),
    Switch("loginprompt", "Notifications", "Login prompts", "The same for ssh and git asking for a passphrase, a password or to trust a host.", True),
    Switch("pkgprompt", "Notifications", "Package prompts", "The same for pacman, paru, yay, apt and dnf waiting for a yes or a no.", True),
    # ── Safety and recovery ────────────────────────────────────────────────────────────────────────────────────────────
    Switch("autosave", "Safety and recovery", "Autosave sessions", "Save the layout and its agents now and then, so a crash can be restored.", True,
           **_legacy_off("KITTYMUX_AUTOSAVE", "autosave-off")),
    Switch("closeguard", "Safety and recovery", "Ask before closing", "Automatic asks when a program runs, or something finished that you have not seen.", True,
           choices=(("auto", "Automatic"), ("always", "Always"), ("never", "Never"))),
    Switch("undo-close", "Safety and recovery", "Undo close", "A closed tab or pane keeps running, out of sight, and can come back for this long.", True,
           choices=(("30s", "30 seconds"), ("1m", "1 minute"), ("5m", "5 minutes"), ("off", "Off"))),
    Switch("journal", "Safety and recovery", "Session journal", "Remember every agent session: what it ran, how long, in which folder.", True,
           **_legacy_off("KITTYMUX_JOURNAL", "journal-off")),
    Switch("changes", "Safety and recovery", "Track what an agent changed", "Take a snapshot at a run's start and end (never written into your repo).", True,
           **_legacy_off("KITTYMUX_CHANGES", "changes-off")),
    Switch("rex-persist", "Safety and recovery", "Keep tabs running", "Shells and agents go on when kitty closes. Needs Rex.", False, asked=True,
           flag_on="rex-persist-on", flag_off="rex-persist-off"),
    Switch("rex-links", "Safety and recovery", "Open remote localhost links", "Forward a localhost link when you open it in a remote Rex pane.", True),
    Switch("socketlink", "Safety and recovery", "Legacy socket link", "A link at /tmp/mykitty-<pid> so scripts written for listen_on in /tmp still work.", True),
    # ── Opt-in ─────────────────────────────────────────────────────────────────────────────────────────────────────────
    Switch("attention", "Opt-in", "Let a bell move focus", "A bell may switch you to the window that rang it.", False, risk=FOCUS,
           consequence="A bell from any window can pull you to that window, and on some compositors to another workspace.",
           **_legacy_on("KITTYMUX_ATTENTION", ("1",), "attention-on")),
    Switch("resume-auto", "Opt-in", "Resume agents without asking", "A restored agent resumes its conversation straight away.", False, risk=RESUME,
           consequence="Restoring a session will start every saved agent again with its saved flags, without asking first.",
           **_legacy_on("KITTYMUX_RESUME", ("auto",), "resume-auto")),
    Switch("relay", "Opt-in", "Agent status relay", "Spawned agents run behind a small relay that hears the status they report (OSC 7501).", False),
    Switch("usage-live", "Opt-in", "Live usage requests", "Ask each provider for your quota, with your own login.", False, risk=NETWORK,
           consequence="kirX will contact each provider's API with your own login to read your quotas, about every 5 minutes.",
           **_legacy_on("KITTYMUX_USAGE_LIVE", ("1", "on", "true", "yes"), "usage-live-on")),
    Switch("trail", "Opt-in", "Cursor trail", "When the cursor jumps, a short trail follows it (kitty's own, drawn on the GPU).", False,
           flag_on="cursor-trail-on"),
    Switch("rex-autoreattach", "Opt-in", "Auto-reattach Rex on start", "Return to your last local Rex workspace when kitty starts.", False,
           flag_on="rex-autoreattach-on"),
)

BY_ID = {s.id: s for s in CATALOG}
IDS = tuple(s.id for s in CATALOG)


def state_dir(env=None) -> str:
    env = os.environ if env is None else env
    return env.get("KITTYMUX_STATE") or os.path.join(env.get("XDG_STATE_HOME") or os.path.expanduser("~/.local/state"), "kittymux")


def get(name: str) -> Switch:
    try:
        return BY_ID[name]
    except KeyError:
        raise ValueError(f"unknown setting {name!r} (known: {', '.join(IDS)})") from None


# The one choice that is not on or off. `auto`: kirX's own library when built, else Cairo, else text.
PAINTERS = ("auto", "rust", "cairo")


def painter(sdir: str | None = None, env=None) -> tuple[str, str]:
    """(what draws the pictures, where that was said: 'env', 'file' or 'default'). A word nobody knows counts as not said."""
    env = os.environ if env is None else env
    word = env.get("KITTYMUX_PAINTER", "").strip().lower()
    if word in PAINTERS:
        return word, "env"
    try:
        with open(os.path.join(sdir or state_dir(env), "painter"), encoding="utf-8") as f:
            word = f.read(20).strip().lower()
    except (OSError, UnicodeDecodeError):
        return "auto", "default"
    return (word, "file") if word in PAINTERS else ("auto", "default")


def set_painter(sdir: str, word: str) -> None:
    """Remember the choice; `auto` is the default, so it leaves no file."""
    if word not in PAINTERS:
        raise ValueError(f"unknown painter {word!r} (known: {', '.join(PAINTERS)})")
    path = os.path.join(sdir, "painter")
    if word == "auto":
        if os.path.exists(path):
            os.remove(path)
        return
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        f.write(word + "\n")


def resolve(name: str, sdir: str | None = None, env=None) -> tuple[bool, str, str]:
    """(on, where, what): `where` is 'env', 'flag' or 'default'; `what` names the variable or the file that decided it ('' for the default)."""
    sw = get(name)
    env = os.environ if env is None else env
    if sw.choices:
        value, where, what = choice(name, sdir, env)
        return value not in OFF_CHOICES, where, what
    for var in sw.env_names():
        raw = env.get(var, "").strip().lower()
        if raw in sw.env_off:
            return False, "env", var
        if raw in sw.env_on:
            return True, "env", var
    sdir = sdir or state_dir(env)
    if os.path.exists(os.path.join(sdir, sw.off_file())):
        return False, "flag", sw.off_file()
    if os.path.exists(os.path.join(sdir, sw.on_file())):
        return True, "flag", sw.on_file()
    return sw.default, "default", ""


def choice(name: str, sdir: str | None = None, env=None) -> tuple[str, str, str]:
    """(value, where, what) of a setting with `choices`, decided as `resolve` does. On and off still mean something: off is its
    "never" or "off", on is the default."""
    sw = get(name)
    env = os.environ if env is None else env
    values = [v for v, _label in sw.choices]
    off = next(v for v in values if v in OFF_CHOICES)
    for var in sw.env_names():
        raw = env.get(var, "").strip().lower()
        value = raw if raw in values else off if raw in sw.env_off else values[0] if raw in sw.env_on else ""
        if value:
            return value, "env", var
    sdir = sdir or state_dir(env)
    for value in sorted(values[1:], key=lambda v: v != off):
        if os.path.exists(os.path.join(sdir, sw.file_for(value))):
            return value, "flag", sw.file_for(value)
    if os.path.exists(os.path.join(sdir, sw.on_file())):
        return values[0], "flag", sw.on_file()
    return values[0], "default", ""


def label(name: str, value: str) -> str:
    return dict(get(name).choices)[value]


def set_choice(sdir: str, name: str, value: str) -> None:
    """Persist one of the setting's choices as at most one flag file."""
    sw = get(name)
    if value not in dict(sw.choices):
        raise ValueError(f"{name} is one of: {', '.join(v for v, _label in sw.choices)}" if sw.choices else f"{name} is on or off")
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    _clear(sdir, sw)
    if sw.file_for(value):
        open(os.path.join(sdir, sw.file_for(value)), "a").close()


def next_choice(name: str, sdir: str | None = None, env=None) -> str:
    values = [v for v, _label in get(name).choices]
    return values[(values.index(choice(name, sdir, env)[0]) + 1) % len(values)]


def step(name: str, on: bool) -> tuple[str, ...]:
    """What `kirx settings` is told when the row is picked: the other way, or the next choice."""
    return ("next", name) if get(name).choices else ("off" if on else "on", name, "--yes")


def _clear(sdir: str, sw: Switch) -> bool:
    gone = False
    for fname in {sw.off_file(), sw.on_file(), *(sw.file_for(v) for v, _label in sw.choices[1:])}:
        try:
            os.unlink(os.path.join(sdir, fname))
            gone = True
        except FileNotFoundError:
            pass
    return gone


def enabled(name: str, sdir: str | None = None, env=None) -> bool:
    return resolve(name, sdir, env)[0]


def unanswered(name: str, sdir: str | None = None, env=None) -> bool:
    """Is this one that kirX asks about, and nobody has said yes or no?"""
    return get(name).asked and resolve(name, sdir, env)[1] == "default"


def source(name: str, sdir: str | None = None, env=None) -> tuple[bool, str]:
    on, where, _ = resolve(name, sdir, env)
    return on, where


def set_switch(sdir: str, name: str, on: bool) -> None:
    """Persist the choice as at most one flag file: none when it equals the default, unless that is an answer (`asked`). Raises OSError when the state directory cannot be written."""
    sw = get(name)
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    if on and sw.choices and resolve(name, sdir, {})[0]:
        return                                   # on already, one way or another
    _clear(sdir, sw)
    if on != sw.default or sw.asked:
        open(os.path.join(sdir, sw.on_file() if on else sw.off_file()), "a").close()


def reset(sdir: str, names) -> list[str]:
    """Back to the default for each of `names` (the flag files go; an environment variable is not ours to touch). Returns the ids whose file was removed."""
    changed = []
    for name in names:
        if _clear(sdir, get(name)):
            changed.append(name)
    return changed


def by_group() -> list[tuple[str, list[Switch]]]:
    return [(g, [s for s in CATALOG if s.group == g]) for g in GROUPS]


PRESETS = ("minimal", "default", "full", "pixel", "kirx", "rex")       # names scripts and notes from before may still use


def apply_preset(sdir: str, preset: str) -> list[str]:
    """kirX has one look: every preset name puts the look back to it. Returns the ids that changed."""
    if preset not in PRESETS:
        raise ValueError(f"unknown preset {preset!r} (known: {', '.join(PRESETS)})")
    return reset(sdir, [s.id for s in CATALOG if s.group == GROUPS[0]])
