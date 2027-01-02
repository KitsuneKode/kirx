import json
import os
import re
import shlex
import shutil
import subprocess
import sys
import time

import kittymux_agents
import kittymux_diag
import kittymux_features
import kittymux_journal
import kittymux_launcher
import kittymux_layout
import kittymux_kept
import kittymux_reply
import kittymux_rexclient
import kittymux_switches
import kittymux_theme

from . import HOME_DIR, VERSION
from .agents import _resume_agents, probe_agent
from .banner import banner
from .common import BAD, CFG, OK, STATE, WARN, c
from .hooks import _there, ASK_FILES, HOOK_EVENTS, ask_path, ask_plan
from .keys import _hypr_conflicts, _key_clashes, twin_hints
from .sockets import _ls, _run, _socket_pid, _sockets


TESTED_KITTY_MINOR = 51          # the kitty 0.<minor>.x the smoke tests run against


class Report:
    def __init__(self) -> None:
        self.bad = 0
        self.warn = 0

    def ok(self, msg: str) -> None:
        print(f"  {OK} {msg}")

    def warning(self, msg: str, fix: str = "") -> None:
        self.warn += 1
        print(f"  {WARN} {msg}")
        if fix:
            print(f"      {c('2', '→ ' + fix)}")

    def fail(self, msg: str, fix: str = "") -> None:
        self.bad += 1
        print(f"  {BAD} {msg}")
        if fix:
            print(f"      {c('2', '→ ' + fix)}")


def binary_replaced(pid: int) -> bool:
    """True when the kitty process `pid` is running a binary that has since been replaced on disk (a package update): it keeps
    running its old code but loads Python files from the NEW install on demand and at every config reload — a mixed state
    kitty does not support (tab clicks, drags and reloads can misbehave until it is restarted)."""
    try:
        return os.readlink(f"/proc/{pid}/exe").endswith(" (deleted)")
    except OSError:
        return False


def scanner_age(state_dir: str, pid: int, now: float | None = None) -> float | None:
    """Seconds since the scanner of kitty `pid` last wrote scan-<pid>.json (it rewrites on any change
    and at least every 3 s), or None if there is no such file."""
    try:
        mtime = os.stat(os.path.join(state_dir, f"scan-{pid}.json")).st_mtime
    except OSError:
        return None
    return max(0.0, (time.time() if now is None else now) - mtime)


def _kitty_version() -> tuple[int, int, int] | None:
    rc, out = _run(["kitty", "--version"])
    m = re.search(r"(\d+)\.(\d+)\.(\d+)", out)
    return tuple(int(x) for x in m.groups()) if m else None  # type: ignore[return-value]


def live_checkout(cfg: str) -> str | None:
    """The checkout running kitties load: where the linked tab_bar.py really lives (install.sh links it), or None."""
    link = os.path.join(cfg, "tab_bar.py")
    if not os.path.islink(link):
        return None
    real = os.path.realpath(link)
    return os.path.dirname(os.path.dirname(real)) if os.path.isfile(real) else None


def _git_live(repo: str, *args: str) -> tuple[int, str]:
    """git in `repo`, never an inherited GIT_DIR/GIT_WORK_TREE (a hook running doctor), never taking index.lock in a live checkout."""
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    try:
        p = subprocess.run(["git", "--no-optional-locks", "-C", repo, *args], capture_output=True, text=True, timeout=3.0, env=env)
        return p.returncode, p.stdout.strip()
    except Exception:
        return 1, ""


