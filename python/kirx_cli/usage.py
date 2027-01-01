import os
import subprocess
import sys

import kittymux_layout

from . import HOME_DIR
from .common import c
from .modal import _modal_launch
from .sockets import _own_kitty_socket


def usage_cmd(argv: list[str]) -> int:
    """`kirx usage`: the Usage page over this pane. Outside kitty it prints the same rows; `--window` prints them in a window of their own."""
    if any(a not in ("--window", "--print") for a in argv):
        print("usage: kirx usage [--window]", file=sys.stderr)
        return 2
    if "--window" in argv:
        env = {k: v for k, v in os.environ.items() if k not in ("KITTY_PID", "KITTY_WINDOW_ID", "KITTY_LISTEN_ON", "KITTYMUX_TARGET")}
        try:
            subprocess.Popen(["kitty", "--class", "kittymux-usage", "--title", "Usage", "-o", "tab_bar_min_tabs=9999", "-o", "initial_window_width=64c",
                              "-o", "initial_window_height=24c", "--hold", os.path.join(HOME_DIR, "bin", "kittymux"), "usage", "--print"], env=dict(env, KITTYMUX_AUTOSAVE="0"),
                             start_new_session=True, stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            return 0
        except OSError:
            print("kirx usage: could not open kitty", file=sys.stderr)
            return 1
    sock, win = None if argv else _own_kitty_socket(), os.environ.get("KITTY_WINDOW_ID", "")
    if sock and win.isdigit():
        return _modal_launch(sock, "usage", int(win))
    import kittymux_files
    import kittymux_pages
    import kittymux_usagebridge
    sdir = kittymux_layout.state_dir()
    subprocess.run(["python3", os.path.join(HOME_DIR, "python", "kittymux_usagecollect.py"), "--collect-only"], check=False, stdin=subprocess.DEVNULL)
    group = None
    for it in kittymux_pages.usage(kittymux_usagebridge.shared(sdir, kittymux_files.read_json(os.path.join(sdir, "agent-usage.json"), {}))):
        if it["group"] != group:
            group = it["group"]
            print(("" if group is None else "\n") + c("1", group))
        print(f"  {it['title']:<24} {it['right']:>12}  {c('2', it['detail'])}")
    if group is None:
        print(kittymux_pages.PAGES["usage"].empty)
    return 0
