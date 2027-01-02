import json
import os
import re
import shlex
import sys
import tempfile

import kittymux_cliargs
import kittymux_layout

from . import HOME_DIR, agentfile
from .common import BAD, OK

# Persist a stable path even when the launcher resolved the version directory.
current = os.path.join(os.path.dirname(HOME_DIR), "current")
if os.path.isfile(os.path.join(HOME_DIR, "RELEASE")) and os.path.realpath(current) == HOME_DIR:
    HOME_DIR = current


# PostToolUse → working: the agent itself says a tool call finished and it carries on (a permission you answered is
# no longer "waiting", and a quiet screen between tool calls is not "done"). SessionEnd → idle clears leftovers.
HOOK_EVENTS = {"UserPromptSubmit": "working", "PostToolUse": "working", "Notification": "waiting", "Stop": "done",
               "SessionEnd": "idle"}


def hook_command(state: str) -> str:
    return f"{os.path.join(HOME_DIR, 'bin', 'mux-status')} {state}"


# PermissionRequest → mux-ask: a request can be answered from the card, `kirx answer`, MCP or a desktop shell while you are in another pane.
# The agent's limit for the hook must exceed our own wait, or it kills the hook before the answer arrives (600 s is the agents' own default).
ASK_WAIT = 570
ASK_TIMEOUT = 600
ASK_FILES = {"claude": ("CLAUDE_CONFIG_DIR", ".claude", "settings.json"), "codex": ("CODEX_HOME", ".codex", "hooks.json"),
             "devin": ("", ".config/devin", "config.json")}
# What each agent's own documentation says about a hook added while it runs (docs/users/notifications-and-inbox.mdx has the links).
ASK_STARTS = {"claude": "Claude uses it at once. No restart.",
              "codex": "Start a new Codex session, open /hooks in it and trust this hook.",
              "devin": "Restart Devin to use it."}


def ask_group(agent: str) -> dict:
    return {"hooks": [{"type": "command", "command": f"{os.path.join(HOME_DIR, 'bin', 'mux-ask')} {agent} {ASK_WAIT}",
                       "timeout": ASK_TIMEOUT}]}


def _ours(cmd: str, names=("mux-status", "mux-ask")) -> bool:
    """A hook command as we write it: our script in this kirX or in another copy of it, and one or two plain words. A program of yours that is also called mux-ask,
    or a command of yours around ours, is not ours to replace or to take out."""
    if "mux-context" in names and cmd.endswith(" || true"):
        try:
            path, = shlex.split(cmd[:-8])
        except ValueError:
            return False
        if shlex.quote(path) + " || true" != cmd:
            return False
        m = re.fullmatch(r"(/.+)/bin/(mux-context)", path)
    else:
        m = re.fullmatch(r"(/.+)/bin/(mux-status|mux-ask)((?: [a-z]+| \d+){1,2})", cmd)
    return bool(m) and m[2] in names and (os.path.realpath(m[1]) == os.path.realpath(HOME_DIR)
                                          or all(os.path.isfile(os.path.join(m[1], *p)) for p in (("bin", "kittymux"), ("python", "kittymux_state.py"))))


def _there(cmd: str, name: str) -> bool:
    """That event already runs our script, also inside a command of your own."""
    return _ours(cmd, (name,)) or os.path.join(HOME_DIR, "bin", name) + " " in cmd


def merge_hooks(settings: dict, agent: str = "claude", status: bool = True, ask: bool = False, *, context: bool = True) -> tuple[dict, list[str]]:
    """Add our hooks to a Claude Code (or, status=False, Codex or Devin) settings dict without
    disturbing anything else. Idempotent. Returns (new settings, events added).
    `ask` adds the PermissionRequest hook (bin/mux-ask), and brings an older one of ours up to date: opt-in, because the agent waits for it
    before showing its own prompt (only while you are in another pane)."""
    settings = json.loads(json.dumps(settings))            # deep copy
    hooks = settings["hooks"] = settings.get("hooks") or {}
    added = []
    if context and agent in ("claude", "codex"):
        groups = hooks["SessionStart"] = hooks.get("SessionStart") or []
        command = shlex.quote(os.path.join(HOME_DIR, "bin", "mux-context")) + " || true"
        if not any(_there(h.get("command", ""), "mux-context") or h.get("command") == command
                   for g in groups for h in g.get("hooks", [])):
            groups.append({"hooks": [{"type": "command", "command": command, "timeout": 2}]})
            added.append("SessionStart")
    if ask:
        groups = hooks["PermissionRequest"] = hooks.get("PermissionRequest") or []
        ours = [h for g in groups for h in g.get("hooks", []) if _ours(h.get("command", ""), ("mux-ask",))]
        want = ask_group(agent)
        if not any(_there(h.get("command", ""), "mux-ask") for g in groups for h in g.get("hooks", [])):
            groups.append(want)
            added.append("PermissionRequest")
        elif any({**h, **want["hooks"][0]} != h for h in ours):
            for h in ours:
                h.update(want["hooks"][0])
            added.append("PermissionRequest")
    if not status:
        return settings, added
    for event, state in HOOK_EVENTS.items():
        groups = hooks[event] = hooks.get(event) or []
        already = any(_there(h.get("command", ""), "mux-status")
                      for g in groups for h in g.get("hooks", []))
        if not already:
            groups.append({"hooks": [{"type": "command", "command": hook_command(state)}]})
            added.append(event)
    return settings, added


