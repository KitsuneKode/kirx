"""One agent per branch in its own checkout. Make one, put it away in the desktop's Trash, bring it back.

Nothing here deletes a checkout, a branch or a ref. Putting away is one rename (kittymux_trash), so every file moves along, also one written
while it happens. What kirX remembers is in git's own record of the checkout (`.git/worktrees/<id>/kirx.json`), so it goes where that goes.
Only making one may run the repository's hooks and filters, as `git worktree add` does. Everything else uses `_look`."""
from contextlib import contextmanager, suppress
import fcntl
from itertools import count
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import tempfile
from types import SimpleNamespace

import kittymux_copies as copies
import kittymux_fanout as fanout
import kittymux_files as files
import kittymux_trash as trash

MAKING = "kirX is making this worktree"     # Git writes it before anything else, and it goes last: whatever still has it is unfinished.
AWAY = "Put away by kirX"
KEPT = "refs/kirx/put-away/"


def _look(args, cwd, data=None):
    """Git without anything the repository can start: no hook, no fetch. Never `status` or `diff` here: those run its filters."""
    return fanout._git(["-c", "core.hooksPath=/dev/null", "-c", "advice.graftFileDeprecated=false", "--no-replace-objects", *args], cwd, 60, data, GIT_NO_LAZY_FETCH="1", GIT_GRAFT_FILE="/dev/null")


def _line(path):
    try:
        return os.fsdecode(Path(path).read_bytes()).rstrip("\n")
    except OSError:
        return ""


class Tree:
    """One checkout: git's record of it, and in `said` what kirX wrote there."""
    def __init__(self, repo, admin):
        self.repo, self.admin = repo, admin
        said = files.read_json(admin / "kirx.json", {})
        fine = all(isinstance(said.get(k, ""), str) for k in ("name", "token", "path", "trash", "was")) and isinstance(said.get("ino", 0), int)
        self.said = said if fine else {}
        self.listed = os.path.dirname(os.path.normpath(os.path.join(admin, _line(admin / "gitdir"))))
        self.unfinished = _line(admin / "locked").startswith(MAKING)

    @property
    def name(self):
        return self.said.get("name") or self.listed

    @property
    def home(self):
        """Where it belongs. Relative inside the project, so it follows a project that moves."""
        return os.path.join(self.repo, self.said.get("path") or self.listed)

    @property
    def trashed(self):
        return self.said.get("trash")

    def save(self, **changes):
        self.said.update(changes)
        files.write_json(self.admin / "kirx.json", self.said)

    def _is(self, path):
        try:
            info, link = os.lstat(path), os.lstat(path + "/.git")
        except OSError:
            return False
        to = _line(path + "/.git").removeprefix("gitdir: ")
        known = (path, self.home, self.trashed or path)       # A relative link counts from where it was written.
        mutual = any(os.path.normpath(os.path.join(base, to)) == str(self.admin) for base in known)
        return stat.S_ISDIR(info.st_mode) and stat.S_ISREG(link.st_mode) and mutual and info.st_ino == self.said.get("ino", info.st_ino)

    def folder(self):
        """Where it is now. Only the same folder as before, with git's record and its .git file pointing at each other."""
        for path in [self.trashed, self.home, self.listed] if self.trashed else [self.listed]:
            if self._is(path):
                return path
        fix = f"run git worktree repair {shlex.quote(self.trashed or self.home)} in {shlex.quote(self.repo)}"
        if self.trashed and not os.path.lexists(self.trashed):
            raise ValueError(f"{self.name} is no longer in the Trash. Its branch and git's record are still here. If you restored it somewhere else, move it to "
                             f"{self.home}. To drop the record, run git worktree unlock {shlex.quote(self.listed)}, then git worktree prune")
        raise ValueError(f"{self.trashed or self.listed} is not the folder git's record of {self.name} belongs to, so kirX leaves it alone. "
                         f"If you moved the project, {fix}. If you moved the folder, do that with its new place")


def checkouts(repo):
    """Every linked checkout git has on record. Reads files only."""
    return [Tree(repo, link.parent) for link in sorted(Path(repo, ".git/worktrees").glob("*/gitdir"))]


def main_checkout(cwd):
    repo = fanout.main_repo(cwd)
    if not repo or os.path.realpath(repo + "/.git") != repo + "/.git" or not os.path.isdir(repo + "/.git"):
        raise ValueError("Go to the main checkout of a Git project first. Bare repositories, submodules and a separate Git directory are not supported")
    return repo


def _place(repo, branch):
    return os.path.join(repo, ".worktrees", branch.replace("/", "-"))