def _doctor_live_checkout(r, cfg: str) -> None:
    """Running kitties load whatever that checkout has checked out, at every reload. A feature branch left checked out there runs
    as the release (and misses main's fixes); uncommitted edits are live the moment anything reloads. Develop in a worktree."""
    repo = live_checkout(cfg)
    if repo is None:
        return
    rc, top = _git_live(repo, "rev-parse", "--show-toplevel")
    if rc != 0 or os.path.realpath(top) != repo:
        return                    # not a git checkout of kittymux itself (a package, a copy inside a dotfiles repository): nothing to say
    rc, branch = _git_live(repo, "branch", "--show-current")       # not rev-parse --abbrev-ref: a tag named main makes that heads/main
    if rc != 0:
        return
    q = shlex.quote(repo)
    worktree_hint = "develop in a worktree (git worktree add .worktrees/<name> -b <name> main)"
    rc1, git_dir = _git_live(repo, "rev-parse", "--absolute-git-dir")
    rc2, common = _git_live(repo, "rev-parse", "--path-format=absolute", "--git-common-dir")
    if rc1 == 0 and rc2 == 0 and os.path.realpath(git_dir) != os.path.realpath(common):
        main_checkout = os.path.dirname(os.path.realpath(common))    # a linked worktree: `git switch main` there is refused (main is checked out)
        r.warning(f"your kitties load the worktree {repo} ({branch or 'detached'}), not the main checkout: a reload runs that worktree's code",
                  f"cd {shlex.quote(main_checkout)} && bin/kittymux upgrade  (re-links your kitties to the main checkout)")
    elif not branch:
        r.warning(f"your kitties load {repo} at a detached commit, not main", f"git -C {q} switch main, then `kirx upgrade`; {worktree_hint}")
    elif branch != "main":
        r.warning(f"your kitties load {repo} on branch {branch}, not main: a reload runs that branch's code, without main's fixes",
                  f"git -C {q} switch main, then `kirx upgrade`; {worktree_hint}")
    else:
        rc, dirty = _git_live(repo, "status", "--porcelain", "--untracked-files=no")
        if rc != 0:
            return                                                     # could not tell (a timeout): no claim either way
        if dirty:
            n = len(dirty.splitlines())
            r.warning(f"your kitties load {repo}, which has {n} uncommitted change(s): they are live at the next reload",
                      f"commit or move them to a worktree; {worktree_hint}")
        else:
            r.ok(f"kitties load {repo} on main")


def _doctor_legacy_scripts(r) -> None:
    """The socket lives in a private directory, but older scripts look for /tmp/mykitty-<pid> (what `listen_on unix:/tmp/mykitty` made). Say how many of
    YOUR scripts do, and whether the compatibility link that keeps them working is on (feature `socketlink`)."""
    import glob as _glob
    n = 0
    for path in sorted(_glob.glob(os.path.join(CFG, "*.sh")))[:200]:
        try:
            with open(path, encoding="utf-8", errors="replace") as f:
                n += "/tmp/mykitty" in f.read(65536)
        except OSError:
            pass
    if not n:
        return
    if kittymux_features.enabled("socketlink", STATE):
        r.ok(f"{n} of your scripts in {CFG} look for /tmp/mykitty-<pid>: kirX keeps a link there, so they still find kitty")
    else:
        r.warning(f"{n} of your scripts in {CFG} look for /tmp/mykitty-<pid>, and the socket is elsewhere", "turn the link back on:  kirx settings on socketlink  (then reload)")


def _conf_text(path: str, seen: set | None = None) -> str:
    """kitty.conf plus everything it includes (absolute or relative), best effort."""
    seen = seen or set()
    path = os.path.expanduser(path)
    if path in seen or not os.path.isfile(path):
        return ""
    seen.add(path)
    try:
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read()
    except OSError:
        return ""
    out = [text]
    for m in re.finditer(r"^\s*include\s+(\S+)", text, re.M):
        inc = os.path.expanduser(m.group(1))
        if not os.path.isabs(inc):
            inc = os.path.join(os.path.dirname(path), inc)
        out.append(_conf_text(inc, seen))
    return "\n".join(out)


def doctor_cmd(argv: list[str]) -> int:
    if not argv:
        return quick_check()
    if argv == ["--full"]:
        return doctor()
    if argv == ["--help"]:
        print("usage: kirx doctor [--full | --bundle [DIRECTORY]]")
        return 0
    if argv[0] != "--bundle" or len(argv) > 2:
        print("usage: kirx doctor [--full | --bundle [DIRECTORY]]", file=sys.stderr)
        return 2
    import kittymux_diagnostics
    facts = kittymux_diagnostics.summary(kittymux_layout.state_dir(), VERSION, _run(["kitty", "--version"])[1],
                                         kittymux_features.resolve_all())
    try:
        path = kittymux_diagnostics.bundle(argv[1] if len(argv) == 2 else os.getcwd(), facts)
    except (OSError, ValueError):
        print("kirx doctor: could not write bundle; choose a writable directory", file=sys.stderr)
        return 1
    print(f"saved {path} (generated facts only; no raw logs or private content)")
    return 0


