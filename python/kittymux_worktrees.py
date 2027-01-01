"""One agent per branch in its own checkout. Make one, put it away in the desktop's Trash, bring it back.

Nothing here deletes a checkout or a branch. Putting away is one rename (kittymux_trash), so every file moves along, also one written
while it happens. What a rename cannot keep is git's side: `git gc` and `git worktree prune` see a checkout without a folder. `_hold` says how
that is kept, `_release` undoes it. Every step can be repeated, so a kill at any moment leaves something the next command understands."""
from contextlib import contextmanager, suppress
import fcntl
import hashlib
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

LOCK = "Put away by kirX. "
KEPT = "refs/kirx/put-away/"
QUIET = SimpleNamespace(label="", say=lambda text: None)


# ── records ───────────────────────────────────────────────────────────────────
class Tree(dict):
    """What kirX remembers about one checkout. `places` lists where a rename may have left it: whichever holds the same inode is right."""
    def __init__(self, record, data):
        super().__init__(data)
        self.record = record

    def save(self, **changes):
        self.update(changes)
        files.write_json(self.record, self)


def _record(state, repo, name):
    return Path(state, "worktrees", hashlib.sha256(os.fsencode(repo) + b"\0" + os.fsencode(name)).hexdigest() + ".json")


@contextmanager
def _exclusive(record):
    record.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with record.with_suffix(".lock").open("a") as lock:
        try:
            fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            raise ValueError("Another kirX command is working on this worktree. Wait for it to finish and try again") from None
        yield


def _load(record):
    if not record.exists():
        return None
    item = files.read_json(record, {})
    if not (all(isinstance(item.get(k), str) for k in ("name", "repo", "path", "agent", "token", "base")) and isinstance(item.get("places"), list)
            and all(isinstance(p, str) for p in item["places"])):
        raise ValueError(f"kirX cannot read its record of this worktree. Move {record} aside, then give the folder's full path instead of its name")
    return Tree(record, item)


def records(state, repo):
    """Every checkout of this project that kirX knows, readable records only."""
    found = []
    for path in Path(state, "worktrees").glob("*.json"):
        try:
            item = _load(path)
        except ValueError:
            continue
        if item["repo"] == repo:
            found.append(item)
    return sorted(found, key=lambda item: item["name"])


def main_checkout(cwd):
    repo = fanout.main_repo(cwd)
    if not repo or not Path(repo, ".git").is_dir():
        raise ValueError("Go to the main checkout of a Git project first. Bare repositories, submodules and a separate Git directory are not supported")
    return repo


def _checkouts(common):
    """{folder: admin directory} for every linked checkout git has on record, whether or not the folder is there."""
    found = {}
    for link in Path(common, "worktrees").glob("*/gitdir"):
        try:
            folder = os.fsdecode(link.read_bytes()).rstrip("\n")
        except OSError:
            continue
        found[os.path.dirname(os.path.normpath(link.parent / folder))] = link.parent
    return found


def _admin(tree):
    """The git record a checkout points at, or None for a repository, a submodule or a broken link."""
    try:
        text = os.fsdecode(Path(tree, ".git").read_bytes())
    except OSError:
        return None
    admin = Path(os.path.normpath(os.path.join(tree, text.removeprefix("gitdir:").strip())))
    return admin if text.startswith("gitdir:") and (admin / "gitdir").is_file() else None


def _common(admin):
    """The repository an admin directory belongs to. A half-made one may not say so yet."""
    return os.path.normpath(os.path.join(admin, (files.read_text(admin / "commondir", 4096) or "../..").strip()))


def where(item):
    """The folder is wherever its inode is: in place, in the Trash, or where `git worktree move` took it."""
    for path in [*item["places"], *_checkouts(item["repo"] + "/.git")]:
        try:
            info = os.lstat(path)
        except OSError:
            continue
        # Nothing was ever moved: the folder with the name is the one, also after a backup gave it a new inode.
        if stat.S_ISDIR(info.st_mode) and (info.st_ino == item.get("ino") or path == item["path"] and not item.get("trash")):
            return path
    there = item.get("trash")       # Moved to a new disk, Trash and all, every inode changed. The note still tells.
    return there if there and os.path.isdir(there) and trash.about(there, item["path"]) else None


def trashed(item):
    return bool(item.get("trash")) and where(item) == item["trash"]


def _say(command, item):
    return f"kirx worktree {command} {shlex.quote(item['name'])}"


def unfinished(item):
    return f"{item['name']} is unfinished. Continue with: {_say('finish', item)}. Or put it in the Trash with: {_say('put-away', item)}"


