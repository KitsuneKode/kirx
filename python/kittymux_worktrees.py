"""One agent per branch, with a private opt-in list of ignored project files."""
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import stat
import subprocess
import sys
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


def _checked(repo, name, *, source=True, directory=False, missing_ok=False):
    if (not isinstance(name, str) or not name or len(name) > 1024 or not name.isprintable()
            or any(p in ("", ".", "..", ".git", ".worktrees") for p in name.split("/"))):
        raise ValueError("Choose a relative path inside the repository")
    path = Path(repo, name)
    if os.path.realpath(path) != str(path) or path.is_symlink():
        raise ValueError(f"Linked path: {name!r}")
    if source:
        try:
            path.lstat()
        except FileNotFoundError:
            if missing_ok:
                return None
            raise ValueError(f"Missing file: {name!r}") from None
    elif os.path.lexists(path):
        raise ValueError(f"Already present: {name!r}")
    # A directory ignored today can contain files added to the index earlier.
    rc, tracked, _ = fanout._git(["--literal-pathspecs", "ls-files", "-z", "--", name], repo)
    if rc or tracked or fanout._git(["check-ignore", "-q", "--", name + ("/" if directory or path.is_dir() else "")], repo)[0]:
        raise ValueError(f"Choose an ignored, untracked path: {name!r}")
    return path


def suggestions(repo):
    names = []
    for name in (".env", ".env.local", "node_modules", ".venv"):
        try:
            _check_tree(_checked(repo, name))
            names.append(name)
        except (OSError, ValueError):
            pass
    return names


def configure(state, repo, names):
    if not isinstance(names, list) or len(names) > 64:
        raise ValueError("Choose up to 64 paths")
    for name in names:
        _check_tree(_checked(repo, name))
    _write(_record(state, repo), dict(paths=list(dict.fromkeys(names))))


def selection(state, repo):
    path = _record(state, repo)
    if not path.exists():
        return []
    data = files.read_json(path, {}, limit=512*1024)
    paths = data.get("paths")
    if not isinstance(paths, list) or len(paths) > 64:
        raise ValueError("Check your worktree copy list")
    present = []
    for name in paths:
        if _checked(repo, name, missing_ok=True) is None:
            print(f"Skipping missing worktree file {name!r}", file=sys.stderr)
        else:
            present.append(name)
    return present


def _check_tree(root):
    """Only preserve links whose targets move together with this directory."""
    def visit(path):
        mode = path.lstat().st_mode
        if stat.S_ISDIR(mode):
            for child in path.iterdir():
                if child.name in (".git", ".worktrees"):
                    raise ValueError(f"Cannot copy nested repository {str(child)!r}")
                visit(child)
        elif stat.S_ISLNK(mode):
            target = path.readlink()
            try:
                resolved = path.resolve(strict=True)
            except (OSError, RuntimeError) as e:
                raise ValueError(f"Broken link {str(path)!r}") from e
            depth = len(path.parent.relative_to(root).parts)
            for part in target.parts:
                depth += -1 if part == ".." else 1
                if depth < 0:
                    break
            if depth < 0 or target.is_absolute() or not resolved.is_relative_to(root):
                raise ValueError(f"Link would leave the copied folder: {str(path)!r}")
        elif not stat.S_ISREG(mode):
            raise ValueError(f"Cannot copy special file {str(path)!r}")
    visit(root)


def _copy(repo, tree, name):
    src = _checked(repo, name)
    dst = _checked(tree, name, source=False, directory=src.is_dir())
    _check_tree(src)
    dst.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    subprocess.run(["cp", "--reflink=auto", "--preserve=mode", "-R", "-P", "-T", "-n", "--", src, dst],
                   check=True, stderr=subprocess.PIPE)
    _check_tree(dst)


def check_branch(branch):
    if (not isinstance(branch, str) or not branch.isprintable() or not branch or branch.startswith("-")
            or branch.startswith("@{-") or not fanout.valid_branch(branch, "/")):
        raise ValueError("Choose a valid Git branch name")


def _registration(path):
    try:
        info = Path(path, ".git").lstat()
    except FileNotFoundError:
        raise ValueError("Cannot find the worktree registration") from None
    if not stat.S_ISREG(info.st_mode):
        raise ValueError("Cannot verify the worktree registration")
    return [info.st_dev, info.st_ino, info.st_mtime_ns]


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
    recorded = False
    try:
        _write(_record(state, repo, branch), item)
        recorded = True
        for name in paths:
            _copy(repo, item["path"], name)
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError, RecursionError) as e:
        why = "Copy interrupted" if isinstance(e, KeyboardInterrupt) else f"Worktree preparation failed: {e}"
        try:
            remove(repo, item, rollback=base)
        except (ValueError, OSError) as kept:
            raise ValueError(f"{why}. Cleanup kept branch {branch} for inspection: {kept}") from e
        if recorded:
            forget(state, repo, branch)
        raise ValueError(f"{why}. Worktree and branch {branch} removed") from e
    return item


def lookup(state, repo, branch):
    check_branch(branch)
    item = files.read_json(_record(state, repo, branch), {})
    expected = os.path.join(repo, ".worktrees", branch.replace("/", "-"))
    if (item.get("branch") != branch or item.get("path") != expected or not isinstance(item.get("agent"), str)
            or not isinstance(item.get("base_ref"), str) or not re.fullmatch("[0-9a-f]{32}", str(item.get("token")))):
        raise ValueError("No matching kirX worktree here")
    return item


def _verify(item):
    if not os.path.lexists(item["path"]):
        raise ValueError(f'Worktree missing. Check branch {item["branch"]} before retrying')
    if item.get("registration") != _registration(item["path"]):
        raise ValueError("The worktree has been replaced")


def ignored(item):
    _verify(item)
    rc, listing, _ = fanout._git(["ls-files", "--others", "--ignored", "--exclude-standard", "-z"], item["path"])
    if rc:
        raise ValueError("Cannot list ignored files")
    return listing.count("\0"), listing.rstrip("\0").split("\0", 5)[:5] if listing else []


def remove(repo, item, *, rollback=None):
    branch, path = item["branch"], item["path"]
    check_branch(branch)
    if path != os.path.join(repo, ".worktrees", branch.replace("/", "-")):
        raise ValueError("Unexpected worktree path")
    _verify(item)
    tip = fanout.registered_tip(repo, branch, path)
    if not tip:
        raise ValueError("Missing worktree")
    fanout.check_contents(path)
    ref = "refs/heads/" + branch
    if rollback:
        if tip != rollback:
            raise ValueError("Branch changed during setup")
    else:
        rc, upstream, _ = fanout._git(["for-each-ref", "--format=%(upstream)", ref], repo)
        if rc:
            raise ValueError("Cannot check upstream")
        for target in {item["base_ref"], upstream or "HEAD"}:
            if not target or target.startswith("-") or target == ref or fanout._git(["merge-base", "--is-ancestor", tip, target], repo)[0]:
                raise ValueError("Branch has unmerged commits")
    _verify(item)
    rc, _, error = fanout._git(["worktree", "remove", path], repo)
    if rc:
        raise ValueError(error or "Cannot remove worktree")
    # Rollback can be ahead of local HEAD. Compare-and-delete only our exact starting tip.
    args = ["update-ref", "-d", ref, rollback] if rollback else ["branch", "-d", "--", branch]
    if fanout._git(args, repo)[0]:
        raise ValueError(f"Worktree removed, kept branch {branch}. Check its commits")


def forget(state, repo, branch):
    _record(state, repo, branch).unlink(missing_ok=True)
