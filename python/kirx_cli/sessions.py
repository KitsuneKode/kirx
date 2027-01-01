from pathlib import Path
import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import tempfile
import time

import kittymux_cliargs
import kittymux_journal
import kittymux_layout
import kittymux_resume

from . import HOME_DIR
from .agents import _resume_agents, probe_agent, prompt_wrapper
from .common import BAD, OK, WARN, c
from .sockets import _focused_socket, _no_socket, _run, _socket_pid, _target_socket


TEMPLATE_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,59}$")
CHECK_TTL_S = 12 * 3600


def _sessions_dir() -> str:
    return os.path.join(kittymux_layout.state_dir(), "sessions")


def agent_enabled(name: str, agents: dict, cache_path: str | None = None, now: float | None = None, probe=probe_agent) -> bool:
    """Probe result for an agent, cached for 12 h per executable (path + mtime): the probe runs the CLI, so not on every call."""
    cache_path = cache_path or os.path.join(kittymux_layout.state_dir(), "resume-check.json")
    now = time.time() if now is None else now
    try:
        with open(cache_path, encoding="utf-8") as f:
            cache = json.load(f)
    except (OSError, ValueError):
        cache = {}
    d = agents.get(name)
    if d is None:
        return False
    exe = shutil.which(name) or next((shutil.which(a) for a in d.get("names", []) if shutil.which(a)), None)
    try:
        stamp = [exe, os.stat(exe).st_mtime] if exe else [None, 0]
    except OSError:
        stamp = [exe, 0]
    hit = cache.get(name)
    if hit and hit.get("stamp") == stamp and now - hit.get("at", 0) < CHECK_TTL_S:
        return bool(hit.get("ok"))
    ok, detail, _ = probe(name, d)
    cache[name] = {"ok": ok, "detail": detail, "stamp": stamp, "at": now}
    try:
        os.makedirs(os.path.dirname(cache_path), mode=0o700, exist_ok=True)
        tmp = cache_path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(cache, f)
        os.replace(tmp, cache_path)
    except OSError:
        pass
    return ok


def _live_windows(sock: str) -> list[dict]:
    rc, out = _run(["kitty", "@", "--to", sock, "ls"], 6)
    if rc != 0:
        return []
    try:
        data = json.loads(out)
    except ValueError:
        return []
    wins = []
    for osw in data:
        for tab in osw.get("tabs", []):
            for w in tab.get("windows", []):
                wins.append({"id": w["id"], "cwd": w.get("cwd", ""), "tab": tab.get("title", ""), "user_vars": w.get("user_vars") or {},
                             "fg": [{"pid": p.get("pid"), "cmdline": p.get("cmdline") or []} for p in w.get("foreground_processes", [])]})
    return wins


def _run_in(argv: list[str], cwd: str, seconds: float = 8.0) -> str | None:
    """stdout of a read-only agent CLI query run in `cwd` (opencode's session list), or None. Only ever called with argv built by kittymux_resume."""
    try:
        r = subprocess.run(argv, cwd=cwd, capture_output=True, text=True, timeout=seconds, stdin=subprocess.DEVNULL)
        return r.stdout if r.returncode == 0 else None
    except (OSError, subprocess.SubprocessError):
        return None


def _session_plan(sock: str) -> list[dict]:
    agents = _resume_agents()
    claude_home = os.environ.get("KITTYMUX_CLAUDE_HOME") or os.path.expanduser("~/.claude")
    return kittymux_resume.build_plan(_live_windows(sock), agents, claude_home, enabled=lambda n: agent_enabled(n, agents), home=os.path.expanduser("~"), run=_run_in)


