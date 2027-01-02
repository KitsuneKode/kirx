import json
import os
import shutil
import subprocess
import sys
import tempfile
import time

import kittymux_inbox

from . import HOME_DIR
from .banner import banner
from .common import c
from .sockets import _run


def _fc_families() -> set:
    """Lower-cased font family names known to fontconfig."""
    if not shutil.which("fc-list"):
        return set()
    out = _run(["fc-list", ":", "family"], 8)[1]
    return {f.strip().lower() for line in out.splitlines() for f in line.split(",")}


DEMO_THEME = """\
foreground #c0caf5
background #1a1b26
selection_foreground #1a1b26
selection_background #c0caf5
cursor #c0caf5
active_border_color #bb9af7
inactive_border_color #414868
color0 #15161e
color1 #f7768e
color2 #9ece6a
color3 #e0af68
color4 #7aa2f7
color5 #bb9af7
color6 #7dcfff
color7 #a9b1d6
color8 #414868
color9 #f7768e
color10 #9ece6a
color11 #e0af68
color12 #7aa2f7
color13 #bb9af7
color14 #7dcfff
color15 #c0caf5
"""

DEMO_THEME_LIGHT = """\
foreground #1f2335
background #f5f7fb
selection_foreground #f5f7fb
selection_background #2e7de9
cursor #1f2335
active_border_color #2e7de9
inactive_border_color #c4c8da
color0 #e9e9ed
color1 #f52a65
color2 #587539
color3 #8c6c3e
color4 #2e7de9
color5 #9854f1
color6 #007197
color7 #6172b0
color8 #a1a6c5
color9 #f52a65
color10 #587539
color11 #8c6c3e
color12 #2e7de9
color13 #9854f1
color14 #007197
color15 #3760bf
"""

DEMO_SESSION = """\
new_tab api
cd {home}
launch
new_tab claude
cd {home}
launch bash -c 'printf " Bash command\\n   rm -rf node_modules\\n Do you want to proceed?\\n ❯ 1. Yes\\n   2. No\\n"; exec -a claude sleep 86400'
new_tab codex
cd {home}
launch bash -c 'printf "• Working (12s • esc to interrupt)\\n"; exec -a codex sleep 86400'
new_tab antigravity
cd {home}
launch bash -c 'printf "  Thinking · 2m 4s (esc to interrupt)\\n"; exec -a agy sleep 86400'
new_tab droid
cd {home}
launch bash -c 'printf "No active subscription found.\\nSubscribe to start using Droid.\\n"; exec -a droid sleep 86400'
new_tab build
cd {project}
launch bash -c 'printf "\\033]9;4;1;64\\033\\\\\\n  Compiling workspace (64%%) — OSC 9;4 progress hairline in the tab bar\\n"; exec sleep 86400'
new_tab review
cd {home}
launch
launch --location=vsplit bash -c 'printf " Allow this command?\\n ❯ 1. Yes\\n   2. No\\n"; exec -a claude sleep 86400'
launch --location=hsplit bash -c 'printf "• Working (3m 2s • esc to interrupt)\\n"; exec -a codex sleep 86400'
new_tab panes
cd {home}
launch bash -c 'printf "\\n   PANE ONE\\n"; exec sleep 86400'
launch --location=vsplit bash -c 'printf "\\n   PANE TWO\\n"; exec sleep 86400'
launch --location=hsplit bash -c 'printf "\\n   PANE THREE\\n"; exec sleep 86400'
launch --location=vsplit bash -c 'printf "\\n   PANE FOUR\\n"; exec sleep 86400'
new_tab file-refs
cd {project}
launch bash -c 'printf "\\n  error[E0308]: mismatched types\\n    --> src/app.py:42:7\\n  see also README.md:3 and src/util.py:12\\n\\n  ctrl+shift+click a file:line to open it in your editor\\n"; exec "${{SHELL:-bash}}"'
new_tab scrollback
cd {home}
launch bash -c 'seq 1 500; exec "${{SHELL:-bash}}"'
new_tab app
cd {twins}/web/app
launch
new_tab app
cd {twins}/api/app
launch
new_tab notes
cd {home}
launch
focus_tab 1
"""


def _demo_world(tmp: str, state: str) -> str | None:
    """Build tools/demo_world.py's synthetic usage (a fake home the collectors read, a week of history) under `tmp`; returns the fake home, or None when it cannot."""
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("kittymux_demo_world", os.path.join(HOME_DIR, "tools", "demo_world.py"))
        dw = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(dw)
        from pathlib import Path
        home, now = Path(tmp) / "world" / "home", time.time()
        for fn in (dw.codex, dw.claude, dw.cursor, dw.devin):
            fn(home, now)
        dw.history(Path(state), now)
        return str(home)
    except Exception:
        return None


