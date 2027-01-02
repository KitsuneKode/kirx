"""Prepare a versioned tree, then commit its links with the configuration."""
import ctypes
import os
import stat
from pathlib import Path
import re
import subprocess
import sys
import tempfile

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from kirx_cli.setup import install, transaction
import kittymux_switches  # load before the extracted tree moves


TAG = re.compile(r"v\d+\.\d+\.\d+(?:-[A-Za-z0-9.-]+)?")


def version(path):
    name = (path / "RELEASE").read_text().strip()
    if not TAG.fullmatch(name):
        raise SystemExit("Invalid release version")
    return name


def target(link):
    if not os.path.lexists(link):
        return None
    name = os.readlink(link) if link.is_symlink() else ""
    if not TAG.fullmatch(name) or (link.parent / name).is_symlink():
        raise SystemExit(f"Unmanaged release path {link}")
    if not link.exists():
        return None
    if not link.is_dir():
        raise SystemExit(f"Unmanaged release path {link}")
    return name


def payload(root):
    # Compare shipped bytes and permissions, excluding local render output.
    from kirx_cli.install_tx import fingerprint
    local = {".previous", "kittymux-keys.conf", "kittymux-leader.conf", "open-actions.conf"}
    result = {}
    for path in root.rglob("*"):
        rel = path.relative_to(root)
        if str(rel) in local or "__pycache__" in rel.parts:
            continue
        mode = path.lstat().st_mode
        result[rel] = (mode, fingerprint(path) if stat.S_ISREG(mode) else None)
    return result


def sync(path):
    fd = os.open(path, os.O_RDONLY)
    try:
        os.fsync(fd)
    finally:
        os.close(fd)


def publish(tree, dest):
    # Keep current usable throughout a repair, including during cleanup.
    for folder, _, files in os.walk(tree, topdown=False):
        for name in files:
            path = Path(folder) / name
            if not path.is_symlink():
                sync(path)
        sync(folder)
    if dest.exists():
        # Exchange outside the download trap so it cannot delete user additions.
        backup = Path(tempfile.mkdtemp(prefix=f"{dest.name}.bak.", dir=dest.parent))
        tree.rename(backup)
        sync(dest.parent)
        exchange = ctypes.CDLL(None, use_errno=True).renameat2
        if exchange(-100, os.fsencode(backup), -100, os.fsencode(dest), 2):  # AT_FDCWD, RENAME_EXCHANGE
            raise OSError(ctypes.get_errno(), "Cannot atomically exchange release folders")
        print(f"Saved previous release folder at {backup}", flush=True)
    else:
        tree.rename(dest)
    sync(dest.parent)


def main(data, source):
    with transaction(data):
        current, previous = data / "current", data / "previous"
        old = target(current)
        # The predecessor belongs to its release. A single rename of current
        # selects both the program and its rollback target, even after SIGKILL.
        via = Path("current/.previous")
        if previous.is_symlink() and os.readlink(previous) == str(via):
            prior = previous.resolve().name if previous.exists() else None
            if prior and (not TAG.fullmatch(prior) or previous.resolve() != data.resolve() / prior or not previous.is_dir()):
                raise SystemExit("Invalid previous release link")
        else:
            prior = target(previous)
        stage = None
        if source == "--rollback":
            if not prior:
                raise SystemExit("No previous release to restore.")
            name = prior
        else:
            tree = Path(source)
            name = version(tree)
            dest = data / name
            if dest.is_symlink() or (dest.exists() and not dest.is_dir()):
                raise SystemExit("Release directory already in use.")
            if tree != dest:
                try:
                    installed = payload(dest)
                except OSError:  # unreadable shipped files also need repair
                    installed = None
                if payload(tree) != installed:
                    stage = tree
        folder = stage or data / name
        links = {}
        if old and (old != name or prior):
            links[folder / ".previous"] = Path("..") / (old if old != name else prior)
            links[previous] = via
        links[current] = Path(name)
        install(current, "", folder, links, (lambda: publish(stage, data / name)) if stage else None)
        print(f"kirX {name}")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"kirX setup failed: {exc}") from None
