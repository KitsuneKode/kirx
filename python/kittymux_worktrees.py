"""One agent per branch, with a private opt-in list of ignored project files."""
from collections import defaultdict
from contextlib import contextmanager
import fcntl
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
            tmp.write(json.dumps(data, separators=(",", ":")))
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


def _check_tree(root, copies=None, prefix=""):
    """Only preserve links whose targets move together with this directory."""
    def visit(path, name, mode):
        if stat.S_ISDIR(mode):
            with os.scandir(path) as children:
                for child in children:
                    if child.name in (".git", ".worktrees"):
                        raise ValueError(f"Cannot copy nested repository {child.path!r}")
                    if child.is_file(follow_symlinks=False) and copies is None:
                        continue
                    visit(child.path, name + "/" + child.name, child.stat(follow_symlinks=False).st_mode)
            return
        if stat.S_ISLNK(mode):
            path = Path(path)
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
        if copies is not None:
            copies[name] = _digest(path, mode)
    visit(root, prefix, root.lstat().st_mode)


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


def _digest(path, mode):
    if stat.S_ISLNK(mode):
        return "link:" + hashlib.sha256(os.fsencode(os.readlink(path))).hexdigest()
    if not stat.S_ISREG(mode):
        raise ValueError(f"Unexpected file {str(path)!r}")
    digest = hashlib.sha256(str(mode).encode())
    with open(path, "rb") as stream:
        for chunk in iter(lambda: stream.read(128 * 1024), b""):
            digest.update(chunk)
    return digest.hexdigest()


def _manifest(repo, paths):
    copies = {}
    for name in paths:
        _check_tree(_checked(repo, name), copies, name)
    return copies


class _Worktree(dict):
    """Only the JSON fields survive a restart. Never trust a record to name its own state file."""
    def __init__(self, record, data):
        super().__init__(data)
        self.record = record
        self.verified = {}


@contextmanager
def _exclusive(record):
    record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with record.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("A worktree operation is already in progress. Try again shortly") from None
        yield


def _unfinished(branch):
    return f"Worktree {branch} is unfinished. Use kirx worktree finish {branch} or kirx worktree remove {branch}"


def create(state, repo, branch, agent, base_ref="HEAD"):
    check_branch(branch)
    record = _record(state, repo, branch)
    with _exclusive(record):
        return _create(state, repo, branch, agent, base_ref, record)


def _create(state, repo, branch, agent, base_ref, record):
    if fanout._git(["rev-parse", "--show-superproject-working-tree"], repo)[1]:
        raise ValueError("Cannot create worktrees inside a submodule")
    if not Path(repo, ".git").is_dir():
        raise ValueError("Use a main checkout with a .git folder. Bare repositories and a separate Git directory are unsupported")
    if record.exists():
        old = lookup(state, repo, branch)
        if old.get("moved"):
            raise ValueError(_pending(old))
        if old.get("preparing"):
            raise ValueError(_unfinished(branch))
    base = fanout.resolve_base(repo, base_ref)
    if not base:
        raise ValueError("Cannot find the base commit")
    paths = selection(state, repo)
    copies = _manifest(repo, paths)
    item = None

    def prepare(plan):
        nonlocal item
        path = Path(plan["path"])
        try:
            path.mkdir(parents=True)
        except FileExistsError:
            raise ValueError(f"{path} already exists. Choose another branch") from None
        item = _Worktree(record, plan)
        item.update(token=secrets.token_hex(16), paths=paths, base=base, preparing=True,
                    directory=path.stat().st_ino, copies=copies)
        try:
            _write(record, item)
        except BaseException:
            path.rmdir()
            raise

    try:
        _, error = fanout.create(repo, branch, base, [agent], base_ref=base_ref, single=True, before_add=prepare)
    except KeyboardInterrupt:
        raise ValueError(_unfinished(branch)) from None
    if error:
        if item and not _cancel_empty(repo, item):
            raise ValueError(f"{error}. {_unfinished(branch)}")
        raise ValueError(error.replace("pick another --name", "choose another branch"))
    try:
        item["registration"] = _registration(item["path"])
        _write(record, item)
        return _complete(item, repo)
    except (KeyboardInterrupt, OSError, ValueError, subprocess.SubprocessError, RecursionError) as e:
        why = "Copy interrupted" if isinstance(e, KeyboardInterrupt) else f"Worktree preparation failed: {e}"
        try:
            _remove(repo, item, rollback=base)
        except (ValueError, OSError) as kept:
            raise ValueError(f"{why}. Cleanup kept branch {branch} for inspection: {kept}") from e
        raise ValueError(f"{why}. Worktree and branch {branch} removed") from e


