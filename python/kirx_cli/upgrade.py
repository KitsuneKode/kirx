import os
import subprocess
import sys
import time

from . import HOME_DIR
from .common import BAD, OK, WARN, c
from .sockets import _run, _sockets


def reveal_parked(socks=None) -> bool:
    """An older config may have no command or row to restore a hidden group."""
    from .sockets import _ls
    if socks is None:
        socks = _sockets()
    for sock in socks:
        data = _ls(sock, fresh=True)
        if not any(w.get("kirx_minimised") for osw in data or () for tab in osw["tabs"] for w in tab["windows"]):
            continue
        kit = os.path.join(HOME_DIR, "python", "float-kit.py")
        rc, reply = _run(["kitty", "@", "--to", sock, "kitten", kit, "reveal"], 8)
        if rc or reply.strip() != "revealed":
            print(f"{BAD} Unable to restore minimised panes. Restore them with ctrl+alt+shift+minus and retry.", file=sys.stderr)
            return False
    return True


def upgrade(argv: list[str]) -> int:
    """After `git pull`: refresh symlinks (install.sh), then reload every running kitty TWICE.
    Kitty caches imported helper modules, and the tab bar reloads them on (re)load — the first
    reload pulls in new files, the second draws with them. Sessions and processes are untouched."""
    socks = _sockets()
    if not reveal_parked(socks):
        return 1
    if "--no-install" not in argv:
        print(c("1", "refreshing install…"))
        rc = subprocess.run([os.path.join(HOME_DIR, "install.sh")], stdout=subprocess.DEVNULL).returncode
        if rc != 0:
            print(f"{BAD} install.sh failed (rc={rc}) — run it by hand to see why", file=sys.stderr)
            return 1
        print(f"  {OK} symlinks and rendered keys up to date")
    if not socks:
        print(f"  {WARN} no running kitty found — restart kitty to pick up the update")
    for sock in socks:
        ok = all(_run(["kitty", "@", "--to", sock, "load-config"], 8)[0] == 0 for _ in range(2))
        print(f"  {OK if ok else WARN} reloaded {sock}" + ("" if ok else " (failed — reload it with ctrl+shift+alt+r)"))
        time.sleep(0.5)
    print()
    from .doctor import doctor
    return doctor()