def _probe_kitty() -> dict:
    """Ask kitty's own Python, in one call, for what its parts allow: compatibility, what draws the pictures ("" for text) and what is wrong with
    the first choice, the native encoder and shaders. A packaged kitty may bring its own Python."""
    code = """
import json, sys
sys.path.insert(0, sys.argv[1])
import kittymux_kitty as compat
ok, detail = compat.check()
out = {"compat": ok, "detail": detail}
try:
    import kittymux_paint as paint
    out.update(paint=paint.PAINTER, why=paint.WHY)
    import kittymux_layout as layout, kittymux_cards as cards
    out.update(encoder=cards.available(), shader=layout.shader_support())
except Exception as e:
    out.setdefault("why", str(e))
print(json.dumps(out))
"""
    rc, out = _run(["kitty", "+runpy", code, os.path.join(HOME_DIR, "python")], 2.5)
    if rc != 0:
        return {}
    try:
        data = json.loads(out.strip().splitlines()[-1])
        return data if isinstance(data, dict) else {}
    except (ValueError, IndexError):
        return {}


def _check_requirements(r) -> None:
    print("\nrequirements")
    ver = _kitty_version()
    if ver is None:
        r.fail("kitty not found", "install kitty ≥ 0.48 (0.49+ recommended)")
    elif ver < (0, 48, 0):
        r.fail(f"kitty {'.'.join(map(str, ver))} is too old", "vertical tabs need ≥ 0.48; 0.49+ recommended")
    elif ver >= (0, TESTED_KITTY_MINOR + 1, 0):
        r.warning(f"kitty {'.'.join(map(str, ver))} is newer than the tested 0.{TESTED_KITTY_MINOR}.x",
                  "kirX wraps a few kitty internals (tab-bar mouse handling, tab hit-testing); if the bar "
                  "misbehaves after a kitty update, run `kirx upgrade` and report it")
    elif ver < (0, 49, 2):
        r.warning(f"kitty {'.'.join(map(str, ver))}: update to 0.49.2 or newer",
                  "0.49.2 fixes a file-transfer confirmation bypass by a malicious remote program, lowers input latency, "
                  "makes tab drag-and-drop insert instead of swap, and adds clickable file:line references")
    else:
        r.ok(f"kitty {'.'.join(map(str, ver))}")
    for dep, why in (("fzf", "terminal pickers"), ("git", "worktrees and change tracking"),
                     ("notify-send", "desktop notifications")):
        r.ok(f"{dep} (optional)") if shutil.which(dep) else r.warning(f"{dep} not found — {why} disabled")
    probe = _probe_kitty() if ver is not None else {}
    if probe.get("compat") is False:
        detail = probe.get("detail") or "this kitty's internals changed"
        r.warning(f"floating cards, menus, rail padding and hover previews fell back: {detail}")
    painter, why = probe.get("paint", ""), probe.get("why", "kitty's Python did not answer")
    wanted = kittymux_switches.painter(kittymux_layout.state_dir())[0]
    if painter and why and wanted == "rust":
        r.warning(f"pictures are drawn with Cairo, not with kirX's painter: {why}", "build it again with ./install.sh --painter, or run `kirx settings set painter cairo`")
    elif painter:
        r.ok({"rust": "pictures: kirX's painter", "cairo": "pictures: cairo, Pango and librsvg"}[painter] + " (optional)")
    else:
        r.warning(f"no pictures, the sidebar and the card are text: {why}", "build kirX's painter with ./install.sh --painter (needs Rust), or install python-cairo, python-gobject, pango and librsvg")