def remove_hooks(settings: dict, names=("mux-status", "mux-ask", "mux-context")) -> tuple[dict, list[str]]:
    """Take exactly our hooks (commands that call mux-status) back out of a Claude Code
    settings dict, leaving every other hook untouched and dropping only the containers we
    emptied. Returns (new settings, events removed)."""
    settings = json.loads(json.dumps(settings))            # deep copy
    hooks = settings.get("hooks")
    removed = []
    if not isinstance(hooks, dict):
        return settings, removed
    for event in list(hooks):
        groups = hooks[event]
        if not isinstance(groups, list):
            continue
        kept_groups = []
        for g in groups:
            inner = g.get("hooks", []) if isinstance(g, dict) else []
            keep = [h for h in inner if not _ours(str(h.get("command", "")), names)]
            if len(keep) != len(inner):
                if event not in removed:
                    removed.append(event)
                if not keep:
                    continue                              # a group that only held our hook
                g = dict(g, hooks=keep)
            kept_groups.append(g)
        if kept_groups:
            hooks[event] = kept_groups
        else:
            del hooks[event]
    if removed and not hooks:                                # only drop a container we emptied
        del settings["hooks"]
    return settings, removed


def ask_path(agent: str, env=None, home: str = "") -> str:
    """The file that agent reads its hooks from: in its own config folder, when its environment names another one."""
    var, folder, name = ASK_FILES[agent]
    return os.path.join((env or {}).get(var) or os.path.join(home or os.path.expanduser("~"), folder), name)


def _declined_path() -> str:
    return os.path.join(kittymux_layout.state_dir(), "answers-declined.json")


def declined() -> list:
    try:
        with open(_declined_path(), encoding="utf-8") as f:
            return [p for p in json.load(f) if isinstance(p, str)]
    except (OSError, ValueError, TypeError):
        return []


def decline(path: str, no: bool = True) -> None:
    """Remember a no for this settings file, so the card does not ask again. Turning answers on forgets it."""
    want = sorted({*declined(), path} if no else {p for p in declined() if p != path})
    if want != declined():
        fd, tmp = tempfile.mkstemp(dir=kittymux_layout.state_dir(), prefix=".declined-")
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(want, f)
        os.replace(tmp, _declined_path())


def _ask_entry(settings) -> dict | None:
    try:
        return next((h for g in settings["hooks"]["PermissionRequest"] for h in g["hooks"] if _there(str(h.get("command", "")), "mux-ask")), None)
    except (KeyError, TypeError, AttributeError):
        return None


def ask_plan(agent: str, path: str) -> dict:
    """What turning on answers from outside would do for one agent: nothing is changed. `state`: off, on, or blocked with `why`."""
    plan = {"agent": agent, "path": path, "file": os.path.realpath(path), "was": "", "exists": os.path.exists(path), "starts": ASK_STARTS[agent],
            "declined": path in declined(), "state": "off", "why": ""}
    try:
        raw = agentfile._read(plan["file"])
        plan["was"] = agentfile.was(raw)
        settings = agentfile.parse(raw)
        if settings.get("disableAllHooks") is True:
            plan.update(state="blocked", why="hooks are switched off in it (disableAllHooks)")
        elif _ask_entry(settings) is not None:
            plan["state"] = "on"
        elif agentfile.read_only(plan["file"]):
            plan.update(state="blocked", why="it is read-only")
    except OSError as e:
        plan.update(state="blocked", why=f"it cannot be read ({e.strerror})")
    except agentfile.Unchanged as e:
        plan.update(state="blocked", why=str(e))
    return plan