def find(repo, name):
    """A name kirX gave, or the full path of any checkout. Git says what a path means. An old home counts only for one that is in the Trash now."""
    trees, path = checkouts(repo), os.path.realpath(name)
    if os.path.isabs(name):
        hits = [t for t in trees if os.path.realpath(t.listed) == path] or [t for t in trees if t.trashed and t._is(t.trashed) and os.path.realpath(t.home) == path]
    else:
        hits = [t for t in trees if t.said.get("name") == name or t.unfinished and t.listed == _place(repo, name)]
    if len(hits) == 1:
        return hits[0]
    if path == repo:
        raise ValueError("This is the main checkout, which stays. Pick another path from: git worktree list")
    raise ValueError(f"{'More than one worktree is' if hits else 'kirX made no worktree'} called {ascii(name)} here. Give a full path from: git worktree list")


@contextmanager
def _alone(repo, how=fcntl.LOCK_EX):
    """Several worktrees can be made at once. While one moves, nothing else happens."""
    with trash.opened(repo + "/.git") as fd:
        try:
            fcntl.flock(fd, how | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another kirX command is working on a worktree of this project. Wait for it to finish and try again") from None
        yield


@contextmanager
def _held(repo, name):
    with _alone(repo):
        tree = find(repo, name)
        with trash.opened(str(tree.admin)):
            yield tree


def _say(command, name):
    return f"kirx worktree {command} {shlex.quote(name)}"


# ── putting away ──────────────────────────────────────────────────────────────
def _movable(tree):
    """Bytes on disk. Refuses what a rename cannot carry: a mount, and anything inside that another place points at."""
    if found := sorted(m for m in trash.mounts() if m == tree or m.startswith(tree + "/")):
        raise ValueError(f"{found[0]} is mounted from somewhere else, and would go along. Unmount it with: umount {shlex.quote(found[0])}. Then try again")
    size, todo = 0, [tree]
    while todo:
        folder = todo.pop()
        try:
            entries = {e.name: e for e in os.scandir(folder)}
            shared = {"HEAD", "objects", "worktrees"} <= entries.keys() and os.listdir(folder + "/worktrees")
        except FileNotFoundError:       # A program is still working here.
            continue
        except OSError as e:
            raise ValueError(f"kirX cannot look inside {folder} ({e.strerror}), so it cannot tell what would go along. Make it readable and try again") from None
        if shared or folder != tree and ".git" in entries and not entries[".git"].is_dir(follow_symlinks=False):
            raise ValueError(f"{folder} {'has worktrees of its own' if shared else 'is a submodule or a worktree of its own'}, and Git would lose track of it. "
                             "Move it out first, or leave this worktree where it is")
        for entry in entries.values():
            with suppress(FileNotFoundError):
                size += entry.stat(follow_symlinks=False).st_blocks * 512
            if entry.is_dir(follow_symlinks=False):
                todo.append(entry.path)
    return size


def summary(tree):
    """One line to read before it goes. It informs. Nothing depends on it being right."""
    folder = tree.folder()
    rc, ahead, _ = _look(["rev-list", "--count", "HEAD", "--not", "--remotes"], folder)
    if not _look(["remote"], tree.repo)[1]:
        ahead = "No remote to push to"
    else:
        ahead = "Commits unknown" if rc else f"{ahead} commit{'' if ahead == '1' else 's'} not pushed"
    return f"Put away {tree.name}: {copies.human(_movable(folder))}. {ahead}. It goes to the Trash with every uncommitted file"


def _hollow(tree):
    """Git was stopped before it had checked anything out."""
    return tree.unfinished and not all((tree.admin / name).exists() for name in ("HEAD", "commondir"))


def _keep(tree, so="Nothing was moved"):
    """Give each commit that only this checkout knows a shared ref. They stay until a person removes them.

    `git gc` in the main checkout ignores another worktree's refs/worktree, and reflogs expire after 30 to 90 days."""
    if _hollow(tree):
        return
    text, own = [], [f"--git-dir={tree.admin}"]
    for folder, dirs, names in os.walk(tree.admin):
        if folder == str(tree.admin):       # Git is asked for the refs. Submodules are repositories with refs of their own.
            dirs[:], names = set(dirs) - {"modules", "refs"}, set(names) - {"index", "kirx.json"}
        text += [_line(os.path.join(folder, name)) for name in names]
    rc, refs, err = _look([*own, "for-each-ref", "--format=%(objectname)", "refs/worktree", "refs/bisect", "refs/rewritten"], "/")
    if rc:
        raise ValueError(f"Git could not list this worktree's own refs ({err}). {so}. Run git fsck, then try again")
    text += [refs, _look([*own, "rev-list", "-g", "HEAD"], "/")[1], _look([*own, "rev-parse", "-q", "--verify", "HEAD"], "/")[1]]
    ids = sorted(set(re.findall(r"(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])", "\n".join(text))))
    rc, out, err = _look([*own, "cat-file", "--batch-check=%(objectname) %(objecttype)"], "/", "\n".join(ids).encode() + b"\n")
    if rc:
        raise ValueError(f"Git could not read its objects ({err}). {so}. Run git fsck, then try again")
    kinds = dict(row.split() for row in out.splitlines() if not row.endswith("missing"))
    keep = set(kinds)
    branch = ["^HEAD"] if _look([*own, "symbolic-ref", "-q", "HEAD"], "/")[1] else []       # What its branch holds is safe there.
    commits = [oid for oid in kinds if kinds[oid] == "commit"]
    rc, out, _ = _look([*own, "rev-list", "--parents", "--stdin"], "/", "\n".join(commits + branch).encode() + b"\n")
    if not rc and commits:
        rows = [row.split() for row in out.splitlines()]
        keep -= set(commits) - {row[0] for row in rows} | {parent for row in rows for parent in row[1:]}       # A later one holds it.
    rc, _, err = _look([*own, "update-ref", "--stdin"], "/", "".join(f"update {KEPT}{tree.admin.name}/{oid} {oid}\n" for oid in keep).encode())
    if rc:
        raise ValueError(f"Git could not keep this worktree's commits ({err}). {so}. Fix that, or free some disk space, and try again")


def _lock(tree):
    """`git worktree prune`, which gc runs, drops the record of a missing folder after three months. Not a locked one."""
    with tempfile.NamedTemporaryFile(dir=tree.admin, prefix="kirx-", mode="w") as tmp:
        tmp.write(f"{AWAY}. Bring it back with: {_say('restore', tree.name)}\n")
        tmp.flush()
        with suppress(FileExistsError):
            os.link(tmp.name, tree.admin / "locked")        # Whole or not at all. A lock somebody else set stays theirs.


def _unlock(tree, ours):
    if _line(tree.admin / "locked").startswith(ours):
        (tree.admin / "locked").unlink()


def _point(file, link):
    """Write one of the two files that tie a checkout to git's record. Whole or not at all."""
    with tempfile.NamedTemporaryFile(dir=file.parent, prefix="kirx-", delete=False) as tmp:
        tmp.write(os.fsencode(link) + b"\n")
        tmp.flush()
        os.fchmod(tmp.fileno(), stat.S_IMODE(file.stat().st_mode))
        os.fsync(tmp.fileno())
    os.replace(tmp.name, file)


def _settle(tree, folder):
    """The folder is in place. Point it and git's record at each other, then clear the traces of the Trash. Every step can be repeated.

    Not `git worktree repair`: that also rewrites the .git files of other checkouts."""
    trash.forget(tree.trashed, tree.said.get("was", folder))
    if folder != tree.listed:
        link, old = folder + "/.git", _line(tree.admin / "gitdir")
        _point(tree.admin / "gitdir", link if os.path.isabs(old) else os.path.relpath(link, tree.admin))
    if os.path.normpath(os.path.join(folder, _line(folder + "/.git").removeprefix("gitdir: "))) != str(tree.admin):
        _point(Path(folder, ".git"), "gitdir: " + os.path.relpath(tree.admin, folder))      # Relative to the Trash, from a repair there.
    rc, _, err = _look(["rev-parse", "--absolute-git-dir"], folder)         # Not `status`, which runs the repository's filters.
    if rc and not _hollow(tree):
        raise ValueError(f"{tree.name} is in {folder}, but Git cannot use it there ({err}). Run git worktree repair {shlex.quote(folder)} in "
                         f"{shlex.quote(tree.repo)}, then {_say('restore', tree.name)}")
    _unlock(tree, AWAY)
    del tree.said["trash"]
    tree.save()


def _from(repo, folder):
    return os.path.relpath(folder, repo) if folder.startswith(repo + "/") else folder


def put_away(repo, name):
    """Returns the tree once the whole folder is in the Trash. Raises with nothing moved."""
    with _held(repo, name) as tree:
        folder = tree.folder()
        if folder == tree.trashed:
            raise ValueError(f"{tree.name} is already in the Trash. Bring it back with: {_say('restore', tree.name)}")
        _movable(folder)
        if tree.trashed:
            _settle(tree, folder)       # A file manager brought it back.
        known = dict(path=_from(repo, folder), was=folder, ino=os.lstat(folder).st_ino)
        try:
            _keep(tree)
            _lock(tree)
            there = trash.send(folder, lambda there: tree.save(**known, trash=there))
            try:
                _movable(there)
            except ValueError:          # Mounted or added in the moment between the look and the move.
                trash.move(there, folder)
                raise
        except (OSError, ValueError) as e:
            if tree.trashed and tree.folder() != folder:
                raise ValueError(f"{tree.name} is in the Trash, because its place was taken before it could go back. {e}") from e
            if tree.trashed:
                _settle(tree, folder)
            _unlock(tree, AWAY)
            raise ValueError(f"Nothing was moved ({e.strerror}). Fix that and try again" if isinstance(e, OSError) else str(e)) from e
        return tree


def keep(repo, name):
    """Once more, after the programs that were still at work when the folder moved."""
    with _held(repo, name) as tree:
        _keep(tree, f"{tree.name} is in the Trash, and commits dropped there just now can be lost after 30 days. Restoring it and putting it away again keeps them")


def restore(repo, name):
    """Returns the folder. Back to its place, or beside it when something else is there now."""
    with _held(repo, name) as tree:
        folder = tree.folder()
        if not tree.trashed:
            raise ValueError(f"{tree.name} is not in the Trash. It is at {folder}")
        home, taken = tree.home, {t.listed for t in checkouts(repo) if t.admin != tree.admin}
        for n in count(1) if folder == tree.trashed else ():
            back = home + (f"-{n}" if n > 1 else "")
            if os.path.lexists(back) or back in taken:
                continue
            tree.save(path=_from(repo, back))
            try:
                trash.move(folder, back, make=True)
            except FileExistsError:
                continue
            except OSError as e:
                raise ValueError(f"It is still in the Trash ({e.strerror}). Check {os.path.dirname(back)} and try again") from e
            folder = back
            break
        _settle(tree, folder)
        return folder


# ── making one ────────────────────────────────────────────────────────────────
def check_branch(branch):
    if not branch.isprintable() or branch.startswith(("-", "@{-")) or not branch or not fanout.valid_branch(branch, "/"):
        raise ValueError(f"{branch!r} cannot be a branch name. Use letters, digits, dash and slash, such as fix/login")


def _branch_exists(repo, branch):
    return not _look(["show-ref", "--verify", "--quiet", "refs/heads/" + branch], repo)[0]


def create(state, repo, branch, base_ref, report):
    check_branch(branch)
    with _alone(repo, fcntl.LOCK_SH):
        return _create(state, repo, branch, base_ref, report)


def _create(state, repo, branch, base_ref, report):
    path = _place(repo, branch)
    for tree in checkouts(repo):
        if branch == tree.said.get("name") or path in (tree.listed, tree.home):
            raise ValueError(f"{branch} is in the Trash. Bring it back with: {_say('restore', tree.name)}. Or choose another name" if tree.trashed
                             else f"Git already has a worktree called {tree.name} at {tree.listed}. Choose another name")
    if os.path.lexists(path):
        raise ValueError(f"{path} already exists. Choose another name, or move that folder away")
    if _branch_exists(repo, branch):
        raise ValueError(f"Branch {branch} already exists. Choose another name, or open it with: git worktree add {shlex.quote(path)} {shlex.quote(branch)}")
    base = fanout.resolve_base(repo, base_ref)
    if not base:
        raise ValueError(f"{base_ref!r} is not a commit here. Pick one from: git branch --all")
    sizes = copies.plan(state, repo, report)
    with trash.opened(repo + "/.git/info", make=True):
        if os.path.islink(repo + "/.git/info/exclude"):
            raise ValueError(f"{repo}/.git/info/exclude is a link, and kirX adds a line to that file. Put a real file there and try again")
        fanout._exclude_worktrees(repo)
    with trash.opened(os.path.dirname(path), make=True):
        pass
    try:
        rc, _, err = fanout._git(["worktree", "add", "-q", "--lock", "--reason", MAKING, "-b", branch, path, base], repo, 1800)
        tree = next((t for t in checkouts(repo) if t.listed == path), None)
        if rc:
            why = next((row for row in err.splitlines() if row.startswith(("fatal:", "error:"))), err.strip().split("\n")[-1] or "Git stopped early")
            if tree:
                raise ValueError(why)
            left = f"Only the branch was made. To drop it: git branch -d {shlex.quote(branch)}" if _branch_exists(repo, branch) else "Nothing was made"
            raise ValueError(f"{why}. {left}. Fix that, or choose another branch name")
        tree.save(name=branch, token=secrets.token_hex(16), ino=os.lstat(path).st_ino)
        copies.copy(repo, path, sizes, report)
        _unlock(tree, MAKING)
        return tree
    except (KeyboardInterrupt, OSError, ValueError, RecursionError) as e:
        if not any(t.listed == path for t in checkouts(repo)):
            raise
        raise ValueError(f"{getattr(e, 'strerror', None) or str(e) or 'Stopped'}. {branch} is unfinished. Use it as it is, or put it in the Trash with: "
                         f"{_say('put-away', branch)}. Then start again under another name") from e
