"""Starting kitty shows again what the last one left: the tabs kept in Rex (kittymux_kept), where they were. No kitty imports.

The layout comes from the autosave of the kitty that showed them last; each pane in it names its terminal, and the pane's program
(`kirx rex keep --was`) shows that terminal if it still runs, and otherwise starts what the line says: a shell in the same folder, or the
question whether to resume the agent's conversation. kitty opens the file as its own `startup_session`, so the tabs are there with
the window.

The saved file is only read, never trusted: each line is built again from the few words known here, so a file cannot make kitty run
anything. Nothing is opened twice: one kitty claims what another one left before it reads it, and holds that for as long as it lives. Who
starts kitty for something of their own (a command, a folder, a class, a session) gets that and no more."""
from __future__ import annotations

import fcntl
import fnmatch
import glob
import json
import os
import re
import shlex
import shutil
import sys
import threading
import time
import types

import kittymux_files
import kittymux_kept as K
import kittymux_resume as resume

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


def configs(argv: list[str], env) -> list[str]:
    """The files kitty reads: the ones it was given, or its usual one."""
    given = [w.partition("=")[2] if "=" in w else after for w, after in zip(argv[1:], [*argv[2:], ""]) if w.split("=", 1)[0] in ("-c", "--config")]
    usual = env.get("KITTY_CONFIG_DIRECTORY") or os.path.join(env.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kitty")
    return [os.path.abspath(os.path.expanduser(path)) for path in given] or [os.path.join(usual, "kitty.conf")]


def users_own(path: str) -> bool:
    """Does the kitty config name a startup session itself, in any file kitty reads for it? What cannot be read whole may do so: then yes."""
    import kittymux_keymap
    parts, whole = kittymux_keymap._read_config(os.path.dirname(path), path)
    lines = [line for _name, mine in parts for line in mine]
    for word, rest in (line.split(None, 1) for line in lines if len(line.split(None, 1)) == 2):
        if word == "startup_session" and rest.strip() != "none":
            return True
        if word == "envinclude":
            lines += [line for name, text in os.environ.items() if fnmatch.fnmatchcase(name, rest.strip()) for line in text.splitlines()]
        if word == "geninclude" and os.path.basename(rest.strip()) != "kittymux_layout.py":      # it is not run here: does it speak of one?
            said = kittymux_files.read_text(os.path.realpath(os.path.join(os.path.dirname(path), os.path.expandvars(os.path.expanduser(rest.strip())))), 1 << 20)
            if said is None or "startup_session" in said:
                return True
    return not whole


def tabs(text: str) -> list[list[str]]:
    """A session file in pieces that stand or fall together: each tab, and what is before the first."""
    out: list[list[str]] = [[]]
    for line in text.splitlines():
        if line.startswith(("new_tab", "new_os_window")) and not (line.startswith("new_tab") and out[-1] and out[-1][-1].startswith("new_os_window")):
            out.append([])
        out[-1].append(line)
    return out


_LINE = re.compile(rf"{K.WAS}=([0-9A-Za-z-]+):")
_NUMBER = re.compile(rf"{resume.UNSERIALIZE}{{\"id\": (\d+)")
DONE = b"done"
_RT = sys.modules.setdefault("_kittymux_reopen_rt", types.SimpleNamespace(claims=[]))      # open files: the claims of this kitty


def without(text: str, gone) -> str:
    """The layout without the panes that `gone(terminal, number of the window)`: closed on purpose since it was saved. Each is "" when the line names none."""
    out, name = [], lambda what, line: m[1] if (m := what.search(line)) else ""
    for tab in tabs(text):
        kept = [line for line in tab if not (line.startswith("launch") and gone(name(_LINE, line), name(_NUMBER, line)))]
        if len(kept) != len(tab) and not any(line.startswith("launch") for line in kept):
            kept = [line for line in kept if line.startswith(("new_os_window", "os_window_"))]       # a tab without a pane would open a shell
        out += kept
    return "\n".join(out) + "\n"


PLACE = {"new_tab", "new_os_window", "layout", "enabled_layouts", "set_layout_state", "focus", "focus_tab", "focus_os_window", "title", "cd",
         "resize_window", "os_window_size", "os_window_position", "os_window_class", "os_window_name", "os_window_title", "os_window_state"}
LOOK = re.compile(r"--(?:title|color|spacing)=.*|--type=overlay(?:-main)?|--var=(?!kittymux_)[^=]+=.*|--cwd=/.*", re.S)


def inert(text: str, agents: dict | None = None, records: dict | None = None) -> str:
    """The layout without anything that would run. Nobody asked for that: a build or a `git push` that was going on must not start once more
    because kitty did, nor `claude -p`. Each line is put together from the words that only say where a pane is and how it looks. Its
    program is a shell in the same folder, or the question whether to resume an agent that the journal knows; what still runs in Rex is
    shown whatever its line says."""
    out, folder = [], ""
    for line in text.splitlines():
        word, _, rest = line.partition(" ")
        if word in ("new_tab", "new_os_window"):
            folder = ""
        elif word == "cd":                           # of every pane after it in this tab that names none
            folder = rest.strip()
        if word == "launch":
            try:
                out.append(shlex.join(_launch(shlex.split(line), folder, agents or {}, records or {})))
            except Exception:                        # a damaged line costs its own pane only; `session` shows again what still runs there
                out.append("launch")
        elif word in PLACE or not line:
            out.append(line)
    return "\n".join(out) + "\n"


def _launch(words: list[str], folder: str, agents: dict, records: dict) -> list[str]:
    start = resume._command_start(words)
    ask = question(words[start:], next((w[6:] for w in words[1:start] if w.startswith("--cwd=")), folder), agents, records, resume._vars(words[1:start]))
    new = ["launch"]
    for word in words[1:start]:
        name, _, value = word.removeprefix("--env=").partition("=")
        if word.startswith(resume.UNSERIALIZE):                  # kitty's number of the pane, which the layout's state refers to
            note = json.loads(word.removeprefix(resume.UNSERIALIZE))
            number = note.get("id") if isinstance(note, dict) else None
            new += [resume.UNSERIALIZE + json.dumps({"id": number})] if type(number) is int else []
        elif word.startswith("--env="):
            new += [word] if name == K.WAS and K._WAS.fullmatch(value) else []
        elif LOOK.fullmatch(word) or ask and word.startswith(("--var=kittymux_agent=", "--var=kittymux_resume=", "--var=kittymux_sid=")):
            new.append(word)
    return new + ask


def question(command: list[str], cwd: str, agents: dict, records: dict, said: dict | None = None) -> list[str]:
    """`kirx resume-prompt` for a saved line that has it, or []. The file says which conversation (`said`: its pane's variables, when the line only
    says why it is not started); the commands come from our own journal, which keeps no secret: what had one is left out, and named there."""
    import kittymux_journal
    info = resume.parse_info(command[3]) if len(command) == 4 and command[1:3] == ["resume-prompt", "--info"] else None
    if info is None and len(command) == 4 and command[1:3] == ["resume-prompt", "--note"] and said and said.get("agent"):
        info = {"agent": said["agent"], "sid": said.get("sid", ""), "mode": "exact" if said.get("sid") else "latest"}
    if info is None:
        return []
    name, sid = info["agent"], info["sid"]
    if info["mode"] == "exact":
        known = records.get(f"{name}:{sid}") if sid else None
    else:
        here = [r for r in records.values() if r["agent"] == name and r.get("cwd") == cwd and not r.get("sid")]
        known = max(here, key=lambda r: r.get("last", 0), default=None)
    known = next(iter(kittymux_journal.recoverable([dict(known, running=False)])), None) if known else None
    hit = resume.agent_of(agents, known["argv"]) if known else None
    if hit is None or hit[0] != name:
        return []
    if known["blocked"]:
        return [K.CLI, "resume-prompt", "--note", kittymux_journal.start_note(known)]
    again = resume.resume_argv(agents[name], known["argv"], sid or None, info["mode"], hit[1])
    asked = again and resume.prompt_info(name, info["mode"], sid, known["argv"], again)
    return [K.CLI, "resume-prompt", "--info", asked] if asked and resume.parse_info(asked) else []


def claim(what: str, env=None) -> bool:
    """This kitty, and no other, opens what `what` left, for as long as it lives. An error when nobody can tell: then nothing is opened."""
    where = _claims(env)
    try:
        os.makedirs(where, mode=0o700, exist_ok=True)
        fd = os.open(os.path.join(where, what), os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600)
    except OSError as err:
        raise OSError(f"the last tabs are not opened, another kitty may be at it ({err}). What still runs is in Still running") from None
    try:
        fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
    except OSError:
        os.close(fd)
        return False
    _RT.claims.append(fd)
    return True


def _claims(env=None) -> str:
    return os.path.join((os.environ if env is None else env)["XDG_RUNTIME_DIR"], "kirx", "claims")


def _done(env=None) -> bool:
    """Was the last login's layout opened in this one? The kitty that does it writes that down once it has its windows (`opened`), so one
    that died before leaves it to the next."""
    try:
        with open(os.path.join(_claims(env), "start"), "rb") as f:
            return f.read(len(DONE)) == DONE
    except OSError:
        return False


def opened() -> None:
    """This kitty has its windows: what it was the first to open is there."""
    fd, _RT.first = getattr(_RT, "first", None), None
    if fd is not None:
        os.pwrite(fd, DONE, 0)


def _first(env=None) -> float:
    """When the first kitty since the computer or the login started did. That one, whatever it was started for, leaves an empty file; what was
    saved before it is the last login's."""
    path = os.path.join((os.environ if env is None else env)["XDG_RUNTIME_DIR"], "kirx", "since")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        os.close(os.open(path, os.O_RDWR | os.O_CREAT | os.O_NOFOLLOW, 0o600))
        return os.stat(path).st_mtime
    except OSError:
        return 0.0


def _saved(sdir: str, path: str) -> str | None:
    """This layout without what a person had closed in that kitty: a crash came before its time was up, so it runs on, and is in Still running.
    None: there is one, and it cannot be read."""
    import kittymux_undo
    shut, text = kittymux_undo.shut(sdir, path.rpartition("autosave-")[2].partition(".")[0]), kittymux_files.read_text(path, 8 << 20) if path else ""
    return None if text is None else without(text, lambda block, number: (block or number) in shut)


def _beside(text: str, more: str) -> str:
    """Both layouts: the second one's windows after the first one's, which keep the focus."""
    if "launch" not in more or "launch" not in text:
        return text if "launch" in text else more
    more = "\n".join(line for line in more.splitlines() if line != "focus_os_window")
    return text.rstrip("\n") + "\n\n" + ("" if more.lstrip().startswith("new_os_window") else "new_os_window\n") + more.lstrip("\n") + "\n"


def session(sdir: str, env=None) -> str:
    """The session to open now, or "": nothing was left, or another kitty opens it. The first plain kitty of a login also opens the layout of the
    last one. When several kitties are gone, each one's layout comes back, the newest first."""
    saved = lambda pid: os.path.join(sdir, "sessions", f"autosave-{pid}.kitty-session")
    newest = lambda paths: sorted((p for p in paths if os.path.exists(p)), key=os.path.getmtime, reverse=True)
    gone = lambda pid: not os.path.exists(f"/proc/{pid}")
    agents = resume.load_agents(os.path.join(K.ROOT, "assets", "resume-agents.json"),
                                os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "resume.json"))
    import kittymux_journal
    import kittymux_undo
    records = kittymux_journal.load(sdir)
    text, since, read, first = "", _first(env), "", None
    if not _done(env):
        if not claim("start", env):
            return ""
        if not _done(env):                                    # another one may have been done with it just before
            read = next(iter(newest([p for p in glob.glob(saved("*")) if os.path.exists(p) and os.path.getmtime(p) < since])), "")
            text, first = _saved(sdir, read), _RT.claims[-1]
            if text is None:                                  # a later kitty may read it
                os.close(_RT.claims.pop())
                first = None
            text = text if f"{K.WAS}=" in (text or "") else ""
            read = text and read
    left = lambda: [v for v in K.views(env) if not v["shown"] and v["server"] == K.server(env) and v["kitty"] and gone(v["kitty"])]
    ours = {pid for pid in {v["kitty"] for v in left()} if claim(str(pid), env)}
    here = {v["id"]: v for v in left() if v["kitty"] in ours and kittymux_undo.shut(sdir, v["kitty"]).isdisjoint((v["id"], v["env"].get("KITTY_WINDOW_ID")))}
    for path in newest({saved(v["kitty"]) for v in here.values()} - {read}):
        mine = {v["id"] for v in here.values() if saved(v["kitty"]) == path and f"{K.WAS}={v['id']}:" not in text}
        text = _beside(text, without(_saved(sdir, path) or "", lambda block, _number: block and block not in mine))
    for v in here.values():                                   # a line cut off in its number still says which one it is
        text = re.sub(rf"(?<={K.WAS}={v['id']}):[:0-9]*", K.was(v).removeprefix(v["id"]), text)
    text = inert(text, agents, records) if "launch" in text else ""
    for v in here.values():
        if f"{K.WAS}={K.was(v)}" not in text and v["alive"]:  # opened after the last save, or its line is damaged
            text += "new_tab\nlaunch " + shlex.join(["--cwd=" + K.cwd(v), f"--env={K.WAS}={K.was(v)}"]) + "\n"
    _RT.first = first
    return text


