"""Serialize release changes. Point the stable path at a whole verified tree."""
import fcntl
import os
from pathlib import Path
import re
import subprocess
import sys
from tempfile import TemporaryDirectory


def version(path):
    name = (path / "RELEASE").read_text().strip()
    if not re.fullmatch(r"v\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?", name):
        raise SystemExit("Invalid release version")
    return name


def target(link):
    if not os.path.lexists(link):
        return None
    if not link.is_symlink() or os.readlink(link) != version(link):
        raise SystemExit(f"Unmanaged release path {link}")
    return os.readlink(link)


def swap(link, name):
    with TemporaryDirectory(dir=link.parent) as tmp:
        new = Path(tmp) / "link"
        new.symlink_to(name)
        new.replace(link)


def main(data, source):
    with (data / ".lock").open("a") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX)
        current, previous = data / "current", data / "previous"
        old, prior = target(current), target(previous)
        if source == "--rollback":
            if not prior:
                raise SystemExit("No previous release to restore.")
            name = prior
        else:
            tree = Path(source)
            name = version(tree)
            if not (data / name).exists():
                tree.rename(data / name)
            elif (data / name).is_symlink() or version(data / name) != name:
                raise SystemExit("Release directory already in use.")
        if old != name:
            swap(current, name)
        try:
            subprocess.run([current / "install.sh"], check=True)
            if old and old != name:
                swap(previous, old)
        except BaseException:
            if old:
                swap(current, old)
            else:
                current.unlink()
            raise
        print(f"kirX {name}")


if __name__ == "__main__":
    main(Path(sys.argv[1]), sys.argv[2])