def sessions_prepare(sock: str, windows=None, plan=None) -> list[dict]:
    """Mark every agent window with what its restore needs, as kitty user variables — kitty's own save serialises them as `--var=` lines, which makes
    the saved file self-describing. Windows that carried a mark but no longer run an agent are cleared."""
    windows = windows if windows is not None else _live_windows(sock)
    plan = plan if plan is not None else _session_plan(sock)
    marked = set()
    for e in plan:
        marked.add(e["id"])
        sid = e["session_id"] if e["mode"] == "exact" else ""
        _run(["kitty", "@", "--to", sock, "set-user-vars", "--match", f"id:{e['id']}", f"kittymux_agent={e['agent']}", f"kittymux_resume={e['mode']}",
              f"kittymux_sid={sid}"], 4)
    for w in windows:
        if w["id"] not in marked and any(k in w["user_vars"] for k in ("kittymux_sid", "kittymux_resume")):
            _run(["kitty", "@", "--to", sock, "set-user-vars", "--match", f"id:{w['id']}", "kittymux_agent=", "kittymux_resume=", "kittymux_sid="], 4)
    return plan


def rewrite_file(path: str, direct: bool = False) -> list[str]:
    """Rewrite one saved session file in place (0600, atomic). Returns what changed. By default each agent window comes back ASKING (`kirx resume-prompt`)
    whether to resume its conversation; `direct` writes the resume command itself (it resumes without asking)."""
    agents = _resume_agents()
    with open(path, encoding="utf-8") as f:
        text = f.read()
    new, report = kittymux_resume.rewrite_session(text, agents, enabled=lambda n: agent_enabled(n, agents), wrapper=None if direct else prompt_wrapper())
    if new != text:
        tmp = path + ".tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(new)
        os.replace(tmp, path)
    else:
        os.chmod(path, 0o600)
    return report


def _wait_for_write(paths_before: dict, directory: str, seconds: float = 6.0) -> list[str]:
    """kitty's save action is asynchronous: wait for session files in `directory` to appear or change."""
    import glob
    deadline = time.time() + seconds
    while time.time() < deadline:
        changed = [p for p in glob.glob(os.path.join(directory, "*.kitty-session")) if os.stat(p).st_mtime != paths_before.get(p)]
        if changed:
            time.sleep(0.4)                                   # let kitty finish writing
            return changed
        time.sleep(0.2)
    return []


def sessions_save(argv: list[str], directory: str | None = None) -> int:
    name = next((a for a in argv if not a.startswith("-")), "")
    if name and not TEMPLATE_NAME.match(name):
        print("kirx sessions: a session name is letters, digits, . _ - (up to 60)", file=sys.stderr)
        return 2
    sock = _focused_socket()
    if not sock:
        return _no_socket("sessions")
    sdir = directory or _sessions_dir()
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    plan = sessions_prepare(sock)
    name = name or time.strftime("saved-%Y%m%d-%H%M%S")
    import glob
    before = {p: os.stat(p).st_mtime for p in glob.glob(os.path.join(sdir, "*.kitty-session"))}
    match = "all" if "--all" in argv else "state:focused_os_window"
    args = " ".join(shlex.quote(a) for a in ("--save-only", "--use-foreground-process", "--base-dir", sdir, f"--match={match}", f"{name}.kitty-session"))
    rc, _ = _run(["kitty", "@", "--to", sock, "action", "save_as_session", args], 8)
    changed = _wait_for_write(before, sdir) if rc == 0 else []
    if not changed:
        print("kirx sessions: kitty did not write the session file", file=sys.stderr)
        return 1
    report = []
    for p in changed:
        report += rewrite_file(p, direct="--direct" in argv)
    path = os.path.join(sdir, f"{name}.kitty-session")
    print(f"{OK} saved {path}")
    for line in report:
        print(f"    {line}")
    skipped = [e for e in plan if not e["resume"]]
    for e in skipped:
        print(f"  {WARN} window {e['id']} ({e['agent']}): restored as a new conversation — {e['why']}")
    return 0