def _cancel_empty(repo, item):
    path = Path(item["path"])
    if any(row[0] == "worktree " + str(path) for row in fanout.registrations(repo)):
        return False
    branch = item["branch"]
    rc, _, err = fanout._git(["rev-parse", "--verify", "-q", "refs/heads/" + branch], repo)
    if rc not in (0, 1):
        raise ValueError(err or "Cannot check the branch")
    if os.path.lexists(path):
        if path.lstat().st_ino != item["directory"] or path.is_symlink() or any(path.iterdir()):
            return False
        path.rmdir()
    item.record.unlink(missing_ok=True)
    if rc == 0:
        raise ValueError(f"No registered checkout. Cleaned the empty reservation and kept branch {branch}")
    return True


def _complete(item, repo, **options):
    for name in item["paths"]:
        _copy(repo, item["path"], name, **options)
    if options.get("resume") and _manifest(item["path"], item["paths"]) != item["copies"]:
        raise ValueError("Copied files differ from the manifest. Save any edits and retry finish")
    item["preparing"] = False
    _write(item.record, item)
    return item


def _git(cwd, *args):
    rc, out, err = fanout._git(list(args), cwd)
    if rc:
        raise ValueError(err or "Git could not complete the operation")
    return out


def _resume_checkout(repo, item):
    """A killed add leaves Git's initializing lock and may leave no index."""
    path, branch, base = item["path"], item["branch"], item["base"]
    entry = next((r for r in fanout.registrations(repo) if r[0] == "worktree " + path), None)
    if not entry:
        if any(Path(path).iterdir()):
            raise ValueError(f"Files appeared in {path}. Move them to safety before retrying")
        _git(repo, "worktree", "add", "-q", "-b", branch, path, base)
    if fanout.registered_tip(repo, branch, path) != base:
        raise ValueError("The unfinished branch has changed")
    if entry and "locked initializing" in entry:
        _idle(path)
        admin = Path(_git(path, "rev-parse", "--absolute-git-dir"))
        if not (admin / "index").exists():
            lock = admin / "index.lock"
            if lock.exists() and lock.lstat().st_size == 0:
                lock.unlink()
            _git(path, "read-tree", "HEAD")
        # Feed only missing names, never --force. Git may otherwise replace
        # a linked parent while writing a missing descendant.
        missing = _git(path, "ls-files", "--deleted", "-z")
        for name in filter(None, missing.split("\0")):
            parent = os.path.dirname(os.path.join(path, name))
            if os.path.realpath(parent) != parent:
                raise ValueError(f"Linked folder in {path}")
        if missing:
            rc, _, err = fanout._git(["checkout-index", "--stdin", "-z"], path, 60, os.fsencode(missing))
            if rc:
                raise ValueError(err or f"Could not restore missing files at {path}")
        _git(repo, "worktree", "unlock", path)
    item["registration"] = _registration(path)
    _write(item.record, item)


def finish(state, repo, item):
    with _exclusive(item.record):
        if item.get("moved"):
            raise ValueError(_pending(item))
        _verify(item)
        if not item.get("preparing"):
            raise ValueError("No unchanged, unfinished checkout to finish")
        if not item.get("registration"):
            _resume_checkout(repo, item)
        if fanout.registered_tip(repo, item["branch"], item["path"]) != item["base"]:
            raise ValueError("The unfinished branch has changed")
        fanout.check_contents(item["path"])
        if _manifest(repo, item["paths"]) != item["copies"] or _inventory(item)[1]:
            raise ValueError("Copy inputs or checkout files changed. Review them before removing the worktree")
        return _complete(item, repo, resume=True)


