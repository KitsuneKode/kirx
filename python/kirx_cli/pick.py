import json
import os
import shutil
import subprocess
import sys
import time

import kittymux_inbox
import kittymux_journal
import kittymux_launcher
import kittymux_layout
import kittymux_pick

from . import HOME_DIR
from .common import OK
from .history import _reopenable, reopen_entry
from .sockets import _focus_cwd, _focus_wm, _focused_socket, _ls, _run, _socket_pid, _sockets


def _pick_data(now: float) -> tuple[list, list, list, list]:
    return kittymux_pick.collect(kittymux_layout.state_dir(), now, _sockets(), _ls)


def _choose_menu(pref: str) -> str | None:
    have = [m for m in ("rofi", "fuzzel", "fzf") if shutil.which(m)]
    if pref and pref != "auto":
        return pref if pref in have else None
    tty = sys.stdin.isatty() and sys.stdout.isatty()
    order = ["fzf", "rofi", "fuzzel"] if tty else ["rofi", "fuzzel"]
    return next((m for m in order if m in have), None)


def _toggle_flag(row: dict, field: str) -> int:
    """pin / settle the conversation a picker row stands for (a toggle: pinning a pinned one unpins it)."""
    key = row.get("jkey")
    if not key:
        print(f"kirx pick: nothing to {field} on this row" + (" (only agent windows and conversations can be)" if field != "ack" else ""), file=sys.stderr)
        return 1
    if field == "pinned" and not (row.get("pinned")) and not kittymux_journal.set_flag(kittymux_layout.state_dir(), key, "pinned", True):
        return 1
    if field == "pinned" and row.get("pinned") and not kittymux_journal.set_flag(kittymux_layout.state_dir(), key, "pinned", False):
        return 1
    if field == "settled":
        if row["kind"] != "closed":
            print("kirx pick: only a closed conversation can be settled (a running one is live)", file=sys.stderr)
            return 1
        if not kittymux_journal.set_flag(kittymux_layout.state_dir(), key, "settled", not row.get("settled")):
            return 1
    return 0


def _do_row(row: dict, how: str, sock: str | None) -> int:
    a = row["action"]
    sdir = kittymux_layout.state_dir()
    if how == "ack":
        if row.get("event"):
            kittymux_inbox.ack(sdir, time.time(), ids=[row["event"]])
            print(f"{OK} marked read")
            return 0
        print("kirx pick: only attention events can be marked read", file=sys.stderr)
        return 1
    if how == "pin":
        return _toggle_flag(row, "pinned")
    if how == "settle":
        return _toggle_flag(row, "settled")
    if a["op"] == "jump":
        from .inbox import inbox_jump
        return inbox_jump({"pid": a.get("pid"), "w": a.get("w")})            # also marks that window's events read
    if a["op"] == "reopen":
        target = next((e for e in _reopenable(time.time()) if e["key"] == a.get("key")), None)
        sock = sock or _focused_socket()
        if target is None or not sock or not reopen_entry(target, sock):
            return 1
        _focus_wm(_socket_pid(sock), sock)
        return 0
    if a["op"] == "usage":
        from .usage import usage_cmd
        return usage_cmd(["--window"])
    if a["op"] == "spawn":
        from .spawn import spawn
        return spawn([a["agent"], f"--{a['where']}", "--focus-wm"])
    return 1


def _write_rofi_theme(sock: str | None) -> str | None:
    """Our rofi theme for the live kitty colours, written 0600 into the state dir; None (→ the user's own rofi theme) when the colours cannot be read."""
    if not sock:
        return None
    rc, out = _run(["kitty", "@", "--to", sock, "get-colors"], 4)
    if rc != 0:
        return None
    import kittymux_theme
    p = kittymux_theme.from_colors(kittymux_theme.parse_kitty_colors(out))
    hexc = lambda v: f"#{v:06x}"                                    # noqa: E731
    colors = {k: hexc(getattr(p, k)) for k in ("bg", "bar", "surface", "surface_hi", "text", "muted", "faint", "accent", "waiting", "working", "alert")}
    text = kittymux_launcher.rofi_theme(colors, os.path.join(HOME_DIR, "assets", "notify", "kittymux.png"))
    if not text:
        return None
    path = os.path.join(kittymux_layout.state_dir(), "rofi-kittymux.rasi")
    try:
        os.makedirs(os.path.dirname(path), mode=0o700, exist_ok=True)
        tmp = f"{path}.{os.getpid()}.tmp"
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            f.write(text)
        os.replace(tmp, path)
    except OSError:
        return None
    return path