def sessions_autosave(keep: int = 5) -> int:
    """`autosave-<kitty pid>.kitty-session`, silently; older autosaves are pruned to the newest `keep`. Run by the scanner (kittymux_scan._maybe_autosave)."""
    import glob
    sock = _target_socket()
    pid = _socket_pid(sock) if sock else None
    if pid is None:
        return 1
    import io
    import tempfile
    import kittymux_sessionfile
    from contextlib import redirect_stderr, redirect_stdout
    captured_ns = time.time_ns()
    sdir = _sessions_dir()
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix=".pending-", dir=sdir) as pending:
        with redirect_stdout(io.StringIO()), redirect_stderr(io.StringIO()):
            rc = sessions_save([f"autosave-{pid}", "--all"], directory=pending)
        if rc == 0:
            text = Path(pending, f"autosave-{pid}.kitty-session").read_text(encoding="utf-8")
            kittymux_sessionfile.publish(sdir, pid, captured_ns, text)
    old = sorted(glob.glob(os.path.join(_sessions_dir(), "autosave-*.kitty-session")), key=os.path.getmtime, reverse=True)[keep:]
    for p in old:
        try:
            os.unlink(p)
        except OSError:
            pass
    return rc


def sessions_finalize(argv: list[str]) -> int:
    """Internal offline writer: an inherited anonymous capture, no kitty RPC."""
    import kittymux_sessionfile
    if len(argv) != 3 or not all(a.isdecimal() for a in argv):
        return 2
    fd, pid, captured_ns = map(int, argv)
    if fd < 3 or pid <= 0 or captured_ns <= 0:
        return 2
    try:
        with os.fdopen(fd, "rb") as f:
            raw = f.read(kittymux_sessionfile.MAX_BYTES + 1)
        if len(raw) > kittymux_sessionfile.MAX_BYTES:
            return 1
        agents = _resume_agents()
        text, _ = kittymux_resume.rewrite_session(raw.decode("utf-8"), agents,
                    enabled=lambda n: agent_enabled(n, agents), wrapper=prompt_wrapper())
        kittymux_sessionfile.publish(_sessions_dir(), pid, captured_ns, text)
        return 0
    except (OSError, ValueError):
        return 1


def sessions_list(argv: list[str]) -> int:
    sock = _focused_socket()
    if not sock:
        return _no_socket("sessions")
    plan = _session_plan(sock)
    shown = [dict(e, argv=kittymux_journal.redact_argv(e["argv"]), resume=kittymux_journal.redact_argv(e["resume"]) if e["resume"] else e["resume"]) for e in plan]
    if "--json" in argv:
        print(json.dumps(shown, indent=1, sort_keys=True))                    # output that may be pasted: secret-looking values hidden
        return 0
    if not plan:
        print("no agent windows in this kitty")
        return 0
    plan = shown
    for e in plan:
        how = {"exact": "exact session", "latest": "latest in dir", "none": "new session"}[e["mode"]]
        cmd = shlex.join(e["resume"]) if e["resume"] else "(restored as saved)"
        print("  win %-5s %-13s %-14s %-24s %s" % (e["id"], e["agent"], how, e["cwd"].replace(os.path.expanduser("~"), "~")[-24:], cmd))
        if e["mode"] == "none":
            print(c("2", "      " + e["why"]))
    return 0


def sessions_check(argv: list[str]) -> int:
    agents = _resume_agents()
    bad = 0
    print(c("1", "resume support, probed against each installed CLI's own --help"))
    for name, d in sorted(agents.items()):
        ok, detail, exe = probe_agent(name, d)
        shown = OK if ok else (WARN if detail == "not installed" else BAD)
        tag = "verified by the author" if d.get("verified") else "from public docs (enabled only because this probe passes)"
        print(f"  {shown} {name:<13} {detail}" + (c("2", f"  [{tag}]") if ok else ""))
        if not ok and detail != "not installed":
            bad += 1
    print(c("2", "\n  An agent not listed here (gemini, goose, qwen, kimi, …) has no verified resume definition: add one to ~/.config/kittymux/resume.json (see docs/sessions.md)."))
    return 1 if bad else 0