def _check_install(r) -> None:
    print("\ninstall")
    for command in ("kirx", "kittymux"):
        on_path = shutil.which(command)
        if on_path and os.path.realpath(on_path) == os.path.realpath(os.path.join(HOME_DIR, "bin", command)):
            r.ok(f"`{command}` command on PATH ({on_path})")
        elif on_path:
            r.warning(f"`{command}` on PATH is a different copy: {os.path.realpath(on_path)}", "run ./install.sh to point it at this checkout")
        else:
            r.warning(f"`{command}` is not on your PATH", "run ./install.sh and make sure ~/.local/bin is on PATH")
    conf = os.path.join(CFG, "kitty.conf")
    text = _conf_text(conf)
    if not text:
        r.fail(f"{conf} not found", "run ./install.sh")
    else:
        for needle, label in (("kittymux-keys.conf", "keybindings"), ("kittymux.conf", "core options")):
            if needle in text:
                r.ok(f"{label} included")
            else:
                r.fail(f"{label} not included by kitty.conf", "run ./install.sh")
        if re.search(r"^\s*watcher\s+\S*pane-state\.py", text, re.M):
            r.ok("pane-state watcher loaded (agent status)")
        else:
            r.fail("pane-state watcher not configured", "run ./install.sh (the keys conf adds it)")
        listen = re.search(r"^\s*listen_on\s+unix:(\S+)", text, re.M)
        rc = re.search(r"^\s*allow_remote_control\s+(\S+)", text, re.M)
        if rc and rc.group(1) in ("yes", "socket", "socket-only") and listen:
            r.ok("remote control + listen_on enabled")
            if rc.group(1) == "yes":
                r.warning("allow_remote_control yes lets any program in a terminal (an agent's output, a file you cat) control kitty with an escape sequence",
                          "use  allow_remote_control socket-only  — kirX only needs the socket")
            if listen.group(1).startswith("/tmp/"):
                r.warning("listen_on puts the control socket in /tmp, which any local user can write to",
                          "prefer  listen_on unix:${XDG_RUNTIME_DIR}/mykitty  (private 0700 directory; kirX finds it there too)")
        else:
            r.warning("remote control may be off", "add to kitty.conf: allow_remote_control socket-only / listen_on unix:${XDG_RUNTIME_DIR}/mykitty")
        if listen and not listen.group(1).startswith("/tmp/"):
            _doctor_legacy_scripts(r)
    import glob as _glob
    required = ["tab_bar.py", "window_title_bar.py"]
    if not os.path.isfile(os.path.join(HOME_DIR, "RELEASE")):
        required.extend(sorted(os.path.basename(g) for g in _glob.glob(os.path.join(HOME_DIR, "python", "kittymux_*.py"))))
    for f in required:
        p = os.path.join(CFG, f)
        (r.ok(f"{f} → linked") if os.path.exists(p) else r.fail(f"{f} missing from {CFG}", "run ./install.sh"))
    _doctor_live_checkout(r, CFG)
    fonts = _run(["fc-list", ":family=kittymux icons"])[1] if shutil.which("fc-list") else ""
    r.ok("brand icon font installed") if "kittymux" in fonts.lower() else \
        r.warning("brand icon font not found — agent logos will show as boxes", "run ./install.sh (copies it to ~/.local/share/fonts)")
    if os.path.isdir(STATE):
        mode = os.stat(STATE).st_mode & 0o777
        r.ok(f"state dir {STATE}") if mode == 0o700 else r.warning(f"state dir mode is {oct(mode)}", f"chmod 700 {STATE}")
    else:
        r.warning(f"state dir {STATE} missing", "it is created on first run of install.sh")


def _check_live_kitty(r) -> list[str]:
    print("\nlive kitty")
    recent = kittymux_diag.recent_failures(kittymux_layout.state_dir(), 3)
    if recent:
        r.warning("recent commands that could not reach a kitty (newest last)", "\n      ".join(recent))
    socks = _sockets()
    if not socks:
        r.warning("no kitty remote-control socket found", kittymux_diag.SETUP_HINT)
    else:
        rc, out = _run(["kitty", "@", "--to", socks[0], "get-colors"])
        if rc == 0:
            p = kittymux_theme.from_colors(kittymux_theme.parse_kitty_colors(out))
            r.ok(f"connected ({socks[0]}); theme accent #{p.accent:06x}, bar #{p.bar:06x}")
        else:
            r.warning(f"could not query {socks[0]}", "is allow_remote_control on for that instance?")

    for sock in socks:
        pid = _socket_pid(sock)
        if pid is None:
            continue
        if binary_replaced(pid):
            r.warning(f"kitty {pid} was updated while it was running (its binary was replaced)",
                      "restart it when convenient: a running kitty mixes old code with the new install's Python files, "
                      "and clicks, drags and config reloads can misbehave until then (save sessions first: ctrl+alt+shift+s)")
        age = scanner_age(STATE, pid)
        if age is None:
            r.warning(f"agent scanner is not running in kitty {pid} (statuses fall back to hooks/titles)",
                      "reload that kitty twice (kirx upgrade) — the tab bar starts the scanner on load")
        elif age > 10:
            r.warning(f"agent scanner in kitty {pid} last reported {age:.0f}s ago", "reload it twice (kirx upgrade)")
        else:
            r.ok(f"agent scanner alive in kitty {pid}")

    elog = os.path.join(STATE, "tab_bar-error.log")
    if os.path.exists(elog) and os.path.getsize(elog) > 0:
        last = [l for l in open(elog, encoding="utf-8", errors="replace").read().splitlines() if l.strip()][-1]
        r.warning(f"the tab bar hit an error: {last[:110]}",
                  f"details in {elog} — fix, then reload with ctrl+shift+alt+r (clear the log afterwards)")
    else:
        r.ok("no tab bar errors logged")
    return socks