def _pane_plan(key: str) -> dict | None:
    """ask_plan for the agent in one pane, with the config folder that very process uses. None: no agent there that has such a hook, or its process cannot be read."""
    import kittymux_agents
    import kittymux_requests
    from .sockets import _inbox_socket, _ls
    if not re.fullmatch(kittymux_requests.PANE, key):
        return None
    agent = kittymux_requests.offer(kittymux_layout.state_dir(), key)["agent"]
    pid, wid = key[1:].split(".")
    sock = _inbox_socket(pid)
    if agent not in ASK_FILES or sock is None:
        return None
    window = next((w for o in _ls(sock) or [] for t in o["tabs"] for w in t["windows"] if str(w["id"]) == wid), {})
    try:                                                  # a shell around it may have another environment
        process = next(p for p in window.get("foreground_processes") or [] if kittymux_agents.agent_in(p.get("cmdline") or [], window.get("user_vars")) == agent)
        with open(f"/proc/{process['pid']}/environ", "rb") as f:
            env = dict(item.split("=", 1) for item in f.read().decode(errors="replace").split("\0") if "=" in item)
    except (OSError, KeyError, StopIteration):
        return None
    return ask_plan(agent, ask_path(agent, env, env.get("HOME", "")))


def _install_ask(agent: str, path: str, seen: tuple | None = None) -> tuple[str, list[str]]:
    """Add (or bring up to date) the permission hook in `path`: (backup path, events changed)."""
    backup, added = agentfile.edit(path, lambda settings: merge_hooks(settings, agent, status=False, ask=True, context=False), seen=seen)
    _ask_on(path)
    return backup, added


def _ask_on(path: str) -> None:
    os.makedirs(os.path.join(kittymux_layout.state_dir(), "asks"), mode=0o700, exist_ok=True)      # from now on the sidebar says which pane you are in
    decline(path, no=False)


def hooks_for(argv: list[str]) -> int:
    """`kirx hooks --for KEY [--install | --no] [--json]`: answers from outside for the agent in one pane. Without --install nothing is changed.
    `--seen WAS FILE`: only while that is still the file, with those bytes (the card's yes). Else 4, and the plan as it is now. 5: you have to add its `lines`."""
    as_json, key, seen = "--json" in argv, "", None
    it = iter(argv)
    for a in it:
        if a == "--for":
            key = kittymux_cliargs.take(it, a)
        elif a == "--seen":
            seen = (kittymux_cliargs.take(it, a), kittymux_cliargs.take(it, a))[::-1]
    plan = _pane_plan(key)
    if plan is None:
        print("kirx hooks: no agent in that pane with a permission hook kirX knows (Claude Code, Codex, Devin)", file=sys.stderr)
        return 1
    if "--no" in argv:
        decline(plan["path"])
        plan["declined"] = True
    elif "--install" in argv:
        if plan["state"] == "blocked":
            print(f"kirx hooks: {plan['path']} was not changed: {plan['why']}", file=sys.stderr)
            return 1
        if seen is not None and seen != (plan["file"], plan["was"]):
            print(json.dumps(plan))
            return 4
        try:
            plan["backup"], added = _install_ask(plan["agent"], plan["path"], seen)
        except agentfile.ByHand as e:
            _ask_on(plan["path"])                             # you said yes, and the lines work from the moment you add them
            plan.update(state="blocked", why=str(e), lines=json.dumps(merge_hooks({}, plan["agent"], status=False, ask=True, context=False)[0], indent=2))
            print(json.dumps(plan) if as_json else f"{plan['file']} was not changed: {e}. Add these lines to it yourself:\n{plan['lines']}")
            return 5
        except (OSError, ValueError) as e:
            print(f"kirx hooks: {plan['path']} was not changed: {e}", file=sys.stderr)
            return 1
        plan.update(state="on", changed=bool(added), declined=False)
    if as_json:
        print(json.dumps(plan))
    elif "--install" in argv:
        print(f"{OK} {'added the permission hook to' if plan['changed'] else 'the permission hook was already in'} {plan['path']}\n  {plan['starts']}")
    elif "--no" in argv:
        print("The card will not offer this again. Turn it on any time: kirx hooks --for KEY --install")
    elif plan["state"] == "on":
        print(f"{OK} the permission hook is in {plan['path']}")
    else:
        print(f"{plan['path']}: " + (plan["why"] if plan["why"] else f"kirX would add its permission hook there, after a backup. {plan['starts']}\n  kirx hooks --for {key} --install"))
    return 0