def find(state, repo, name):
    """A name kirX gave, or the exact path of any other checkout of this repository."""
    if not os.path.isabs(name):
        item = _load(_record(state, repo, name))
        if item:
            return item
        raise ValueError(f"kirX made no worktree called {ascii(name)} here. For another one give its full path, as shown by: git worktree list")
    path = os.path.normpath(name)
    for item in records(state, repo):
        if path == item["name"] or path in item["places"] or path == where(item):
            return item
    if path == repo:
        raise ValueError("This is the main checkout, which stays. Pick another path from: git worktree list")
    if os.path.realpath(path) != path or path not in _checkouts(repo + "/.git"):
        raise ValueError(f"{path} is not a worktree of this repository. Pick a path from: git worktree list")
    return Tree(_record(state, repo, path), dict(name=path, repo=repo, path=path, agent="", token="", base="", places=[path]))


@contextmanager
def _held(state, repo, name):
    """The record, read again once no other command is working on it."""
    with _exclusive(find(state, repo, name).record):
        yield find(state, repo, name)


# ── putting away ──────────────────────────────────────────────────────────────
def survey(tree):
    """Bytes on disk, and (git's record, folder) of other checkouts inside this one."""
    size, nested, todo = 0, [], [tree]
    while todo:
        folder = todo.pop()
        try:
            entries = list(os.scandir(folder))
        except OSError:
            continue       # Unreadable to us. It moves along all the same.
        for entry in entries:
            try:
                size += entry.stat(follow_symlinks=False).st_blocks * 512
                if entry.is_dir(follow_symlinks=False):
                    todo.append(entry.path)
                elif entry.name == ".git" and folder != tree and (admin := _admin(folder)):
                    nested.append((admin, folder))
            except OSError:
                continue
    return size, nested


def _many(n, one):
    return f"{n} {one}{'' if n == 1 else 's'}"


def summary(item):
    """One line to read before it goes. It informs. Nothing depends on it being right."""
    tree = where(item)
    if not tree:
        raise ValueError(_missing(item))
    rc, out, _ = fanout._git(["--no-optional-locks", "status", "--porcelain", "--untracked-files=all"], tree)
    parts = ["changes unknown" if rc else _many(len(out.splitlines()), "uncommitted file")]
    rc, remotes, _ = fanout._git(["remote"], tree)
    if not rc and not remotes:
        parts.append("no remote to push to")
    else:
        rc, ahead, _ = fanout._git(["rev-list", "--count", "HEAD", "--not", "--remotes"], tree)
        parts.append("commits unknown" if rc else _many(int(ahead), "commit") + " not pushed")
    return f"Put away {item['name']}: {', '.join(parts)}, {copies.human(survey(tree)[0])}. It goes to the Trash"


def _missing(item):
    if item.get("preparing") and not item.get("trash"):
        return f"{item['name']} has no folder yet. Make it with: {_say('finish', item)}"
    if item.get("trash"):
        return (f"{item['name']} is no longer in the Trash. Its branch and git's record are still here. "
                f"To drop the record: git worktree unlock {shlex.quote(item['path'])}, then git worktree prune. To open the branch again: git worktree add")
    return f"{item['path']} is gone. If you moved it, run git worktree repair in its new place and try again"


def _ids(admin, common):
    """Every object id this checkout's own record mentions: reflog, private refs, a stopped rebase, merge, pick or am."""
    text = []
    for folder, dirs, names in os.walk(admin):
        if folder == str(admin) and "modules" in dirs:
            dirs.remove("modules")      # Submodules are repositories with refs of their own.
        for name in names:
            if name != "index":
                try:
                    text.append(Path(folder, name).read_bytes())
                except OSError:
                    continue
    if Path(common, "reftable").is_dir():
        for args in (["for-each-ref", "--format=%(objectname)", "refs/worktree", "refs/bisect", "refs/rewritten"], ["log", "-g", "--format=%H", "HEAD"]):
            text.append(fanout._git([f"--git-dir={admin}", *args], "/")[1].encode())
    text.append(fanout._git([f"--git-dir={admin}", "rev-parse", "-q", "--verify", "HEAD"], "/")[1].encode())
    return set(re.findall(rb"(?<![0-9a-f])(?:[0-9a-f]{64}|[0-9a-f]{40})(?![0-9a-f])", b"\n".join(text)))