def _check_hooks(r) -> None:
    print("\nagent hooks (status dots, messages, notifications)")
    hooks_ok = False
    sj = ask_path("claude", os.environ)
    if os.path.exists(sj) and "mux-status" in open(sj, encoding="utf-8", errors="replace").read():
        hooks_ok = True
        try:
            have = json.load(open(sj, encoding="utf-8")).get("hooks", {})
        except (OSError, ValueError):
            have = {}
        missing = [e for e in HOOK_EVENTS if not any("mux-status" in h.get("command", "") for g in have.get(e, [])
                                                     if isinstance(g, dict) for h in g.get("hooks", []))]
        if not any(_there(h.get("command", ""), "mux-context") for g in have.get("SessionStart", [])
                   if isinstance(g, dict) for h in g.get("hooks", [])):
            missing.append("SessionStart")
        if missing:
            r.warning(f"Claude Code hooks lack {', '.join(missing)}",
                      "run `kirx hooks --install` (backs up settings.json first): Claude then reports a finished "
                      "tool call / ended session itself, so a quiet screen is never mistaken for a completion")
        else:
            r.ok("Claude Code hooks call mux-status (all events)")
    elif shutil.which("claude"):
        r.warning("Claude Code found but no mux-status hooks", "see README → Agent status hooks (or: kirx hooks)")
    cx = os.path.join(os.path.dirname(ask_path("codex", os.environ)), "config.toml")
    if os.path.exists(cx) and "mux-status" in open(cx, encoding="utf-8", errors="replace").read():
        r.ok("Codex notify calls mux-status")
    plans = [ask_plan(a, ask_path(a, os.environ)) for a in ASK_FILES if shutil.which(a)]
    off = [p["agent"] for p in plans if p["state"] == "off" and not p["declined"]]
    if off:
        names, flag = ", ".join(map(kittymux_reply.name, off)), "--ask" if off[0] == "claude" else f"--{off[0]}"
        r.ok(f"optional: allow and deny from the card is off for {names} (turn it on from a request in the card, or: kirx hooks {flag} --install)")
    if not hooks_ok and not shutil.which("claude"):
        r.ok("no hook-capable agents detected (heuristic status still works)")


def _check_resume(r) -> None:
    print("\nagent resume (sessions come back with their conversation)")
    for line in kittymux_journal.health(kittymux_layout.state_dir()):
        r.warning(line, "see /docs/users/sessions-and-restore (The journal)")
    resume_defs = _resume_agents()
    for name in sorted(resume_defs):
        if not shutil.which(name) and not any(shutil.which(a) for a in resume_defs[name].get("names", [])):
            continue
        ok, detail, _ = probe_agent(name, resume_defs[name])
        r.ok(f"{name}: resume flags confirmed in its --help") if ok else r.warning(f"{name}: {detail}", "kirX will restore it as a new conversation; adjust ~/.config/kittymux/resume.json (docs/sessions.md)")
    known = {kittymux_agents.AGENTS[a].name if hasattr(kittymux_agents.AGENTS[a], "name") else a for a in kittymux_agents.AGENTS}
    covered = set(resume_defs) | {a for d in resume_defs.values() for a in d.get("names", [])}
    for name in sorted(k for k in kittymux_agents.AGENTS if k not in covered):
        if shutil.which(name):
            r.warning(f"{name} is installed but has no resume definition",
                      f"`{name} --help` shows its resume flags; add them to ~/.config/kittymux/resume.json (docs/sessions.md) and `kirx sessions check` will verify them")


def _check_settings(r) -> None:
    print("\nbar settings (kirx settings)")
    try:
        live = [n for n in kittymux_features.FEATURES if n in kittymux_features.live()]
        r.ok("  ".join(f"{n} {'on' if kittymux_features.enabled(n) else 'off'}" for n in live)
             + "   (planned, no effect yet: " + ", ".join(sorted(kittymux_features.PLANNED, key=kittymux_features.FEATURES.index)) + ")")
    except Exception as e:                                   # a status line must never break doctor
        r.warning(f"could not read the feature switches: {e}")


