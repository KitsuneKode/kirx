import shutil
import subprocess
import sys

import kittymux_layout
import kittymux_theme

from .common import CFG, OK, c
from .sockets import _focused_socket, _no_socket, _notify, _nudge_bars, _reloaded, _run, _socket_pid


def layout(argv: list[str]) -> int:
    cmd = argv[0] if argv else "show"
    arg = argv[1] if len(argv) > 1 else ""
    sdir = kittymux_layout.state_dir()
    sock = _focused_socket()
    pid = _socket_pid(sock) if sock else None
    if pid is None:
        return _no_socket("layout")
    current = kittymux_layout.base_layout(sdir, pid, CFG)

    if cmd == "show":
        saved = kittymux_layout.load(sdir, pid)
        print(f"{kittymux_layout.describe(current)}  ({'saved for this kitty' if saved else 'from your kitty.conf'})")
        print("presets: " + ", ".join(kittymux_layout.PRESETS))
        return 0
    if cmd == "default":
        if arg == "clear":
            kittymux_layout.clear_default(sdir)
            print("default cleared — new kitty windows follow your kitty.conf until you choose a layout")
        else:
            kittymux_layout.pin_default(sdir, current)
            print(f"pinned as the default for new kitty windows: {kittymux_layout.describe(current)}")
        return 0
    if cmd == "pick":
        return _layout_pick(sock, sdir, pid, current)
    try:
        new = kittymux_layout.apply_command(current, cmd, arg)
    except ValueError as e:
        print(f"kirx layout: {e}", file=sys.stderr)
        return 2
    return _apply_layout(sock, sdir, pid, new)


def _apply_layout(sock: str, sdir: str, pid: int, new) -> int:
    kittymux_layout.save(sdir, pid, new)
    rc, _ = _run(["kitty", "@", "--to", sock, "load-config"], 6)   # this instance only
    label = kittymux_layout.describe(new)
    if rc != 0:
        print(f"saved ({label}) but could not reload {sock} — reload it with ctrl+shift+alt+r", file=sys.stderr)
        return 1
    print(label)
    _notify(label)
    return 0


def _layout_pick(sock: str, sdir: str, pid: int, current) -> int:
    if not shutil.which("fzf"):
        print("fzf not found", file=sys.stderr)
        return 1
    here = kittymux_layout.describe(current)
    rows = [f"{name:<14}\t{desc}" for name, (lay, desc) in kittymux_layout.PRESETS.items()]
    colors = kittymux_theme.fzf_args(kittymux_theme.palette_from_kitty(sock))
    p = subprocess.run(
        ["fzf", "--ansi", "--layout=reverse", "--height=100%", "--border=rounded", "--margin=1,2",
         "--padding=1,2", "--delimiter=\t", "--with-nth=1,2", "--no-sort", "--cycle",
         "--prompt=  tab bar › ", f"--header=now: {here}", "--header-first",
         "--footer=enter: apply   esc: cancel", *colors],
        input="\n".join(rows), text=True, capture_output=True)
    if p.returncode != 0 or not p.stdout.strip():
        return 0
    name = p.stdout.split("\t", 1)[0].strip()
    return _apply_layout(sock, sdir, pid, kittymux_layout.apply_command(current, "preset", name))


def headers_cmd(argv: list[str]) -> int:
    """`headers [always|splits|never|cycle|show]`: pane headers (kitty's title bars, filled by kittymux_panetitle)."""
    cmd = (argv[0] if argv else "show").strip().lower()
    sdir = kittymux_layout.state_dir()
    if cmd == "show" and len(argv) <= 1:
        print(f"pane headers: {kittymux_layout.header_mode(sdir)}")
        return 0
    if len(argv) != 1 or cmd not in kittymux_layout.HEADER_MODES + ("cycle",):
        print("usage: kirx headers [always|splits|never|cycle|show]", file=sys.stderr)
        return 2
    mode = kittymux_layout.set_header_mode(cmd, sdir)
    print(f"{OK} pane headers: {mode}")
    print(c("2", f"  {_reloaded(_nudge_bars())}"))
    return 0
