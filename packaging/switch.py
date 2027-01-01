"""Prepare a versioned tree, then commit its links with the configuration."""
import os
from pathlib import Path
import re
import subprocess
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
from kirx_cli.setup import install, transaction
import kittymux_switches  # load before the extracted tree moves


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


def main(data, source):
    with transaction(data):
        current, previous = data / "current", data / "previous"
        old = target(current)
        # The predecessor belongs to its release. A single rename of current
        # selects both the program and its rollback target, even after SIGKILL.
        via = Path("current/.previous")
        if previous.is_symlink() and os.readlink(previous) == str(via):
            prior = version(previous) if previous.exists() else None
            if prior and previous.resolve() != data.resolve() / prior:
                raise SystemExit("Invalid previous release link")
        else:
            prior = target(previous)
        if source == "--rollback":
            if not prior:
                raise SystemExit("No previous release to restore.")
            name = prior
        else:
            tree = Path(source)
            name = version(tree)
            if not os.path.lexists(data / name):
                tree.rename(data / name)
            elif (data / name).is_symlink() or version(data / name) != name:
                raise SystemExit("Release directory already in use.")
        links = {}
        if old and (old != name or prior):
            links[data / name / ".previous"] = Path("..") / (old if old != name else prior)
            links[previous] = via
        links[current] = Path(name)
        install(current, "", data / name, links)
        print(f"kirX {name}")


if __name__ == "__main__":
    try:
        main(Path(sys.argv[1]), sys.argv[2])
    except (OSError, ValueError, subprocess.SubprocessError) as exc:
        raise SystemExit(f"kirX setup failed: {exc}") from None