def _check_shortcuts(r) -> None:
    print("\nyour shortcuts (kirx keys)")
    clashes = _key_clashes()
    if not clashes:
        r.ok("no chord is defined by both your kitty config and kirX")
    else:
        shown = ", ".join(cl[0] for cl in clashes[:6]) + (" …" if len(clashes) > 6 else "")
        r.warning(f"{len(clashes)} chords are defined by both your kitty config and kirX — kirX's wins (it loads later): {shown}",
                  "`kirx keys` lists them with both actions; most are kirX's scripts replacing your older ones — rebind ours or remove yours for the rest")


def _check_launcher(r) -> None:
    print("\nlauncher (kirx pick)")
    menus = [m for m in ("rofi", "fuzzel", "fzf") if shutil.which(m)]
    gui = [m for m in menus if m != "fzf"]
    if gui:
        r.ok(f"{gui[0]} found — bind `kirx pick --menu {gui[0]}` in your window manager to reach any agent from anywhere")
    elif "fzf" in menus:
        r.warning("no rofi or fuzzel: `kirx pick` works inside kitty (ctrl+alt+v, fzf) but not from your window manager", "install rofi or fuzzel for a global launcher")
    else:
        r.warning("no fzf, rofi or fuzzel: `kirx pick` has no menu to show", "install fzf (inside kitty) or rofi / fuzzel (global)")
    have = [n for n in kittymux_launcher.SPAWN_ORDER if shutil.which(n)]
    r.ok("spawn keys (ctrl+alt+shift+o): " + (", ".join(have) if have else "no agent CLI on PATH"))


def _check_rex(r, socks) -> None:
    print("\nrex (persistent sessions)")
    try:
        live_ls = _ls(socks[0]) if socks else None
        rh = kittymux_rexclient.rex_health(live_ls)
        if not rh["installed"]:
            r.ok("rex not installed (optional — keep tabs running while the server stays up, see " + rh["install_url"] + ")")
        else:
            ver_s = f" {rh['version']}" if rh["version"] else ""
            rev_s = f" (API rev {rh['api_revision']})" if rh["api_revision"] is not None else ""
            if rh["state"] == "Running":
                r.ok(f"local rex-server running{ver_s}{rev_s} · {rh['sessions']} session(s) · socket {rh['socket']}")
            else:
                r.warning(f"rex installed ({rh['binary']}) but local server is {rh['state']}",
                          "start local persistence with `kirx rex setup --install-service --start --skills`")
            if "enabled" in rh["systemd_unit"]:
                r.ok(f"systemd user service {rh['systemd_unit']} · linger: {rh['linger']}")
            else:
                r.warning(f"rex systemd service is {rh['systemd_unit']} (linger: {rh['linger']})",
                          "enable boot/logout persistence with `kirx rex setup --install-service --linger`")
            if rh["linger"] not in ("yes", "unknown"):
                r.warning(f"systemd linger is {rh['linger']} (rex-server stops on logout)",
                          "run `kirx rex setup --linger` so sessions survive logout")
            if rh["terminfo_ready"]:
                r.ok("xterm-rex terminfo installed")
            else:
                r.warning("xterm-rex terminfo not detected", "run `rex terminfo setup` for full terminal capability reporting")
            if rh["skills_current"] > 0:
                r.ok(f"Rex agent skills current ({rh['skills_current']} agent(s))")
            else:
                r.warning("Rex agent skills not configured", "run `kirx rex setup --skills` for OSC 7501 / 7577 agent integration")
            lacking = kittymux_kept.lacking()
            if rh["persist_on"] and lacking and rh["state"] == "Running":
                r.warning(f"new tabs end with kitty: {lacking}", "turn off Keep tabs running in the settings if you do not want it")
            r.ok(f"modes: keep tabs running {'on' if rh['persist_on'] else 'off'} · rex-autoreattach {'on' if rh['autoreattach_on'] else 'off'}")
            if rh["stale_blocks"]:
                r.warning(f"{len(rh['stale_blocks'])} Kitty pane(s) reference Rex blocks that are no longer on rex-server",
                          "close or detach those stale panes and re-open with `kirx rex workspace`")
    except Exception as e:
        r.warning(f"could not inspect local Rex status: {e}")


