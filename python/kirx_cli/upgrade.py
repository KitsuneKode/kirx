import os
import subprocess
import sys
import time

from . import HOME_DIR
from .common import BAD, OK, WARN, c
from .sockets import _run, _sockets


def upgrade(argv: list[str]) -> int:
    """After `git pull`: refresh symlinks (install.sh), then reload every running kitty TWICE.
    Kitty caches imported helper modules, and the tab bar reloads them on (re)load — the first
    reload pulls in new files, the second draws with them. Sessions and processes are untouched."""
    from pathlib import Path
    root = Path(HOME_DIR)
    if argv not in ([], ["--no-install"], ["--rollback"]):
        print("usage: kirx upgrade [--rollback | --no-install]", file=sys.stderr)
        return 2
    if (root / "RELEASE").is_file() and "--no-install" not in argv:
        if "--rollback" in argv:
            cmd = [sys.executable, "-I", root / "packaging/switch.py", root.parent, "--rollback"]
        else:
            cmd = ["bash", root / "get-kirx.sh"]
        return subprocess.run(cmd).returncode
    if "--rollback" in argv:
        print("Rollback is available only for downloaded releases.", file=sys.stderr)
        return 2
    if "--no-install" not in argv:
        print(c("1", "refreshing install…"))
        rc = subprocess.run([os.path.join(HOME_DIR, "install.sh")], stdout=subprocess.DEVNULL).returncode
        if rc != 0:
            print(f"{BAD} install.sh failed (rc={rc}) — run it by hand to see why", file=sys.stderr)
            return 1
        print(f"  {OK} symlinks and rendered keys up to date")
    socks = _sockets()
    if not socks:
        print(f"  {WARN} no running kitty found — restart kitty to pick up the update")
    for sock in socks:
        ok = all(_run(["kitty", "@", "--to", sock, "load-config"], 8)[0] == 0 for _ in range(2))
        print(f"  {OK if ok else WARN} reloaded {sock}" + ("" if ok else " (failed — reload it with ctrl+shift+alt+r)"))
        time.sleep(0.5)
    print()
    from .doctor import doctor
    return doctor()