OPENCODE_PLUGIN = "kittymux-agent-state.js"
_OPENCODE_MARK = "GENERATED from kittymux's integrations/opencode/kittymux-agent-state.js"


def opencode_plugin_path() -> str:
    base = os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config")
    return os.path.join(base, "opencode", "plugins", OPENCODE_PLUGIN)


def opencode_hooks(argv: list[str]) -> int:
    """`kirx hooks --opencode --install|--remove`: OpenCode reports its own state (a plugin beside your others in
    ~/.config/opencode/plugins). Only kittymux's own file is written or removed."""
    path = opencode_plugin_path()
    ours = False
    try:
        with open(path, encoding="utf-8") as f:
            ours = _OPENCODE_MARK in f.read(4096)
    except OSError:
        pass
    if "--remove" in argv:
        if not os.path.exists(path):
            print(f"{OK} no kirX OpenCode plugin at {path} — nothing to remove")
            return 0
        if not ours:
            print(f"{BAD} {path} is not kirX's — not touching it", file=sys.stderr)
            return 1
        os.remove(path)
        print(f"{OK} removed {path}")
        return 0
    if "--install" not in argv:
        print(f"kirx hooks --opencode --install   writes {path}: OpenCode reports working / waiting (with its question) / done")
        return 0
    if os.path.exists(path) and not ours:
        print(f"{BAD} {path} exists and is not kirX's — not overwriting it", file=sys.stderr)
        return 1
    with open(os.path.join(HOME_DIR, "integrations", "opencode", OPENCODE_PLUGIN), encoding="utf-8") as f:
        text = f.read().replace("@KITTYMUX_HOME@", HOME_DIR)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        f.write(text)
    os.replace(tmp, path)
    print(f"{OK} installed {path}")
    print("  new OpenCode sessions report their state themselves; the tab follows working / waiting / done.")
    return 0


def hooks(argv: list[str]) -> int:
    if "--opencode" in argv:
        return opencode_hooks([a for a in argv if a != "--opencode"])
    if "--for" in argv:
        return hooks_for(argv)
    agent = "codex" if "--codex" in argv else "devin" if "--devin" in argv else "claude"
    only_ask = agent != "claude"
    ask = only_ask or "--ask" in argv
    scripts = {"claude": ("mux-status", "mux-ask", "mux-context"), "codex": ("mux-ask", "mux-context"), "devin": ("mux-ask",)}[agent]
    path = ask_path(agent, os.environ)
    if "--settings" in argv:
        it = iter(argv[argv.index("--settings"):])
        next(it)
        path = kittymux_cliargs.take(it, "--settings")
    if "--install" not in argv and "--remove" not in argv:
        snippet, _ = merge_hooks({}, agent, status=not only_ask, ask=ask)
        flags = f" --{agent}" if only_ask else " --ask" if ask else ""
        print(f"Add to {path} (or run: kirx hooks{flags} --install):\n")
        print(json.dumps(snippet, indent=2))
        print(f"\nRemove again any time with: kirx hooks{flags if only_ask else ''} --remove "
              f"(backs up first, touches only {', '.join(scripts)} entries)")
        return 0
    remove = "--remove" in argv
    try:
        backup, changed = agentfile.edit(path, lambda now: remove_hooks(now, scripts) if remove
                                         else merge_hooks(now, agent, status=not only_ask, ask=ask), undo=remove)
    except (OSError, ValueError) as e:
        print(f"{BAD} {path} was not changed: {e}", file=sys.stderr)
        if isinstance(e, agentfile.ByHand):
            if ask and not remove:
                _ask_on(path)
            print(f"Take out the entries that run {', '.join(scripts)} yourself." if remove
                  else "Add these lines to it yourself:\n" + json.dumps(merge_hooks({}, agent, status=not only_ask, ask=ask)[0], indent=2))
        return 1
    if backup:
        print(f"  backup: {backup}")
    if remove:
        print(f"{OK} removed {', '.join(changed)} from {path} (other hooks untouched)" if changed else f"{OK} no kirx hooks in {path} — nothing to remove")
        return 0
    if ask:
        _ask_on(path)
    if not changed:
        print(f"{OK} hooks already installed in {path}")
        return 0
    print(f"{OK} added {', '.join(changed)} → {path}")
    if not only_ask:
        print("  Claude reports working, waiting and done itself; the tab follows.")
    if ask:
        print(f"  You can allow and deny its requests from the card. {ASK_STARTS[agent]}")
    return 0
