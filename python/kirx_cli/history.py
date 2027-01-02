import os
import sys
import time

import kittymux_journal
import kittymux_launcher
import kittymux_layout
import kittymux_pick
import kittymux_resume

from .agents import _resume_agents, prompt_wrapper
from .common import BAD, OK
from .sockets import _focused_socket, _launch_tab_before_scratch, _no_socket, _socket_pid, _target_socket


def _reopenable(now: float, since: float = kittymux_journal.MAX_AGE_S) -> list[dict]:
    return kittymux_pick.reopenable(kittymux_journal.load(kittymux_layout.state_dir()), now, since)


def start_again(e: dict) -> list | None:
    """What a tab runs to bring a recorded conversation back: the resume prompt. A command that may have lost a limit with a hidden secret is not run: its tab says so
    and opens a shell. None when this agent has no safe way to resume."""
    if e.get("blocked"):
        return prompt_wrapper() + ["--note", kittymux_journal.start_note(e)]
    agents = _resume_agents()
    hit = kittymux_resume.agent_of(agents, e["argv"])
    mode = "exact" if e.get("sid") else "latest"
    new = hit and kittymux_resume.resume_argv(agents[hit[0]], e["argv"], e.get("sid") or None, mode, hit[1])
    return prompt_wrapper() + ["--info", kittymux_resume.prompt_info(hit[0], mode, e.get("sid"), e["argv"], new)] if new else None


def reopen_entry(e: dict, sock: str) -> bool:
    wrapper = start_again(e)
    if not wrapper:
        print(f"{BAD} kirx reopen: no safe way to reopen {e.get('agent')} (see `kirx sessions check`)", file=sys.stderr)
        return False
    if e.get("blocked"):
        print(f"kirx reopen: {kittymux_journal.start_note(e)}", file=sys.stderr)
    title = kittymux_launcher.clean_text(e.get("tab") or e["agent"], 40) or e["agent"]
    def make(scratch):
        a = ["--type=tab"] + (["--match", "title:^!scratch and state:focused_os_window", "--location=before"] if scratch else [])
        return a + [f"--cwd={e['cwd']}", "--tab-title", title, "--title", e["agent"], f"--var=kittymux_agent={e['agent']}", "--", *wrapper]
    return _launch_tab_before_scratch(sock, make)


def reopen(argv: list[str]) -> int:
    """`kirx reopen [KEY]` — bring back the most recently closed agent conversation: the very one while it still runs out of sight, else in a new tab
    (it asks before resuming, like any restore)."""
    now = time.time()
    keys = [a for a in argv if not a.startswith("-")]
    from .undo import bring_back, kept
    own = _focused_socket()
    closed = next((r for r in kept(own) if r["agent"]), None) if own and not keys else None
    rows = sorted(_reopenable(now), key=lambda e: e.get("closed") or e["last"], reverse=True)
    if closed is not None and not (rows and (rows[0].get("closed") or 0) > closed["closed"]):       # it still runs: that very one, not a second of it
        if bring_back(own, closed["id"]):
            print(f"{OK} {closed['name']} is back")
            return 0
        print("kirx reopen: that pane is no longer available to undo", file=sys.stderr)
        return 1
    target = next((e for e in rows if e["key"] == keys[0]), None) if keys else (rows[0] if rows else None)
    if target is None:
        print("kirx reopen: no closed agent session to bring back" + (f" matching {keys[0]}" if keys else ""), file=sys.stderr)
        return 1
    sock = _focused_socket()
    if not sock:
        return _no_socket("reopen")
    if not reopen_entry(target, sock):
        return 1
    print(f"{OK} " + (f"opened a shell for {target['agent']}" if target.get("blocked") else f"reopened {target['agent']}") + f" in {target['cwd'].replace(os.path.expanduser('~'), '~')}")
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
