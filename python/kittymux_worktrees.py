"""One agent per branch, with a private opt-in list of ignored project files."""
from collections import defaultdict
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


MAX_RECORD = 32 * 1024 * 1024


def _record(state, repo, branch=""):
    key = hashlib.sha256(os.fsencode(repo) + b"\0" + branch.encode()).hexdigest()
    return Path(state, "worktrees", key + ".json")


def _write(path, data):
    path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as tmp:
        try:
            json.dump(data, tmp, indent=2)
            if tmp.tell() > MAX_RECORD:
                raise ValueError("Too many files to record safely. Choose fewer paths")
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


def _copy(repo, tree, name, *, resume=False):
    src = _checked(repo, name)
    dst = Path(tree, name)
    if resume and dst.exists():  # Finish can fill gaps but must never follow a link or replace a file.
        _checked(tree, name)
        _check_tree(dst)
        if any(p.is_symlink() and not (src / p.relative_to(dst)).is_symlink() for p in dst.rglob("*")):
            raise ValueError(f"Unexpected link inside {name!r}")
    else:
        _checked(tree, name, source=False, directory=src.is_dir())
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


def _fingerprint(path):
    mode = path.lstat().st_mode
    if stat.S_ISLNK(mode):
        return "link:" + hashlib.sha256(os.fsencode(path.readlink())).hexdigest()
    if not stat.S_ISREG(mode):
        raise ValueError(f"Unexpected file {str(path)!r}")
    digest = hashlib.sha256(str(mode).encode())
    with path.open("rb") as stream:
        for chunk in iter(lambda: stream.read(1024 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest(repo, paths):
    copies = {}
    for name in paths:
        src = _checked(repo, name)
        _check_tree(src)
        for path in src.rglob("*") if src.is_dir() else [src]:
            if path.is_symlink() or not path.is_dir():
                copies[str(path.relative_to(repo))] = _fingerprint(path)
    return copies


def _unfinished(branch):
    return f"Worktree {branch} is unfinished. Use kirx worktree finish {branch} or kirx worktree remove {branch}"


def create(state, repo, branch, agent, base_ref="HEAD"):
    check_branch(branch)
    if not Path(repo, ".git").is_dir() or fanout._git(["rev-parse", "--show-superproject-working-tree"], repo)[1]:
        raise ValueError("Cannot create worktrees inside a submodule or linked checkout")
    record = _record(state, repo, branch)
    if record.exists() and lookup(state, repo, branch).get("preparing"):
        raise ValueError(_unfinished(branch))
    base = fanout.resolve_base(repo, base_ref)
    if not base:
        raise ValueError("Cannot find the base commit")
    paths = selection(state, repo)
    copies = _manifest(repo, paths)

    def prepare(item):
        path = Path(item["path"])
        path.mkdir(parents=True)
        item.update(token=secrets.token_hex(16), paths=paths, base=base, preparing=True,
                    directory=path.stat().st_ino, copies=copies)
        try:
            _write(record, item)
        except BaseException:
            path.rmdir()
            raise

    try:
        made, error = fanout.create(repo, branch, base, [agent], base_ref=base_ref, single=True, before_add=prepare)
    except KeyboardInterrupt:
        raise ValueError(_unfinished(branch)) from None
    if error:
        if record.exists() and lookup(state, repo, branch).get("preparing"):
            raise ValueError(_unfinished(branch))
        raise ValueError(error.replace("pick another --name", "choose another branch"))
    item = made[0]
    try:
        item["registration"] = _registration(item["path"])
        _write(record, item)
        return _complete(record, repo, item)
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError, RecursionError) as e:
        why = "Copy interrupted" if isinstance(e, KeyboardInterrupt) else f"Worktree preparation failed: {e}"
        try:
            remove(repo, item, rollback=base)
        except (ValueError, OSError) as kept:
            raise ValueError(f"{why}. Cleanup kept branch {branch} for inspection: {kept}") from e
        forget(state, repo, branch)
        raise ValueError(f"{why}. Worktree and branch {branch} removed") from e


def _complete(record, repo, item, **options):
    for name in item["paths"]:
        _copy(repo, item["path"], name, **options)
    item["preparing"] = False
    _write(record, item)
    return item


def finish(state, repo, item):
    _verify(item)
    if not item.get("preparing") or fanout.registered_tip(repo, item["branch"], item["path"]) != item.get("base"):
        raise ValueError("No unchanged, unfinished checkout to finish")
    fanout.check_contents(item["path"])
    if _manifest(repo, item["paths"]) != item["copies"] or _inventory(item)[1]:
        raise ValueError("Copy inputs or checkout files changed. Review them before removing the worktree")
    item["registration"] = _registration(item["path"])
    return _complete(_record(state, repo, item["branch"]), repo, item, resume=True)


def lookup(state, repo, branch):
    check_branch(branch)
    item = files.read_json(_record(state, repo, branch), {}, limit=MAX_RECORD)
    expected = os.path.join(repo, ".worktrees", branch.replace("/", "-"))
    if (item.get("branch") != branch or item.get("path") != expected or not isinstance(item.get("agent"), str)
            or not isinstance(item.get("base_ref"), str) or not re.fullmatch("[0-9a-f]{32}", str(item.get("token")))):
        raise ValueError("No matching kirX worktree here")
    return item


def _verify(item):
    if not os.path.lexists(item["path"]):
        raise ValueError(f'Worktree missing. Check branch {item["branch"]} before retrying')
    if item.get("preparing") and not item.get("registration") and item.get("directory") == os.stat(item["path"]).st_ino:
        return
    if item.get("registration") != _registration(item["path"]):
        raise ValueError("The worktree has been replaced")


_REBUILDABLE = ("node_modules", "target", ".venv", "__pycache__", "dist")


def _inventory(item):
    rc, listing, _ = fanout._git(["ls-files", "--others", "--ignored", "--exclude-standard", "-z"], item["path"])
    if rc:
        raise ValueError("Cannot list ignored files")
    groups, protected = defaultdict(list), {}
    copies = item.get("copies", {})
    for name in filter(None, listing.split("\0")):
        top = name.split("/")[0]
        if name in copies or top not in _REBUILDABLE:
            fingerprint = _fingerprint(Path(item["path"], name))
            if copies.get(name) == fingerprint:
                continue
            if top not in _REBUILDABLE:
                protected[name] = fingerprint
        groups[top].append(name)
    return groups, protected


def ignored(item):
    _verify(item)
    groups, protected = _inventory(item)
    rows = []
    for top, names in groups.items():
        label = top if names == [top] else f"{top}/ ({len(names)})"
        rows.append(ascii(label)[1:-1] + (" [keep]" if any(n in protected for n in names) else ""))
    return sum(map(len, groups.values())), rows


def _check(repo, item, discard):
    path = item["path"]
    tip = fanout.registered_tip(repo, item["branch"], path)
    if not tip:
        raise ValueError("Missing worktree")
    fanout.check_contents(path)
    _, protected = _inventory(item)
    if protected and not discard:
        examples = ", ".join(ascii(n) for n in list(protected)[:5])
        raise ValueError(f"Keeping {examples}. Add --discard-ignored to --yes only after review")
    return tip, protected


def remove(repo, item, *, rollback=None, discard=False):
    branch, path = item["branch"], item["path"]
    check_branch(branch)
    if path != os.path.join(repo, ".worktrees", branch.replace("/", "-")):
        raise ValueError("Unexpected worktree path")
    _verify(item)
    tip, approved = _check(repo, item, discard)
    ref = "refs/heads/" + branch
    if rollback and tip != rollback:
        raise ValueError("Branch changed during setup")
    if tip != item.get("base"):
        rc, upstream, _ = fanout._git(["for-each-ref", "--format=%(upstream)", ref], repo)
        if rc:
            raise ValueError("Cannot check upstream")
        for target in {item["base_ref"], upstream or "HEAD"}:
            if not target or target.startswith("-") or target == ref or fanout._git(["merge-base", "--is-ancestor", tip, target], repo)[0]:
                raise ValueError("Branch has unmerged commits")
    _verify(item)
    moved = os.path.join(repo, ".worktrees", ".removing-" + secrets.token_hex(12))
    pointer = Path(path, ".git").stat()
    rc, _, error = fanout._git(["worktree", "move", path, moved], repo)
    if rc:
        raise ValueError(error or "Cannot set aside worktree")
    try:
        if _check(repo, dict(item, path=moved), discard) != (tip, approved):
            raise ValueError("Checkout changed during removal")
        rc, _, error = fanout._git(["worktree", "remove", moved], repo)
        if rc:
            raise ValueError(error or "Cannot remove worktree")
    except BaseException:
        if os.path.lexists(path) or fanout._git(["worktree", "move", moved, path], repo)[0]:
            raise ValueError(f"Could not restore the checkout. Inspect {moved}")
        # Git rewrites the pointer during a move. Restore the original registration timestamp.
        os.utime(Path(path, ".git"), ns=(pointer.st_atime_ns, pointer.st_mtime_ns), follow_symlinks=False)
        raise
    if fanout._git(["update-ref", "-d", ref, tip], repo)[0]:
        raise ValueError(f"Worktree removed, kept branch {branch}. Check its commits")


def forget(state, repo, branch):
    _record(state, repo, branch).unlink(missing_ok=True)