def _check_window_manager(r) -> None:
    print("\nwindow manager")
    steals = kittymux_layout.hypr_focus_on_activate()
    if steals:
        if kittymux_layout.attention_allowed(kittymux_layout.state_dir(), steals):
            r.warning("Hyprland `misc:focus_on_activate` is on and kirX attention requests are forced on",
                      "any bell then pulls focus to that window; remove `attention-on` from the state dir to let kirX switch them off")
        else:
            r.ok("attention bells are off: Hyprland `misc:focus_on_activate` would turn a bell into a focus steal")
    conflicts = _hypr_conflicts()
    if shutil.which("hyprctl"):
        if conflicts:
            hints = twin_hints(conflicts)
            r.warning("Hyprland already binds: " + ", ".join(conflicts),
                      "those kirX keys will never reach kitty — remap them in kittymux-keys.conf.tpl, or use leader mode (install.sh --leader)"
                      + ("; these jobs still have a key: " + "; ".join(hints) if hints else ""))
        else:
            r.ok("no ctrl+alt key conflicts with Hyprland")
    else:
        r.ok("no Hyprland detected (skipping key-conflict check)")


def doctor() -> int:
    r = Report()
    banner()
    print(c("1", "kirx doctor") + c("2", f"  {HOME_DIR}"))

    _check_requirements(r)
    _check_install(r)
    socks = _check_live_kitty(r)
    _check_hooks(r)
    _check_resume(r)
    _check_settings(r)
    _check_shortcuts(r)
    _check_launcher(r)
    _check_rex(r, socks)
    _check_window_manager(r)

    print()
    if r.bad:
        print(f"{BAD} {r.bad} problem(s), {r.warn} warning(s)")
        return 1
    print(f"{OK} healthy" + (f" — {r.warn} optional warning(s)" if r.warn else ""))
    return 0


def quick_check() -> int:
    """No network, agent probes, live kitty commands or repository walks."""
    import kittymux_switches as switches
    ver = _kitty_version()
    if not ver or ver < (0, 48, 0):
        print("Sidebar and cards off. Next: install kitty 0.48 or newer.")
        return 1
    print(f"kitty {'.'.join(map(str, ver))} and Python are ready.")
    text = _conf_text(os.path.join(CFG, "kitty.conf"))
    included = set(re.findall(r"(?m)^\s*(?:gen)?include\s+(?:\S*/)?(\S+)", text))
    if not {"kittymux.conf", "kittymux-keys.conf", "kittymux_layout.py"} <= included or not live_checkout(CFG):
        print("Next: run install.sh to connect kirX to kitty.")
        return 1
    print("Keys and sidebar linked.")
    probe = _probe_kitty()
    if probe.get("compat") is False:
        detail = probe.get("detail") or "this kitty's internals changed"
        print(f"Floating cards, menus, rail padding and hover previews fell back — {detail}.")
    layout = kittymux_layout.base_layout(STATE, 0, CFG)
    if probe.get("paint"):
        print(f"Painter: {probe['paint']}")
    reason = ""
    if layout.edge != "left" or layout.mode == "hidden":
        reason = "choose the left sidebar"
    elif not switches.enabled("pxbar", STATE) or not switches.enabled("cards", STATE):
        reason = "disabled in settings"
    elif ver < (0, 51, 1):
        reason = "needs kitty 0.51.1 or newer"
    elif not probe.get("paint"):
        reason = "text sidebar, run kirx doctor --full for the painter error"
    elif not probe.get("encoder"):
        reason = "native encoder unavailable"
    elif not probe.get("shader"):
        reason = "no matching shaders or slangc"
    print("Pane cards off — " + reason if reason else "Pane cards ready if the GPU accepts the shaders.")
    if not re.search(r"(?m)^\s*allow_remote_control\s+socket-only\b", text) or not re.search(r"(?m)^\s*listen_on\s+unix:", text):
        print("Next: check kitty.conf for allow_remote_control socket-only and listen_on unix:${XDG_RUNTIME_DIR}/mykitty.")
    elif not shutil.which("kirx"):
        print("Next: add ~/.local/bin to your PATH.")
    else:
        print("Next: open a new kitty and press ctrl+shift+space for sessions." if shutil.which("fzf")
              else "Next: open a new kitty and press ctrl+alt+/ for shortcuts.")
    return 0
