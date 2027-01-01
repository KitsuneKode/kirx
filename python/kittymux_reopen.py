"""Starting kitty shows again what the last one left: the tabs kept in Rex (kittymux_kept), where they were. No kitty imports.

The layout comes from the autosave of the kitty that showed them last; each pane in it names its terminal, and the pane's program
(`kirx rex keep --was`) shows that terminal if it still runs, and otherwise starts what the line says: a shell in the same folder, or the
question whether to resume the agent's conversation. kitty opens the file as its own `startup_session`, so the tabs are there with
the window. Nothing is opened twice: a terminal that a window shows is not in the file, and who starts kitty for something of their own
(a command, a folder, a class, a session) gets that and no more."""
from __future__ import annotations

import glob
import json
import os
import re
import shlex
import threading
import time

import kittymux_kept as K
import kittymux_resume

NAME = ".kitty-session"              # kitty names a session after its file: this one has no name, so the tabs belong to none
OWN = ("-d", "--directory", "--working-directory", "--session", "--hold", "--class", "--app-id", "--name", "--title", "-T", "--detach", "--version", "--help")


def plain_start(argv: list[str]) -> bool:
    """Was kitty started just to have a kitty?"""
    rest = argv[1:]
    takes_value = ("-o", "--override", "-c", "--config", "--start-as", "--listen-on", "--instance-group", "--position", "--grab-keyboard")
    while rest:
        head, rest = rest[0], rest[1:]
        if not head.startswith("-") or head.split("=", 1)[0] in OWN:
            return False
        if head in takes_value and "=" not in head:
            rest = rest[1:]
    return True


def users_own(path: str, depth: int = 3) -> bool:
    """Does the kitty config name a startup session itself?"""
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            lines = f.read(1 << 20).splitlines()
    except OSError:
        return False
    for line in lines:
        word, _, rest = line.strip().partition(" ")
        rest = rest.strip()
        if word == "startup_session" and rest not in ("", "none"):
            return True
        if word == "include" and depth and users_own(os.path.join(os.path.dirname(path), os.path.expandvars(os.path.expanduser(rest))), depth - 1):
            return True
    return False


def tabs(text: str) -> list[list[str]]:
    """A session file in pieces that stand or fall together: each tab, and what is before the first."""
    out: list[list[str]] = [[]]
    for line in text.splitlines():
        if line.startswith(("new_tab", "new_os_window")) and not (line.startswith("new_tab") and out[-1] and out[-1][-1].startswith("new_os_window")):
            out.append([])
        out[-1].append(line)
    return out


_LINE = re.compile(rf"{K.WAS}=([0-9A-Za-z-]+):")


def without(text: str, gone) -> str:
    """The layout without the panes whose terminal `gone(id)`: closed on purpose since it was saved. A pane that names none has the id ""."""
    out = []
    for tab in tabs(text):
        kept = [line for line in tab if not (line.startswith("launch") and gone(m[1] if (m := _LINE.search(line)) else ""))]
        if len(kept) != len(tab) and not any(line.startswith("launch") for line in kept):
            kept = [line for line in kept if line.startswith(("new_os_window", "os_window_"))]       # a tab without a pane would open a shell
        out += kept
    return "\n".join(out) + "\n"


def inert(text: str) -> str:
    """The layout without what would run again by itself. Nobody asked for that: a build or a `git push` that was going on must not start
    once more because kitty did, nor `claude -p`. A shell opens in the same folder. An agent asks first (resume-prompt), and what still runs
    in Rex is shown whatever its line says."""
    out = []
    for line in text.splitlines():
        if line.startswith("#"):
            continue
        if line.startswith("launch"):
            words = shlex.split(line)
            for i, word in enumerate(words):
                if word.startswith(kittymux_resume.UNSERIALIZE):
                    note = json.loads(word.removeprefix(kittymux_resume.UNSERIALIZE))
                    note.pop("cmd_at_shell_startup", None)
                    words[i] = kittymux_resume.UNSERIALIZE + json.dumps(note)
            start = kittymux_resume._command_start(words)
            if "resume-prompt" not in words[start:start + 4]:
                del words[start:]
            line = shlex.join(words)
        out.append(line)
    return "\n".join(out) + "\n"


def session(sdir: str, env=None) -> str:
    """The session to open now, or "": nothing was left."""
    files = glob.glob(os.path.join(sdir, "sessions", "autosave-*.kitty-session"))
    newest = lambda paths: max((p for p in paths if os.path.exists(p)), key=os.path.getmtime, default="")
    if not os.path.isdir(K.folder(env)):                      # the first kitty since the computer or the login started
        path = newest(files)
        text = _read(path)
        return inert(text) if f"{K.WAS}=" in text else ""
    left = [v for v in K.views(env) if not v["shown"] and v["server"] == K.server(env) and not os.path.exists(f"/proc/{v['kitty']}")]
    if not left:
        return ""
    here = {v["id"] for v in left}
    saved = {os.path.join(sdir, "sessions", f"autosave-{v['kitty']}.kitty-session") for v in left}
    text = _read(newest(saved))
    text = without(text, lambda block: block and block not in here) if text else ""
    for v in left:
        if v["id"] not in text and v["alive"]:                # opened after the last save
            text += "new_tab\nlaunch " + shlex.join(["--cwd=" + K.cwd(v), f"--env={K.WAS}={K.was(v)}", *K.agent(v)]) + "\n"
    return inert(text) if "launch" in text else ""


def _read(path: str) -> str:
    try:
        with open(path, encoding="utf-8") as f:
            return f.read(8 << 20)
    except (OSError, ValueError):
        return ""


def conf(sdir: str, env=None) -> str:
    """The line for kitty's config while it starts, or ""."""
    env = os.environ if env is None else env
    import kittymux_switches
    if env.get("KITTYMUX_PANEL") == "1" or not kittymux_switches.enabled("rex-persist", sdir, env):
        return ""
    if not K.LINUX or not env.get("XDG_RUNTIME_DIR") or not K.server(env):           # Rex itself may be gone: the layout comes back all the same
        return ""
    with open("/proc/self/cmdline", "rb") as f:
        argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0")[:-1]]
    config = os.path.join(env.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), "kitty.conf")
    if not plain_start(argv) or users_own(config):
        return ""
    text = session(sdir, env)
    if not text:
        return ""
    path = os.path.join(env["XDG_RUNTIME_DIR"], "kirx", NAME)
    os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
        f.write(text)
    # Until its own first save this is this kitty's layout too: closed in its first seconds, it must come back the same. What names no
    # terminal yet gets one as it opens, and its own view file says so.
    text = without(text, lambda block: not block)
    import kittymux_sessionfile
    threading.Thread(target=kittymux_sessionfile.publish, args=(os.path.join(sdir, "sessions"), os.getpid(), time.time_ns(), text), daemon=True).start()
    return f"startup_session {path}\n"