def _demo_events(sock: str, pid: int, state: str) -> None:
    """Two inbox events the demo's own agents do not produce by themselves (a limit and a finished run), bound to the demo's real windows so Jump works."""
    rc, out = _run(["kitty", "@", "--to", sock, "ls"], 4)
    if rc != 0:
        return
    try:
        data = json.loads(out)
    except ValueError:
        return
    win = {t.get("title"): (t.get("windows") or [{}])[0].get("id") for o in data for t in o.get("tabs", [])}
    now = time.time()
    for kind, agent, tab, title, age, extra in (("limit", "codex", "codex", "5h usage limit reached", 540, {"reset_at": now + 3 * 3600 + 50 * 60}),
                                                  ("done", "agy", "antigravity", "Finished in 4m 12s", 250, {})):
        if win.get(tab):
            kittymux_inbox.add(state, kittymux_inbox.make_event(kind, agent, win[tab], "screen", now - age, pid=pid, tab=tab, title=title, **extra))


def demo(argv: list[str]) -> int:
    edge = "bottom" if "--bottom" in argv else "left"
    light = "--light" in argv
    pixel = "--px" in argv or "--pixel" in argv
    if not shutil.which("kitty"):
        print("kitty not found", file=sys.stderr)
        return 1
    tmp = tempfile.mkdtemp(prefix="kittymux-demo-")
    cfg, state = os.path.join(tmp, "cfg"), os.path.join(tmp, "state")
    os.makedirs(cfg)
    os.makedirs(state, mode=0o700)
    import glob
    for path in [os.path.join(HOME_DIR, "python", "tab_bar.py"), os.path.join(HOME_DIR, "python", "window_title_bar.py")] + sorted(glob.glob(os.path.join(HOME_DIR, "python", "kittymux_*.py"))):
        os.symlink(path, os.path.join(cfg, os.path.basename(path)))
    tpl = open(os.path.join(HOME_DIR, "kittymux-keys.conf.tpl"), encoding="utf-8").read()
    open(os.path.join(cfg, "kittymux-keys.conf"), "w").write(tpl.replace("@KITTYMUX_HOME@", HOME_DIR))
    ltpl = open(os.path.join(HOME_DIR, "kittymux-leader.conf.tpl"), encoding="utf-8").read()
    open(os.path.join(cfg, "kittymux-leader.conf"), "w").write(
        ltpl.replace("@KITTYMUX_HOME@", HOME_DIR).replace("@KITTYMUX_LEADER@", "ctrl+space"))
    open(os.path.join(cfg, "theme.conf"), "w").write(DEMO_THEME_LIGHT if light else DEMO_THEME)
    env = dict(os.environ, KITTY_CONFIG_DIRECTORY=cfg, KITTYMUX_STATE=state, KITTYMUX_NOTIFY="0", KITTYMUX_REX="0")
    if pixel:
        import kittymux_switches
        kittymux_switches.apply_preset(state, "pixel")
    world = _demo_world(tmp, state)                            # synthetic usage for the panel's Usage view: nothing of yours is read or shown
    if world:
        env["KITTYMUX_USAGE_HOME"] = world
    fam = _fc_families()
    font_conf = "font_size 12\n"
    for cand in ("JetBrainsMono Nerd Font Mono", "CaskaydiaCove Nerd Font Mono", "FiraCode Nerd Font Mono",
                 "Hack Nerd Font Mono", "JetBrains Mono"):
        if cand.lower() in fam:
            font_conf += f"font_family {cand}\n"
            break
    if "symbols nerd font mono" in fam:
        font_conf += "symbol_map U+e000-U+e00a,U+e0a0-U+e0a3,U+e0b0-U+e0c8,U+e200-U+e2a9,U+e300-U+e3e3," \
                     "U+e5fa-U+e6b7,U+e700-U+e8ef,U+ea60-U+ec1e,U+ed00-U+efce,U+f000-U+f2ff,U+f300-U+f381," \
                     "U+f400-U+f533,U+f0001-U+f1af0 Symbols Nerd Font Mono\n"
    if "kittymux icons" not in fam or "--own-icon-font" in argv:
        # brand logos live in our own icon font — expose it to this window only
        data = os.path.join(tmp, "data")
        os.makedirs(os.path.join(data, "fonts"))
        shutil.copy(os.path.join(HOME_DIR, "assets", "kittymux-icons.ttf"), os.path.join(data, "fonts"))
        user_fonts = os.path.expanduser("~/.local/share/fonts")
        if os.path.isdir(user_fonts):
            # the user's fonts, minus an installed copy of OUR icon font: two files of one family and kitty may
            # pick the older (without the newest glyphs)
            os.makedirs(os.path.join(data, "fonts", "user"))
            for name in os.listdir(user_fonts):
                if name != "kittymux-icons.ttf":
                    os.symlink(os.path.join(user_fonts, name), os.path.join(data, "fonts", "user", name))
        env["XDG_DATA_HOME"] = data
    open(os.path.join(cfg, "kitty.conf"), "w").write(
        font_conf + "allow_remote_control socket-only\nlisten_on unix:/tmp/mykitty\n"
        "include theme.conf\n"
        f"include {cfg}/kittymux-keys.conf\ninclude {cfg}/kittymux-leader.conf\n"
        f"include {HOME_DIR}/kittymux.conf\ntab_bar_edge {edge}\nwindow_padding_width 10\n"
        f"geninclude {HOME_DIR}/python/kittymux_layout.py\n")      # last: the collapse button / layout keys need it
    project = os.path.join(tmp, "project")                     # a tiny project for the clickable file:line demo
    os.makedirs(os.path.join(project, "src"))
    for rel, n in (("src/app.py", 60), ("src/util.py", 30), ("README.md", 10)):
        with open(os.path.join(project, rel), "w") as f:
            f.write("".join(f"line {i} of {rel}\n" for i in range(1, n + 1)))
    twins = os.path.join(tmp, "twins")                         # two repos with an `app` folder each: same tab title, different projects
    for repo in ("web", "api"):
        os.makedirs(os.path.join(twins, repo, "app"))
        if shutil.which("git"):
            subprocess.run(["git", "init", "-q", "-b", "main", os.path.join(twins, repo)], capture_output=True)
    otpl = open(os.path.join(HOME_DIR, "open-actions.conf.tpl"), encoding="utf-8").read()
    open(os.path.join(cfg, "open-actions.conf"), "w").write(otpl.replace("@KITTYMUX_HOME@", HOME_DIR))
    workspace = os.path.join(tmp, "calm-otter")                # synthetic git repo so the demo never leaks your real $HOME
    os.makedirs(workspace)
    if shutil.which("git"):
        subprocess.run(["git", "init", "-q", "-b", "feat/agent-ux", workspace], capture_output=True)
    session = os.path.join(tmp, "demo.kitty")
    open(session, "w").write(DEMO_SESSION.format(home=workspace, project=project, twins=twins))

    banner()
    print(c("1", "kirx demo") + " — an isolated window; your config is untouched.\n")
    proc = subprocess.Popen(["kitty", "--class", "kittymux-demo", "--session", session], env=env,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
    sock = f"unix:/tmp/mykitty-{proc.pid}"
    for _ in range(60):
        if os.path.exists(sock[5:]):
            break
        time.sleep(0.1)
    time.sleep(1.5)
    _demo_events(sock, proc.pid, state)

    print("  try:")
    print(f"    {c('1', 'ctrl+alt+y')}       go to the agent that has waited for you longest")
    print(f"    {c('1', 'ctrl+alt+shift+space')}  find a tab, an agent, a conversation or an action; ⏎ does it, esc closes")
    print(f"    {c('1', 'ctrl+alt+g')}       what every agent is doing · {c('1', 'ctrl+alt+u')} usage")
    print(f"    {c('1', 'ctrl+alt+b')}       hide or show the sidebar · {c('1', 'ctrl+alt+shift+b')} sort it by what needs you")
    print(f"    {c('1', 'ctrl+alt+/')}       every key — type to search, esc closes")
    print(f"    {c('1', 'ctrl+space')} then {c('1', '?')}   leader mode card")
    print(f"  in the {c('1', 'panes')} tab:")
    print(f"    {c('1', 'ctrl+alt+e')}       number every pane, press a digit    {c('1', 'ctrl+alt+1..4')}        jump straight to pane N")
    print(f"    {c('1', 'ctrl+alt+d')}       turn the focused pane into its own tab    {c('1', 'ctrl+alt+shift+c')}  toggle pane headers")
    print(f"  in the {c('1', 'build')} tab: live OSC 9;4 progress · in {c('1', 'file-refs')}: {c('1', 'ctrl+shift+click')} src/app.py:42:7")
    print(f"  in the two {c('1', 'app')} tabs: the same title, each under its own project")
    print(f"  in the {c('1', 'scrollback')} tab: {c('1', 'ctrl+alt+PgUp / PgDn')} page · {c('1', 'ctrl+alt+Home / End')} oldest / live · {c('1', 'ctrl+alt+[')} {c('1', ']')} prompts")
    print(f"  the sidebar: drag its edge to resize · right-click a tab for its actions · closing a busy tab asks first")
    print(f"  from a pane here:  {c('1', 'kirx palette')} · {c('1', 'kirx settings')} · {c('1', 'kirx demo --light')}")
    print(f"\n  status is read from each agent's screen: an accent dot needs you, three dots work, a green tick is done, a red ! failed.")
    print("  close the kitty window to end the demo.\n")
    try:
        proc.wait()
    except KeyboardInterrupt:
        proc.terminate()
    shutil.rmtree(tmp, ignore_errors=True)
    return 0
