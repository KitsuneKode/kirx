import json
import os
import shutil
import stat
import sys
import tempfile
import time

import kittymux_cliargs

from . import HOME_DIR
from .common import BAD, OK


# PostToolUse → working: the agent itself says a tool call finished and it carries on (a permission you answered is
# no longer "waiting", and a quiet screen between tool calls is not "done"). SessionEnd → idle clears leftovers.
HOOK_EVENTS = {"UserPromptSubmit": "working", "PostToolUse": "working", "Notification": "waiting", "Stop": "done",
               "SessionEnd": "idle"}


def hook_command(state: str) -> str:
    return f"{os.path.join(HOME_DIR, 'bin', 'mux-status')} {state}"


# PermissionRequest → mux-ask: the agent's prompt can be answered from the desktop (a shell writes
# asks/<pane>.answer); bin/mux-ask documents when it stays out of the way. Its timeout must exceed
# mux-ask's own wait (45 s), or the agent kills the hook before the answer arrives.
ASK_TIMEOUT = 60


def ask_group(agent: str) -> dict:
    return {"hooks": [{"type": "command", "command": f"{os.path.join(HOME_DIR, 'bin', 'mux-ask')} {agent}",
                       "timeout": ASK_TIMEOUT}]}


def _ours(cmd: str, names=("mux-status", "mux-ask")) -> bool:
    """A hook command that runs one of our scripts (by the program's own name: `tmux-ask` is not ours)."""
    first = cmd.split()[0] if cmd.split() else ""
    return os.path.basename(first) in names


def merge_hooks(settings: dict, agent: str = "claude", status: bool = True, ask: bool = False) -> tuple[dict, list[str]]:
    """Add our hooks to a Claude Code (or, status=False, Codex or Devin) settings dict without
    disturbing anything else. Idempotent. Returns (new settings, events added).
    `ask` adds the PermissionRequest hook (bin/mux-ask): opt-in, because the agent waits for it
    (up to 45 s) before showing its own prompt, which only helps when a desktop shell answers."""
    settings = json.loads(json.dumps(settings))            # deep copy
    hooks = settings.setdefault("hooks", {})
    added = []
    if ask:
        groups = hooks.setdefault("PermissionRequest", [])
        if not any(_ours(h.get("command", ""), ("mux-ask",)) for g in groups for h in g.get("hooks", [])):
            groups.append(ask_group(agent))
            added.append("PermissionRequest")
        if not groups:
            hooks.pop("PermissionRequest")
    if not status:
        return settings, added
    for event, state in HOOK_EVENTS.items():
        groups = hooks.setdefault(event, [])
        already = any("mux-status" in h.get("command", "")
                      for g in groups for h in g.get("hooks", []))
        if not already:
            groups.append({"hooks": [{"type": "command", "command": hook_command(state)}]})
            added.append(event)
    return settings, added


def remove_hooks(settings: dict, names=("mux-status", "mux-ask")) -> tuple[dict, list[str]]:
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


def _write_settings(path: str, data: dict) -> None:
    """Backup, then atomic write that never widens the file's permissions."""
    mode = 0o600
    if os.path.exists(path):
        mode = stat.S_IMODE(os.stat(path).st_mode) & 0o600
        stem = f"{path}.bak-kittymux-{time.strftime('%Y%m%d-%H%M%S')}"
        backup, n = stem, 1
        while True:
            try:
                fd = os.open(backup, os.O_WRONLY | os.O_CREAT | os.O_EXCL, mode)
                break
            except FileExistsError:
                n += 1
                backup = f"{stem}-{n}"
        with os.fdopen(fd, "wb") as dest, open(path, "rb") as src:
            shutil.copyfileobj(src, dest)
        print(f"  backup: {backup}")
    parent = os.path.dirname(os.path.abspath(path))
    os.makedirs(parent, mode=0o700, exist_ok=True)
    fd, tmp = tempfile.mkstemp(dir=parent, prefix=".settings-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            os.fchmod(fd, mode)
            json.dump(data, f, indent=2)
            f.write("\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise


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
    agent = "codex" if "--codex" in argv else "devin" if "--devin" in argv else "claude"
    only_ask = agent != "claude"
    ask = only_ask or "--ask" in argv
    path = os.path.expanduser({"claude": "~/.claude/settings.json", "codex": "~/.codex/hooks.json",
                               "devin": "~/.config/devin/config.json"}[agent])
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
              f"(backs up first, touches only {'mux-ask' if only_ask else 'mux-status and mux-ask'} entries)")
        return 0
    try:
        if os.path.exists(path):
            with open(path, encoding="utf-8") as source:
                current = json.load(source)
        else:
            current = {}
    except ValueError:
        print(f"{BAD} {path} is not valid JSON — not touching it", file=sys.stderr)
        return 1
    if "--remove" in argv:
        pruned, gone = remove_hooks(current, ("mux-ask",) if only_ask else ("mux-status", "mux-ask"))
        if not gone:
            print(f"{OK} no kirx hooks in {path} — nothing to remove")
            return 0
        _write_settings(path, pruned)
        print(f"{OK} removed {', '.join(gone)} from {path} (other hooks untouched)")
        return 0
    merged, added = merge_hooks(current, agent, status=not only_ask, ask=ask)
    if not added:
        print(f"{OK} hooks already installed in {path}")
        return 0
    _write_settings(path, merged)
    print(f"{OK} added {', '.join(added)} → {path}")
    if only_ask:
        print(f"  New {agent.title()} sessions can receive permission decisions from a desktop shell.")
    else:
        print("  new Claude Code sessions pick this up; the tab dot flips working/waiting/done"
              + (", and a desktop shell can answer permission prompts." if ask else "."))
    return 0