def sessions_rewrite(argv: list[str]) -> int:
    sdir = _sessions_dir()
    if "--recent" in argv:
        import glob
        seconds = 20.0
        paths = [p for p in glob.glob(os.path.join(sdir, "*.kitty-session"))]
        before = {p: 0.0 for p in paths}
        deadline = time.time() + 6.0
        recent = []
        while time.time() < deadline:
            recent = [p for p in glob.glob(os.path.join(sdir, "*.kitty-session")) if time.time() - os.stat(p).st_mtime < seconds]
            if recent:
                time.sleep(0.4)
                break
            time.sleep(0.2)
        files = recent
    else:
        files = [a for a in argv if not a.startswith("-")]
    if not files:
        print("kirx sessions: no session file to rewrite", file=sys.stderr)
        return 1
    for p in files:
        try:
            for line in rewrite_file(p, direct="--direct" in argv):
                print(f"  {line}")
        except OSError as e:
            print(f"kirx sessions: {p}: {e}", file=sys.stderr)
            return 1
    return 0


def _find_session(arg: str) -> str | None:
    import glob
    sdir = _sessions_dir()
    if arg in ("", "last"):
        files = sorted(glob.glob(os.path.join(sdir, "*.kitty-session")), key=os.path.getmtime, reverse=True)
        return files[0] if files else None
    path = arg if os.path.sep in arg else os.path.join(sdir, arg if arg.endswith(".kitty-session") else arg + ".kitty-session")
    return path if os.path.isfile(path) else None