def _only_here(admin, common, ids):
    """Split ids into what exists, and drop commits that a later one (or HEAD) already holds."""
    rc, out, err = fanout._git([f"--git-dir={common}", "cat-file", "--batch-check=%(objectname) %(objecttype)"], "/", 60, b"\n".join(ids) + b"\n")
    if rc:
        raise ValueError(f"Git could not read its objects ({err}). Nothing was moved. Run git fsck, then try again")
    kinds = dict(row.split() for row in out.splitlines() if not row.endswith("missing"))
    commits = [oid for oid, kind in kinds.items() if kind == "commit"]
    rc, out, _ = fanout._git([f"--git-dir={admin}", "rev-list", "--parents", "--stdin"], "/", 60, "\n".join([*commits, "^HEAD"]).encode() + b"\n")
    if not rc:
        rows = [row.split() for row in out.splitlines()]
        held = {parent for row in rows for parent in row[1:]}
        commits = [row[0] for row in rows if row[0] not in held and row[0] in kinds]
    return commits + [oid for oid, kind in kinds.items() if kind != "commit"]


def _refs(common, rows):
    return fanout._git([f"--git-dir={common}", "update-ref", "--stdin"], "/", 60, "".join(row + "\n" for row in rows).encode())


def _hold(admin, back):
    """Keep what only this checkout knows while its folder is away.

    Two things would lose it. `git worktree prune`, which gc runs, drops the record of a missing folder after three months: a lock stops that for
    good. And gc from another checkout ignores this one's refs/worktree, while reflogs expire after 30 to 90 days: a shared ref for each
    commit that nothing else holds stops that."""
    common = _common(admin)
    ids = _ids(admin, common)
    head = fanout._git([f"--git-dir={admin}", "rev-parse", "-q", "--verify", "HEAD"], "/")[1]
    keep = {*_only_here(admin, common, ids), *([head] if head else [])} if ids else ()
    rc, _, err = _refs(common, (f"update {KEPT}{admin.name}/{oid} {oid}" for oid in keep))
    if rc:
        if os.statvfs(common).f_bavail < 64:
            raise ValueError("The disk is full, so nothing was moved. Free some space and try again")
        raise ValueError(f"Git could not note this worktree's commits ({err}). Nothing was moved. Fix that and try again")
    with tempfile.NamedTemporaryFile(dir=admin, prefix="kirx-", mode="w") as tmp:
        tmp.write(f"{LOCK}Bring it back with: {back}\n")
        tmp.flush()
        try:
            os.link(tmp.name, admin / "locked")     # Whole or not at all. A lock somebody else set stays theirs.
        except FileExistsError:
            pass


def _release(admin, tree):
    """Back in place: git's record follows the folder, then the lock and the spare refs go."""
    common = _common(admin)
    fanout._git([f"--git-dir={common}", "worktree", "repair", tree], "/")
    prefix = KEPT + admin.name + "/"
    _, out, _ = fanout._git([f"--git-dir={common}", "for-each-ref", "--format=%(objectname)", prefix], "/")
    if out:
        # A commit the reflog forgot meanwhile keeps its ref, or the next gc would drop it. ORIG_HEAD and the like do not count for gc.
        rc, alone, _ = fanout._git([f"--git-dir={admin}", "rev-list", "--stdin", "--not", f"--exclude={KEPT}*", "--all", "--reflog", "HEAD"], "/", 60,
                                   out.encode() + b"\n")
        if not rc:
            _refs(common, (f"delete {prefix}{oid} {oid}" for oid in set(out.split()) - set(alone.split())))
    if (files.read_text(admin / "locked", 4096) or "").startswith(LOCK):
        (admin / "locked").unlink()


def _submodules(admin, old, new):
    """A submodule's repository names its folder. Point it at the new one when the checkout came back under another name."""
    for folder, dirs, names in os.walk(admin / "modules"):
        if "HEAD" in names and "config" in names:
            dirs[:] = [d for d in dirs if d == "modules"]
            config = os.path.join(folder, "config")
            _, value, _ = fanout._git(["config", "-f", config, "core.worktree"], "/")
            target = os.path.normpath(os.path.join(folder, value))
            if value and target.startswith(old + "/"):
                fanout._git(["config", "-f", config, "core.worktree", os.path.relpath(new + target[len(old):], folder)], "/")


def _inside(tree):
    return sorted(m for m in trash.mounts() if m == tree or m.startswith(tree + "/"))


def _refuse_mounts(tree):
    if found := _inside(tree):
        raise ValueError(f"{found[0]} is mounted from somewhere else, and would go along. Unmount it with: umount {shlex.quote(found[0])}. Then try again")


def _members(item, tree):
    """Git's records that belong to this folder: its own, and those of checkouts nested inside."""
    own = _admin(tree) or _checkouts(item["repo"] + "/.git").get(tree)
    return ([(own, tree)] if own else []) + survey(tree)[1]