def lookup(state, repo, branch):
    check_branch(branch)
    record = _record(state, repo, branch)
    if not record.exists():
        raise ValueError("No matching kirX worktree here")
    item = files.read_json(record, {}, limit=MAX_RECORD)
    expected = os.path.join(repo, ".worktrees", branch.replace("/", "-"))
    moved = item.get("moved")
    if (item.get("branch") != branch or item.get("path") != expected or not isinstance(item.get("agent"), str)
            or not isinstance(item.get("base_ref"), str) or not re.fullmatch("[0-9a-f]{32}", str(item.get("token")))
            or not re.fullmatch("[0-9a-f]{40}", str(item.get("base")))
            or not isinstance(item.get("paths"), list) or not isinstance(item.get("copies"), dict)
            or not all(isinstance(name, str) for name in item["paths"])
            or not isinstance(item.get("directory"), int) or type(item.get("preparing")) is not bool
            or (("registration" in item or not item["preparing"]) and
                (not isinstance(item.get("registration"), list) or len(item["registration"]) != 3
                 or not all(type(n) is int for n in item["registration"])))
            or ("moved" in item and (not re.fullmatch(re.escape(os.path.dirname(expected)) + r"/\.removing-[0-9a-f]{24}", str(moved))
                                     or not re.fullmatch("[0-9a-f]{40}", str(item.get("tip")))))):
        raise ValueError(f"Worktree record corrupt. Check git worktree list, then move {record} aside and retry")
    return _Worktree(record, item)


def location(item):
    moved = item.get("moved")
    return moved if moved and os.path.lexists(moved) else item["path"]


def _pending(item):
    path = location(item)
    where = f"Removal pending at {path}" if os.path.lexists(path) else "Worktree already removed"
    return f"{where}. Retry kirx worktree remove {item['branch']}"


def _verify(item):
    path = location(item)
    if not os.path.lexists(path):
        if item.get("moved"):
            return
        raise ValueError(f"Worktree missing at {path}. Check branch {item['branch']} before retrying")
    if os.path.realpath(path) != path or item["directory"] != os.stat(path).st_ino:
        raise ValueError(f"The worktree has been replaced at {path}")
    if item.get("preparing") and not item.get("registration"):
        return
    # A move rewrites the .git pointer in place. Check its inode and Git's
    # two-way registration while a move is pending, otherwise also its mtime.
    count = 2 if item.get("moved") else 3
    if item.get("registration", [])[:count] != _registration(path)[:count]:
        raise ValueError(f"The worktree has been replaced at {path}")


def _rebuildable(path, top):
    markers = {
        "node_modules": ("package.json",), "dist": ("package.json",),
        "target": ("Cargo.toml",), ".venv": ("pyproject.toml", "requirements.txt"),
        "__pycache__": ("pyproject.toml", "requirements.txt", "setup.py"),
    }
    return (top in markers and not (path / top).is_symlink() and (path / top).is_dir()
            and any((path / name).is_file() and not (path / name).is_symlink() for name in markers[top]))


def _fingerprint(path):
    info = path.lstat()
    if not (stat.S_ISREG(info.st_mode) or stat.S_ISLNK(info.st_mode)):
        raise ValueError(f"Unexpected file {str(path)!r}")
    return info.st_dev, info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns, info.st_mode


def _inventory(item):
    path = Path(location(item))
    listing = _git(str(path), "ls-files", "--others", "--ignored", "--exclude-standard", "-z")
    groups, protected, outputs = defaultdict(list), {}, {}
    for name in filter(None, listing.split("\0")):
        top = name.partition("/")[0]
        file = path / name
        stamp = _fingerprint(file)
        if name in item["copies"]:
            # Reuse a content check only within this invocation, including across
            # the rename. ctime catches same-size edits with a restored mtime.
            if item.verified.get(name) == stamp:
                continue
            if _digest(file, stamp[-1]) == item["copies"][name]:
                item.verified[name] = stamp
                continue
        if top not in outputs:
            outputs[top] = _rebuildable(path, top)
        blocked = item["preparing"] or name in item["copies"] or not outputs[top]
        if blocked:
            protected[name] = stamp
        groups[top, blocked].append(name)
    return groups, protected


def ignored(item):
    _verify(item)
    path = location(item)
    if not os.path.lexists(path) or (item.get("preparing") and not os.path.lexists(os.path.join(path, ".git"))):
        return 0, []
    groups, _ = _inventory(item)
    rows = []
    for (top, blocked), names in groups.items():
        label = top if names == [top] else f"{top}/ ({len(names)})"
        rows.append(ascii(label)[1:-1] + (" [blocks removal]" if blocked else " [will be deleted]"))
    return sum(map(len, groups.values())), rows


def _idle(path):
    """A rename doesn't dislodge cwd, open directories or writable files."""
    for pid in os.listdir("/proc"):
        if not pid.isdecimal():
            continue
        proc = "/proc/" + pid
        try:
            if os.stat(proc).st_uid != os.getuid():
                continue
            for link in ["cwd", *("fd/" + fd for fd in os.listdir(proc + "/fd"))]:
                try:
                    target = os.readlink(proc + "/" + link)
                except OSError:
                    continue
                if target == path or target.startswith(path + "/"):
                    name = files.read_text(proc + "/comm", 256) or "unknown"
                    raise ValueError(f"Close process {ascii(name.strip())} (PID {pid}) using {path} before removal")
        except OSError:
            continue