def sessions_restore(argv: list[str]) -> int:
    path = _find_session(next((a for a in argv if not a.startswith("-")), "last"))
    if not path:
        print("kirx sessions: no such saved session (kirx sessions save NAME first)", file=sys.stderr)
        return 1
    sock = _focused_socket()
    if sock and "--new-window" not in argv:
        rc, _ = _run(["kitty", "@", "--to", sock, "action", "goto_session", path], 8)          # kitty's own session switch
        if rc == 0:
            print(f"{OK} restored {path} (goto_session)")
            return 0
    try:
        subprocess.Popen(["kitty", "--session", path], stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    except OSError as e:
        print(f"{BAD} could not start kitty: {e.strerror or e}", file=sys.stderr)
        return 1
    print(f"{OK} opening {path} in a new kitty")
    return 0


def _template_dirs() -> list[str]:
    user = os.path.join(os.environ.get("XDG_CONFIG_HOME") or os.path.expanduser("~/.config"), "kittymux", "templates")
    return [user, os.path.join(HOME_DIR, "assets", "templates")]


def list_templates() -> dict:
    out = {}
    for d in reversed(_template_dirs()):                       # the user's directory wins
        try:
            for f in sorted(os.listdir(d)):
                if f.endswith(".kitty-session"):
                    out[f[:-len(".kitty-session")]] = os.path.join(d, f)
        except OSError:
            pass
    return out


def sessions_start(argv: list[str]) -> int:
    """`sessions start [NAME]`: a new plain session (a shell in this pane's folder) with a fresh name, opened in this kitty: Rex's
    "New Session". The palette's New session row runs it."""
    import kittymux_names
    sdir = _sessions_dir()
    taken = {f[:-len(".kitty-session")] for f in (os.listdir(sdir) if os.path.isdir(sdir) else [])}
    name = argv[0] if argv else kittymux_names.session_name(taken)
    if not TEMPLATE_NAME.match(name):
        print("usage: kirx sessions start [NAME]   (NAME: letters, digits, . _ -)", file=sys.stderr)
        return 2
    path = os.path.join(sdir, name + ".kitty-session")
    if os.path.exists(path):
        print(f"kirx sessions: {path} exists", file=sys.stderr)
        return 1
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    shell = os.environ.get("SHELL") or "/bin/sh"
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:            # the first tab carries the session's name: you see `calm-canyon`
        f.write(f"# kittymux session {name} (kirx sessions start)\nnew_tab {name}\ncd {os.getcwd()}\nlaunch {shell}\n")
    return sessions_restore([name])


def sessions_new(argv: list[str]) -> int:
    opts, pos, it = {"template": "agent", "agent": "claude", "cwd": os.getcwd(), "agent2": "codex"}, [], iter(argv)
    for a in it:
        if a in ("--template", "--agent", "--cwd", "--agent2"):
            opts[a[2:]] = kittymux_cliargs.take(it, a)
        elif a == "--force":
            continue
        elif a.startswith("-"):
            print("usage: kirx sessions new NAME [--template T] [--agent A] [--cwd DIR]", file=sys.stderr)
            return 2
        else:
            pos.append(a)
    if not pos:                                         # no name: generate one, e.g. `quiet-harbor` (kittymux_names)
        import kittymux_names
        taken = {f[:-len(".kitty-session")] for f in (os.listdir(_sessions_dir()) if os.path.isdir(_sessions_dir()) else [])}
        pos = [kittymux_names.session_name(taken)]
    if len(pos) != 1 or not TEMPLATE_NAME.match(pos[0]):
        print("usage: kirx sessions new [NAME] [--template T] [--agent A] [--cwd DIR]   (NAME: letters, digits, . _ -)", file=sys.stderr)
        return 2
    templates = list_templates()
    if opts["template"] not in templates:
        print(f"kirx sessions: no template '{opts['template']}' (have: {', '.join(sorted(templates))})", file=sys.stderr)
        return 2
    for key in ("agent", "agent2"):
        if not TEMPLATE_NAME.match(opts[key] or ""):
            print(f"kirx sessions: --{key} must be a command name", file=sys.stderr)
            return 2
    cwd = os.path.abspath(os.path.expanduser(opts["cwd"]))
    if not os.path.isdir(cwd):
        print(f"kirx sessions: {cwd} is not a directory", file=sys.stderr)
        return 2
    with open(templates[opts["template"]], encoding="utf-8") as f:
        text = f.read()
    shell = os.environ.get("SHELL") or "/bin/sh"
    body = kittymux_resume.render_template(text, {"NAME": pos[0], "CWD": cwd, "AGENT": opts["agent"], "AGENT2": opts["agent2"], "SHELL": shell})
    if "@" in re.sub(r"#.*", "", body) and re.search(r"@[A-Z_0-9]+@|@Q:[A-Z_0-9]+@", re.sub(r"#.*", "", body)):
        print("kirx sessions: the template has a placeholder this command does not know", file=sys.stderr)
        return 2
    sdir = _sessions_dir()
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    path = os.path.join(sdir, pos[0] + ".kitty-session")
    if os.path.exists(path) and "--force" not in argv:
        print(f"kirx sessions: {path} exists (--force to replace it)", file=sys.stderr)
        return 1
    fd = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(body)
    print(f"{OK} {path}\n    open it with: kirx sessions restore {pos[0]}")
    return 0


# ── journal: history and recovery ────────────────────────────────────────────
def sessions_history(argv: list[str]) -> int:
    span = kittymux_journal.parse_span(next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--since"), "7d"), 7 * 86400)
    now = time.time()
    recs = kittymux_journal.entries(kittymux_journal.load(kittymux_layout.state_dir()), now, span)
    ins = kittymux_journal.insights(recs)
    if "--json" in argv:
        safe = [dict(e, argv=kittymux_journal.redact_argv(e["argv"])) if isinstance(e.get("argv"), list) else e for e in recs]     # output that may be pasted: no secrets
        print(json.dumps({"insights": ins, "sessions": safe}, indent=1, sort_keys=True))
        return 0
    if not recs:
        print("no agent sessions recorded in that time (the scanner records them while a kitty runs)")
        return 0
    print(c("1", f"{ins['sessions']} agent sessions · {ins['running']} running now · {ins['turns']} runs finished · "
                 f"{kittymux_journal.human_span(ins['work_s'])} of agent work"))
    print(c("2", "  " + "   ".join(f"{a} {v['sessions']}×/{kittymux_journal.human_span(v['work_s'])}" for a, v in sorted(ins["by_agent"].items()))))
    for e in recs:
        sid = (e.get("sid") or "")[:8] or "—"
        print("  %-13s %-9s %-26s %6s ago  %3s runs %7s  %s" % (
            e["agent"], sid, (e.get("cwd") or "").replace(os.path.expanduser("~"), "~")[-26:], kittymux_journal.human_span(now - e.get("last", now)),
            e.get("turns", 0), kittymux_journal.human_span(e.get("work_s", 0)), c("32", "running") if e["running"] else c("2", "closed")))
    return 0


def sessions_recover(argv: list[str]) -> int:
    """A session file with one tab per agent conversation that was active recently and is not running now (a crash, a closed kitty). Each comes back
    through the resume prompt. `kirx sessions restore recovered` opens it."""
    span = kittymux_journal.parse_span(next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--since"), "6h"), 6 * 3600)
    name = next((a for a in argv if not a.startswith("-") and not re.fullmatch(r"\d+[smhd]", a)), "recovered")
    if not TEMPLATE_NAME.match(name):
        print("kirx sessions: a session name is letters, digits, . _ - (up to 60)", file=sys.stderr)
        return 2
    agents = _resume_agents()
    now = time.time()
    todo = kittymux_journal.recoverable(kittymux_journal.entries(kittymux_journal.load(kittymux_layout.state_dir()), now, span))
    lines, shown = [f"# kittymux: recovered agent sessions, {time.strftime('%Y-%m-%d %H:%M')}", ""], []
    for e in todo:
        if not os.path.isdir(e.get("cwd", "")) or not isinstance(e.get("argv"), list):
            continue
        hit = kittymux_resume.agent_of(agents, e["argv"])
        mode = "exact" if e.get("sid") else "latest"
        new = hit and kittymux_resume.resume_argv(agents[hit[0]], e["argv"], e.get("sid") or None, mode, hit[1])
        if not new:
            continue
        launch = prompt_wrapper() + ["--info", kittymux_resume.prompt_info(hit[0], mode, e.get("sid"), e["argv"], new)]
        title = re.sub(r"[\r\n]+", " ", e.get("tab") or e["agent"])[:40]
        lines += [f"new_tab {title}", f"cd {shlex.quote(e['cwd'])}", "launch --title " + shlex.quote(e["agent"]) + " " + shlex.join(launch), ""]
        shown.append(e)
    if not shown:
        print("nothing to recover: no agent session that was active recently and is not running now")
        return 0
    sdir = _sessions_dir()
    os.makedirs(sdir, mode=0o700, exist_ok=True)
    path = os.path.join(sdir, name + ".kitty-session")
    fd, tmp = tempfile.mkstemp(dir=sdir, prefix=".recover-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\nfocus_tab 0\n")
        os.replace(tmp, path)
    except BaseException:
        os.unlink(tmp)
        raise
    print(f"{OK} {path}")
    for e in shown:
        print(f"    {e['agent']:<13} {(e.get('cwd') or '').replace(os.path.expanduser('~'), '~')}  (last active {kittymux_journal.human_span(now - e.get('last', now))} ago)")
    print(f"  open it with: kirx sessions restore {name}")
    return 0


def sessions(argv: list[str]) -> int:
    cmd = argv[0] if argv and not argv[0].startswith("-") else "list"
    rest = argv[1:] if argv and not argv[0].startswith("-") else argv
    table = {"list": sessions_list, "save": sessions_save, "restore": sessions_restore, "new": sessions_new, "start": sessions_start, "check": sessions_check,
             "rewrite": sessions_rewrite, "history": sessions_history, "recover": sessions_recover}
    if cmd == "templates":
        for name, path in sorted(list_templates().items()):
            first = open(path, encoding="utf-8").readline().strip("# \n")
            print(f"  {name:<8} {first}")
        return 0
    if cmd == "autosave":
        return sessions_autosave()
    if cmd == "finalize":
        return sessions_finalize(rest)
    if cmd == "prepare":
        sock = _target_socket()
        if not sock:
            return 1
        sessions_prepare(sock)
        return 0
    if cmd not in table:
        print("usage: kirx sessions [list|save|restore|new|templates|check|prepare|rewrite|history|recover]", file=sys.stderr)
        return 2
    return table[cmd](rest)