def _settle(item, tree):
    """Finish whatever a restore, a kill or the file manager left: the folder is in place, so git's record should be too."""
    old, common = item["path"], item["repo"] + "/.git"
    admin = _admin(tree)
    others = {_admin(path) for path in _checkouts(common) if path != tree}
    if admin in others:
        note = f"Another worktree took over its git record, so do not run git in {tree}. Your files are all there. Copy them to a new worktree"
    elif not admin and not item.get("preparing"):
        note = f"Git dropped its record, so git does not work in {tree}. Your files and branch are all there. Copy them to a new worktree"
    else:
        note = ""
        for one, folder in _members(item, tree):
            _release(one, folder)
        if admin and tree != old:
            _submodules(admin, old, tree)
    trash.forget(item["trash"], item["path"])
    item.pop("trash")
    item.save(path=tree, places=[tree])
    return note


def put_away(state, repo, name):
    """Returns the record once the whole folder is in the Trash. Raises with nothing moved."""
    with _held(state, repo, name) as item:
        tree = where(item)
        if trashed(item):
            raise ValueError(f"{item['name']} is already in the Trash. Bring it back with: {_say('restore', item)}")
        if not tree:
            raise ValueError(_missing(item))
        _refuse_mounts(tree)
        if item.get("trash"):
            _settle(item, tree)
        back, ino, held = f"{_say('restore', item)} (in {shlex.quote(repo)})", os.lstat(tree).st_ino, _members(item, tree)
        try:
            for admin, _ in held:
                _hold(admin, back)
            there = trash.send(tree, lambda there: item.save(path=tree, places=[tree, there], trash=there, ino=ino))
        except (OSError, ValueError) as e:
            for admin, folder in held:
                _release(admin, folder)
            if item.pop("trash", None):
                with suppress(OSError):
                    item.save(places=[tree])
            if isinstance(e, OSError):
                raise ValueError(f"Nothing was moved ({e.strerror}). Check {tree} and try again") from e
            raise
        if _inside(there):          # Mounted in the moment between the check and the move. Emptying the Trash would reach into it.
            trash.rename_new(there, tree)
            _settle(item, tree)
            _refuse_mounts(tree)
        for path, admin in _checkouts(repo + "/.git").items():      # Added in that same moment.
            if path.startswith(tree + "/"):
                _hold(admin, back)
        return item


def restore(state, repo, name):
    """Returns (folder, a note or ""). Back to its place, or beside it when something else is there now."""
    with _held(state, repo, name) as item:
        tree = where(item)
        if not tree:
            raise ValueError(_missing(item))
        if not item.get("trash"):
            raise ValueError(f"{item['name']} is not in the Trash. It is at {tree}")
        if tree == item["trash"]:
            taken = _checkouts(repo + "/.git")
            for n in count(1):
                back = item["path"] + (f"-{n}" if n > 1 else "")
                if os.path.lexists(back) or n > 1 and back in taken:
                    continue
                item.save(places=[item["path"], tree, back])
                try:
                    os.makedirs(os.path.dirname(back), exist_ok=True)
                    trash.rename_new(tree, back)
                except FileExistsError:
                    continue
                except OSError as e:
                    raise ValueError(f"It is still in the Trash ({e.strerror}). Check {os.path.dirname(back)} and try again") from e
                tree = back
                break
        return tree, _settle(item, tree)


# ── making one ────────────────────────────────────────────────────────────────
def check_branch(branch):
    if not branch.isprintable() or branch.startswith(("-", "@{-")) or not branch or not fanout.valid_branch(branch, "/"):
        raise ValueError(f"{branch!r} cannot be a branch name. Use letters, digits, dash and slash, such as fix/login")


def _branch_exists(repo, branch):
    return not fanout._git(["show-ref", "--verify", "--quiet", "refs/heads/" + branch], repo)[0]


