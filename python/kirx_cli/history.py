import os
import sys
import time

import kittymux_journal
import kittymux_launcher
import kittymux_layout
import kittymux_resume

from .agents import _resume_agents, prompt_wrapper
from .common import BAD, OK
from .sockets import _focused_socket, _launch_tab_before_scratch, _no_socket, _socket_pid, _target_socket


def _settle_after() -> float:
    """Days before an untouched closed conversation counts as settled: $KITTYMUX_SETTLE_DAYS (1–365), default 3."""
    try:
        days = float(os.environ.get("KITTYMUX_SETTLE_DAYS", ""))
        if 1 <= days <= 365:
            return days * 86400
    except ValueError:
        pass
    return kittymux_journal.SETTLE_AFTER_S


def _reopenable(now: float, since: float = kittymux_journal.MAX_AGE_S) -> list[dict]:
    """Journal entries that were agent sessions, are not running and can be restarted (a command and an existing directory), newest first — each with its `lifecycle`
    (pinned | recent | settled). A pinned one is never aged out, so `since` defaults to the journal's own limit."""
    after = _settle_after()
    out = []
    for e in kittymux_journal.recoverable(kittymux_journal.entries(kittymux_journal.load(kittymux_layout.state_dir()), now, since)):
        if os.path.isdir(e.get("cwd", "")):
            e["lifecycle"] = kittymux_journal.lifecycle(e, now, after)
            out.append(e)
    return out


def reopen_entry(e: dict, sock: str) -> bool:
    agents = _resume_agents()
    hit = kittymux_resume.agent_of(agents, e["argv"])
    mode = "exact" if e.get("sid") else "latest"
    new = hit and kittymux_resume.resume_argv(agents[hit[0]], e["argv"], e.get("sid") or None, mode, hit[1])
    if not new:
        print(f"{BAD} kirx reopen: no safe way to reopen {e.get('agent')} (see `kirx sessions check`)", file=sys.stderr)
        return False
    wrapper = prompt_wrapper() + ["--info", kittymux_resume.prompt_info(hit[0], mode, e.get("sid"), e["argv"], new)]
    title = kittymux_launcher.clean_text(e.get("tab") or e["agent"], 40) or e["agent"]
    def make(scratch):
        a = ["--type=tab"] + (["--match", "title:^!scratch and state:focused_os_window", "--location=before"] if scratch else [])
        return a + [f"--cwd={e['cwd']}", "--tab-title", title, "--title", e["agent"], f"--var=kittymux_agent={e['agent']}", "--", *wrapper]
    return _launch_tab_before_scratch(sock, make)


def reopen(argv: list[str]) -> int:
    """`kirx reopen [KEY]` — bring back the most recently closed agent conversation in a new tab (it asks before resuming, like any restore)."""
    now = time.time()
    keys = [a for a in argv if not a.startswith("-")]
    rows = _reopenable(now)
    target = next((e for e in rows if e["key"] == keys[0]), None) if keys else (rows[0] if rows else None)
    if target is None:
        print("kirx reopen: no closed agent session to bring back" + (f" matching {keys[0]}" if keys else ""), file=sys.stderr)
        return 1
    sock = _focused_socket()
    if not sock:
        return _no_socket("reopen")
    if not reopen_entry(target, sock):
        return 1
    print(f"{OK} reopened {target['agent']} in {target['cwd'].replace(os.path.expanduser('~'), '~')}")
    return 0


def _resolve_journal_key(args: list[str], verb: str) -> str | None:
    """The journal record a `pin`-style verb means: an explicit KEY, `--window ID`, or (inside a window) this window's agent session."""
    unknown = [a for a in args if a.startswith("-") and a != "--window"]
    if unknown:
        print(f"kirx {verb}: unknown option {unknown[0]}   usage: kirx {verb} [KEY | --window ID]", file=sys.stderr)
        return None
    keys = [a for i, a in enumerate(args) if not a.startswith("-") and not (i and args[i - 1] == "--window")]
    records = kittymux_journal.load(kittymux_layout.state_dir())
    if keys:
        match = [k for k in records if k == keys[0] or k.startswith(keys[0])]
        if len(match) == 1:
            return match[0]
        print(f"kirx {verb}: " + ("no conversation matches " if not match else "several conversations match ") + f"'{keys[0]}' (see `kirx sessions history`)", file=sys.stderr)
        return None
    wid = next((args[i + 1] for i, a in enumerate(args[:-1]) if a == "--window"), os.environ.get("KITTY_WINDOW_ID", ""))
    sock = _target_socket()
    pid = _socket_pid(sock) if sock else None
    key = kittymux_journal.key_for_window(records, pid, wid) if str(wid).isdigit() and pid else None
    if key is None:
        print(f"kirx {verb}: run it inside an agent window, or give --window ID or a conversation KEY (`kirx sessions history` lists them)", file=sys.stderr)
    return key


def lifecycle_verb(verb: str, args: list[str]) -> int:
    """`kirx pin|unpin|settle|unsettle [KEY | --window ID]` — keep a conversation at the top of `pick` and out of the age limits (pin), or fold it away / bring it back (settle)."""
    key = _resolve_journal_key(args, verb)
    if key is None:
        return 1
    field, value = {"pin": ("pinned", True), "unpin": ("pinned", False), "settle": ("settled", True), "unsettle": ("settled", False)}[verb]
    if not kittymux_journal.set_flag(kittymux_layout.state_dir(), key, field, value):
        print(f"kirx {verb}: could not update {key}", file=sys.stderr)
        return 1
    print(f"{OK} {verb}: {key}")
    return 0