def conf(sdir: str, env=None) -> str:
    """The line for kitty's config while it starts, or ""."""
    env = os.environ if env is None else env
    import kittymux_switches
    if env.get("KITTYMUX_PANEL") == "1" or not K.LINUX or not env.get("XDG_RUNTIME_DIR") or not K.server(env):       # Rex itself may be gone
        return ""
    _first(env)
    if not kittymux_switches.enabled("rex-persist", sdir, env):
        return ""
    with open("/proc/self/cmdline", "rb") as f:
        argv = [a.decode("utf-8", "replace") for a in f.read().split(b"\0")[:-1]]
    if not plain_start(argv) or any(map(users_own, configs(argv, env))):
        return ""
    text = session(sdir, env)
    if not text:
        return ""
    for old in glob.glob(os.path.join(env["XDG_RUNTIME_DIR"], "kirx", "open-*")):
        if not os.path.exists("/proc/" + old.rsplit("-", 1)[1]):
            shutil.rmtree(old, ignore_errors=True)
    path = os.path.join(env["XDG_RUNTIME_DIR"], "kirx", f"open-{os.getpid()}", NAME)
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC | os.O_NOFOLLOW, 0o600), "w", encoding="utf-8") as f:
            f.write(text)
    except OSError:                                          # a full disk must not hide what still runs: memory then, for as long as kitty lives
        fd = os.memfd_create("kirx")
        os.write(fd, text.encode())
        path = f"/proc/self/fd/{fd}"
    # Until its own first save this is this kitty's layout too: closed in its first seconds, it must come back the same. What names no
    # terminal yet gets one as it opens, and its own view file says so.
    text = without(text, lambda block, _number: not block)
    import kittymux_sessionfile
    threading.Thread(target=kittymux_sessionfile.publish, args=(os.path.join(sdir, "sessions"), os.getpid(), time.time_ns(), text), daemon=True).start()
    return f"startup_session {path}\n"