def _check(repo, item, discard):
    _verify(item)
    path = location(item)
    tip = fanout.registered_tip(repo, item["branch"], path)
    if not tip:
        raise ValueError(f"Missing worktree at {path}")
    fanout.check_contents(path)
    _, protected = _inventory(item)
    if protected and not discard:
        examples = ", ".join(ascii(n) for n in list(protected)[:5])
        raise ValueError(f"Keeping {examples}. Add --discard-ignored to --yes only after review")
    return tip, protected


def _anchor(repo, branch, tip):
    ref = "refs/heads/" + branch
    listing = _git(repo, "for-each-ref", "--contains", tip, "--format=%(refname) %(objectname) %(symref)",
                   "refs/heads", "refs/remotes", "refs/tags")
    for row in listing.splitlines():
        fields = row.split()
        if len(fields) == 2 and fields[0] != ref:
            return fields
    raise ValueError(f"Unmerged commits: kept branch {branch}. Merge it or save its tip on another branch or tag")


def _drop_branch(repo, item):
    branch, tip = item["branch"], item["tip"]
    ref = "refs/heads/" + branch
    for row in fanout.registrations(repo):
        if "branch " + ref in row or row[0] in ("worktree " + item["path"], "worktree " + item["moved"]):
            raise ValueError(f"Kept branch {branch}. Check {row[0]}")
    rc, current, err = fanout._git(["rev-parse", "--verify", "-q", ref], repo)
    if rc != 1:
        if rc or current != tip:
            raise ValueError(err or f"Worktree removed, kept branch {branch}. Check its commits")
        # Lock the surviving ref in the same transaction as the compare-and-delete.
        other, oid = _anchor(repo, branch, tip)
        transaction = os.fsencode(f"verify {other}\0{oid}\0delete {ref}\0{tip}\0")
        if fanout._git(["update-ref", "--no-deref", "--stdin", "-z"], repo, 60, transaction)[0]:
            raise ValueError(f"Worktree removed, kept branch {branch}. Check its commits")
    if fanout._git(["config", "--local", "--get-regexp", r"^branch\." + re.escape(branch) + r"\.[^.]+$"], repo)[0] == 0:
        _git(repo, "config", "--local", "--remove-section", "branch." + branch)
    item.record.unlink(missing_ok=True)


def remove(repo, item, *, discard=False, close=None):
    with _exclusive(item.record):
        return _remove(repo, item, discard=discard, close=close)


def _remove(repo, item, *, rollback=None, discard=False, close=None):
    branch, path = item["branch"], item["path"]
    check_branch(branch)
    if path != os.path.join(repo, ".worktrees", branch.replace("/", "-")):
        raise ValueError("Unexpected worktree path")
    if item.get("moved") and not os.path.lexists(location(item)):
        return _drop_branch(repo, item)
    if item.get("preparing") and not item.get("registration"):
        if _cancel_empty(repo, item):
            return
        _verify(item)
        _resume_checkout(repo, item)
    tip, approved = _check(repo, item, discard)
    if tip != (rollback or item.get("tip", tip)):
        raise ValueError(f"Branch {branch} changed during cleanup")
    _anchor(repo, branch, tip)
    if close and not close():
        return False
    _idle(location(item))
    if not item.get("moved"):
        item.update(moved=os.path.join(repo, ".worktrees", ".removing-" + secrets.token_hex(12)), tip=tip)
        _write(item.record, item)
    moved = item["moved"]
    if location(item) == path:
        _verify(item)
        _git(repo, "worktree", "move", path, moved)
    try:
        if _check(repo, item, discard) != (tip, approved):
            raise ValueError("Checkout changed during removal")
        _idle(moved)
        _git(repo, "worktree", "remove", moved)
    except (ValueError, OSError) as e:
        if not os.path.lexists(moved) or os.path.lexists(path) or fanout._git(["worktree", "move", moved, path], repo)[0]:
            raise ValueError(f"Retry removal. Inspect {moved}. {e}") from e
        item.pop("moved")
        item.pop("tip")
        item["registration"] = _registration(path)
        _write(item.record, item)
        raise ValueError(f"Restored {path}. {str(e).replace(moved, path)}") from e
    _drop_branch(repo, item)