def pick(argv: list[str]) -> int:
    """`kirx pick [--menu rofi|fuzzel|fzf|auto] [--list|--json]` — one searchable list of everything that wants you, every running agent, every conversation you closed,
    and a new agent: type to filter, Enter goes there. Bind it in your window manager (`kirx pick --menu rofi`) to reach any agent from anywhere."""
    menu_pref = next((argv[i + 1] for i, a in enumerate(argv[:-1]) if a == "--menu"), "auto")
    focused = _focused_socket()                  # decided BEFORE the menu opens: a menu takes the keyboard focus away from kitty
    if focused:
        os.environ["KITTYMUX_TARGET"] = focused
    include_settled = "--all" in argv
    theme, notify_dir, mascot = None, None, None
    menu = None
    for _round in range(12):                     # ack / pin / settle / "show settled" refresh the list and ask again; anything else leaves
        now = time.time()
        rows = kittymux_pick.rows(kittymux_layout.state_dir(), HOME_DIR, now, _pick_data(now), _focus_cwd(focused), include_settled)
        if "--json" in argv:
            print(json.dumps(rows, indent=1))
            return 0
        if "--list" in argv:
            for r in rows:
                print(r["text"])
            return 0
        if not rows:
            print("kirx pick: nothing to show (no agents installed, running or closed)", file=sys.stderr)
            return 1
        if menu is None:
            menu = _choose_menu(menu_pref)
            if menu is None:
                print("kirx pick: no menu program (install rofi or fuzzel for a window-manager launcher, or run it inside kitty with fzf)", file=sys.stderr)
                return 1
            if menu == "rofi" and "--no-theme" not in argv and os.environ.get("KITTYMUX_ROFI_THEME") != "user":
                theme = _write_rofi_theme(focused)
                if theme:
                    notify_dir, mascot = os.path.join(HOME_DIR, "assets", "notify"), os.path.join(HOME_DIR, "assets", "notify", "kittymux.png")
        n_need = sum(1 for r in rows if r["kind"] == "event")
        msg = f"{n_need} need you · alt+a read · alt+p pin · alt+s settle" if menu == "rofi" else ""
        cmd, stdin = kittymux_launcher.menu_command(menu, rows, msg, theme, notify_dir, mascot)
        try:
            r = subprocess.run(cmd, input=stdin, stdout=subprocess.PIPE, text=True, timeout=600)
        except (OSError, subprocess.SubprocessError):
            print(f"kirx pick: could not run {menu}", file=sys.stderr)
            return 1
        choice = kittymux_launcher.parse_choice(menu, rows, r.returncode, r.stdout)
        if choice is None:
            return 0                                              # cancelled
        row, how = choice
        if how == "open" and row["action"]["op"] == "all":
            include_settled = True
            continue
        rc = _do_row(row, how, focused)
        if how == "open" or rc != 0:
            return rc
    return 0


def activity_cmd(argv: list[str]) -> int:
    """`kirx activity [--json [--all-panes]]` — every agent in every kitty, needs-you first. Without --json it opens the card over this pane."""
    want_json = "--json" in argv
    if any(a not in ("--json", "--all-panes") for a in argv) or ("--all-panes" in argv and not want_json):
        print("usage: kirx activity [--json [--all-panes]]", file=sys.stderr)
        return 2
    if not want_json:
        from .modal import modal_cmd
        return modal_cmd(["activity"])
    now = time.time()
    import kittymux_resources as resources
    panes = {}

    def listing(sock):
        data = _ls(sock) or []
        pid = _socket_pid(sock)
        for osw in data:
            for tab in osw.get("tabs", []):
                for w in tab.get("windows", []):
                    client = next((c for p in w.get("foreground_processes") or () if (c := resources.attached(p.get("cmdline")))), None)
                    if not client and (w.get("user_vars") or {}).get("kittymux_rex_block"):
                        client = resources.attached(w.get("cmdline")) or "rex"
                    panes[pid, w["id"]] = client or w.get("pid")
        return data

    sockets, state_dir = _sockets(), kittymux_layout.state_dir()
    if "--all-panes" in argv:
        for sock in sockets:
            listing(sock)
        readings = resources.sample(panes, state_dir)
        print(json.dumps({"panes": [{"pid": pid, "w": w, "resources": readings.get((pid, w))} for pid, w in panes]}))
        return 0

    events, windows, _, _ = kittymux_pick.collect(state_dir, now, sockets, listing)
    agents = {(w["pid"], w["w"]) for w in windows}
    readings = resources.sample({key: panes.get(key) for key in agents}, state_dir, {pid for pid, _ in panes})
    for w in windows:
        w["resources"] = readings.get((w["pid"], w["w"]))
    keep = ("id", "pid", "w", "severity", "t")
    print(json.dumps({"windows": [{k: w.get(k) for k in ("pid", "w", "agent", "state", "tab", "cwd", "session", "asks", "since", "resources")} for w in windows],
                      "events": [{k: e.get(k) for k in keep} for e in events]}))
    return 0