def create(state, repo, branch, agent, base_ref="HEAD", report=QUIET):
    check_branch(branch)
    record, path = _record(state, repo, branch), os.path.join(repo, ".worktrees", branch.replace("/", "-"))
    with _exclusive(record):
        if old := _load(record):
            if trashed(old):
                raise ValueError(f"{branch} is in the Trash. Bring it back with: {_say('restore', old)}. Or choose another name")
            if old.get("preparing"):
                raise ValueError(unfinished(old))
            if place := where(old):
                raise ValueError(f"{branch} already exists at {place}. Choose another name")
        if os.path.realpath(os.path.dirname(path)) != os.path.dirname(path):
            raise ValueError(f"{os.path.dirname(path)} is a link. Put a real folder there and try again")
        if os.path.lexists(path) and (os.path.islink(path) or not os.path.isdir(path) or os.listdir(path)):
            raise ValueError(f"{path} already exists. Choose another name, or move that folder away")
        if _branch_exists(repo, branch):
            raise ValueError(f"Branch {branch} already exists. Choose another name, or open it with: git worktree add {shlex.quote(path)} {shlex.quote(branch)}")
        if path in _checkouts(repo + "/.git"):
            raise ValueError(f"Git still has a record of a worktree at {path}. Choose another name. To see it: git worktree list")
        base = fanout.resolve_base(repo, base_ref)
        if not base:
            raise ValueError(f"{base_ref!r} is not a commit here. Pick one from: git branch --all")
        copies.plan(state, repo, path, SimpleNamespace(say=lambda text: None))
        item = Tree(record, dict(name=branch, repo=repo, path=path, agent=agent, token=secrets.token_hex(16), base=base, preparing=True, places=[path]))
        fanout._exclude_worktrees(repo)
        item.save()
        return _build(state, item, report, fresh=True)


def finish(state, repo, name, report=QUIET):
    with _held(state, repo, name) as item:
        if trashed(item):
            raise ValueError(f"{item['name']} is in the Trash. Bring it back first with: {_say('restore', item)}")
        if item.get("trash") and where(item):
            _settle(item, where(item))
        if item.get("preparing"):
            _build(state, item, report)
        elif not where(item):
            raise ValueError(_missing(item))
        return item


def _build(state, item, report, fresh=False):
    """Checkout, then copies. Each half notices what an earlier try already did."""
    repo, tree = item["repo"], item["path"]
    try:
        _checkout(item, report, fresh)
        copies.copy(repo, tree, copies.plan(state, repo, tree, report), report)
        item.save(preparing=False)
        return item
    except KeyboardInterrupt:
        raise ValueError(f"Stopped. {unfinished(item)}") from None
    except (OSError, ValueError, RecursionError) as e:
        if not item.record.exists():
            raise
        raise ValueError(f"{getattr(e, 'strerror', None) or e}. {unfinished(item)}") from e


def _checkout(item, report, fresh):
    repo, tree, branch = item["repo"], item["path"], item["name"]
    common = repo + "/.git"
    if item.get("half"):
        trash.forget(item["half"], tree)        # A kill between the note and the move.
    admin = _checkouts(common).get(tree)
    if admin and _admin(tree) == admin and (admin / "index").exists() and not fanout._git(["rev-parse", "-q", "--verify", "HEAD"], tree)[0]:
        # Git writes the index after the last file, so this checkout is whole. Only its own lock may be left.
        if (files.read_text(admin / "locked", 64) or "").strip() == "initializing":
            fanout._git(["worktree", "unlock", tree], repo)
        item.save(ino=os.lstat(tree).st_ino)
        return
    if admin and (ids := _ids(admin, common)):
        known = _only_here(admin, common, ids)
        if known and fanout._git([f"--git-dir={common}", "rev-list", "-1", *known, "--not", item["base"], "--branches", "--tags", "--remotes"], "/")[1]:
            raise ValueError("Somebody already committed in this unfinished worktree, so kirX does not start it over")
    if os.path.lexists(tree) and (os.path.islink(tree) or not os.path.isdir(tree) or os.listdir(tree)):
        # Half a checkout. Which files git wrote and which a person did cannot be told apart, so all of it goes to the Trash.
        _refuse_mounts(tree)
        trash.send(tree, lambda there: item.save(half=there))
        report.say("The half-made folder is in the Trash. Starting over")
    os.makedirs(tree, exist_ok=True)
    item.save(ino=os.lstat(tree).st_ino)
    add = [tree, branch] if _branch_exists(repo, branch) else ["-b", branch, tree, item["base"]]
    # Twice --force: git then replaces its own record of the half-made checkout, which was checked above.
    rc, _, err = fanout._git(["worktree", "add", "-q", *(["-f", "-f"] if admin else []), *add], repo, 1800)
    if rc:
        why = next((row for row in err.splitlines() if row.startswith(("fatal:", "error:"))), "Git took too long" if "timed out" in err else "Git stopped early")
        if ".lock'" in why:
            why += " If no git command is running, delete that .lock file"
        if not fresh or _branch_exists(repo, branch) or os.path.isdir(tree) and os.listdir(tree):
            raise ValueError(why)
        if os.path.isdir(tree):
            os.rmdir(tree)
        item.record.unlink()
        raise ValueError(f"{why}. Nothing was made. Fix that, or choose another branch name")
    item.save(ino=os.lstat(tree).st_ino)
