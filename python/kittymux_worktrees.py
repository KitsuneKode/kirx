"""One agent per branch, with a private opt-in list of ignored project files."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import tempfile

import kittymux_fanout as fanout
import kittymux_files as files


def _record(state, repo, branch=""):
    key = hashlib.sha256(os.fsencode(repo) + b"\0" + branch.encode()).hexdigest()
    return Path(state, "worktrees", key + ".json")


def _write(path, data):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            json.dump(data, tmp, indent=2)
            tmp.flush()
            os.replace(tmp.name, path)
        finally:
            Path(tmp.name).unlink(missing_ok=True)


def _checked(repo, name, *, source=True, directory=False):
    if (not isinstance(name, str) or not name or len(name) > 1024 or not name.isprintable()
            or any(p in ("", ".", "..", ".git", ".worktrees") for p in name.split("/"))):
        raise ValueError("Choose a relative path inside the repository")
    path = Path(repo, name)
    if os.path.realpath(path) != str(path) or (source and not path.exists()) or (not source and os.path.lexists(path)):
        raise ValueError("Missing, linked or already present path")
    # A directory ignored today can contain files added to the index earlier.
    rc, tracked, _ = fanout._git(["--literal-pathspecs", "ls-files", "-z", "--", name], repo)
    if rc or tracked or fanout._git(["check-ignore", "-q", "--", name + ("/" if directory or path.is_dir() else "")], repo)[0]:
        raise ValueError("Only ignored, untracked files and directories can be copied")
    return path


def suggestions(repo):
    names = []
    for name in (".env", ".env.local", "node_modules", ".venv"):
        try:
            _checked(repo, name)
            names.append(name)
        except ValueError:
            pass
    return names


def configure(state, repo, names):
    if not isinstance(names, list) or len(names) > 64:
        raise ValueError("Choose up to 64 paths")
    for name in names:
        _checked(repo, name)
    _write(_record(state, repo), dict(paths=list(dict.fromkeys(names))))


def selection(state, repo):
    path = _record(state, repo)
    if not path.exists():
        return []
    data = files.read_json(path, {}, limit=512*1024)
    paths = data.get("paths")
    if not isinstance(paths, list) or len(paths) > 64:
        raise ValueError("Check your worktree copy list")
    for name in paths:
        _checked(repo, name)
    return paths


def _check_tree(path):
    mode = path.lstat().st_mode
    if stat.S_ISDIR(mode):
        for child in path.iterdir():
            if child.name in (".git", ".worktrees"):
                raise ValueError("Cannot copy nested repositories")
            _check_tree(child)
    elif not stat.S_ISREG(mode):
        raise ValueError("Choose regular files and directories without symlinks")


def _copy(repo, tree, name):
    src = _checked(repo, name)
    dst = _checked(tree, name, source=False, directory=src.is_dir())
    _check_tree(src)
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    # Do not follow destination links or merge into a checked-out directory.
    subprocess.run(["cp", "--reflink=auto", "--preserve=mode", "-R", "-P", "-T", "-n", "--", src, dst],
                   check=True, stderr=subprocess.PIPE)
    _check_tree(dst)


def check_branch(branch):
    if not isinstance(branch, str) or not re.fullmatch("[a-zA-Z0-9][a-zA-Z0-9._/-]{0,100}", branch):
        raise ValueError("Use a short branch name with letters, digits, slash, dot, dash or underscore")


def _registration(path):
    # Git recreates the .git pointer even if a replacement reuses the branch and folder.
    info = Path(path, ".git").lstat()
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Cannot verify the worktree registration")
    return [info.st_dev, info.st_ino, info.st_ctime_ns]


def create(state, repo, branch, agent, base_ref="HEAD"):
    check_branch(branch)
    base = fanout.resolve_base(repo, base_ref)
    if not base:
        raise ValueError("Cannot find the base commit")
    paths = selection(state, repo)
    made, error = fanout.create(repo, branch, base, [agent], base_ref=base_ref, single=True)
    if error:
        raise ValueError(error)
    item = dict(made[0], token=secrets.token_hex(16), paths=paths, registration=_registration(made[0]["path"]))
    try:
        for name in paths:
            _copy(repo, item["path"], name)
        _write(_record(state, repo, branch), item)
    except (OSError, ValueError, subprocess.SubprocessError, RecursionError) as e:
        # Only remove our own still-clean, registered worktree. Never force cleanup.
        remove(repo, item)
        raise ValueError("Could not copy the selected files or record the worktree") from e
    return item


def lookup(state, repo, branch):
    check_branch(branch)
    item = files.read_json(_record(state, repo, branch), {})
    expected = os.path.join(repo, ".worktrees", branch.replace("/", "-"))
    if (item.get("branch") != branch or item.get("path") != expected or not isinstance(item.get("agent"), str)
            or not isinstance(item.get("base_ref"), str) or not re.fullmatch("[0-9a-f]{32}", str(item.get("token")))):
        raise ValueError("No matching kirX worktree here")
    return item


def remove(repo, item):
    check_branch(item["branch"])
    if item.get("registration") != _registration(item["path"]):
        raise ValueError("The worktree has been replaced")
    error = fanout._remove_one(repo, item, False, item["branch"], single=True)
    if error:
        raise ValueError(error.split(" (merge first")[0])


def forget(state, repo, branch):
    _record(state, repo, branch).unlink(missing_ok=True)
