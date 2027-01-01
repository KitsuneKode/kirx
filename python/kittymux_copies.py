"""The ignored files a new worktree starts with: which ones, whether they fit, and a copy that shares blocks where it can."""
import hashlib
import os
from pathlib import Path
import re
import stat
import subprocess

import kittymux_fanout as fanout
import kittymux_files as files
import kittymux_trash as trash

STAGE = ".kirx-copying"
LARGE = 200 * 10**6
CHOOSE = "Change the list with: kirx worktree files PATH…"


def human(size):
    for unit in ("B", "KB", "MB"):
        if size < 1000:
            return f"{size:.0f} {unit}"
        size /= 1000
    return f"{size:.1f} GB"


def _checked(repo, name):
    """A selected path that is ignored, untracked and reached without a link. None when it is missing."""
    if (not isinstance(name, str) or not name or len(name) > 1024 or not name.isprintable()
            or any(p in ("", ".", "..", ".git", ".worktrees") for p in name.split("/"))):
        raise ValueError(f"{name!r} is not a path inside the project. Give a relative path such as .env or cache/models")
    path = Path(repo, name)
    if os.path.realpath(path) != str(path):
        raise ValueError(f"{name!r} goes through a link. Choose the folder it points to, or leave it out. {CHOOSE}")
    if not os.path.lexists(path):
        return None
    if not _ignored(repo, name, path.is_dir()):
        raise ValueError(f"{name!r} is not ignored by Git, so a new worktree already has it or you would commit it. {CHOOSE}")
    return path


def _ignored(repo, name, folder):
    # A directory ignored today can contain files added to the index earlier.
    rc, tracked, _ = fanout._git(["--literal-pathspecs", "ls-files", "--", name], repo)
    return not rc and not tracked and not fanout._git(["check-ignore", "-q", "--", name + ("/" if folder else "")], repo)[0]


def _measure(root):
    """Bytes to copy. Refuses what would not be a copy: a link leading out of the folder, a repository, a socket or a device."""
    def visit(path):
        info = os.lstat(path)
        mode = info.st_mode
        if stat.S_ISDIR(mode):
            names = os.listdir(path)
            if ".git" in names or ".worktrees" in names:
                raise ValueError(f"{path!r} holds a repository of its own. Leave it out and clone it in the new worktree. {CHOOSE}")
            return sum(visit(os.path.join(path, name)) for name in names)
        if stat.S_ISLNK(mode):
            leads = os.path.normpath(os.path.join(os.path.relpath(os.path.dirname(path), root), os.readlink(path)))
            if leads.startswith(("/", "..")) or not os.path.exists(path) or not Path(path).resolve().is_relative_to(root):
                raise ValueError(f"{path!r} is a link that is broken or leads out of the folder. Fix it or leave it out. {CHOOSE}")
            return 0
        if not stat.S_ISREG(mode):
            raise ValueError(f"{path!r} is not a file or folder. Leave it out. {CHOOSE}")
        return info.st_size
    try:
        return visit(str(root))
    except (OSError, RecursionError) as e:
        raise ValueError(f"kirX cannot read all of {str(root)!r} ({e}). Fix that or leave it out. {CHOOSE}") from e


def _list(state, repo):
    return Path(state, "worktrees", "copy-" + hashlib.sha256(os.fsencode(repo)).hexdigest() + ".json")


def suggestions(repo):
    names = []
    for name in (".env", ".env.local", "node_modules", ".venv"):
        try:
            if path := _checked(repo, name):
                _measure(path)
                names.append(name)
        except ValueError:
            pass
    return names


def configure(state, repo, names):
    if len(names) > 64:
        raise ValueError("That is more than 64 paths. Choose the folders that contain them")
    for name in names:
        path = _checked(repo, name)
        if not path:
            raise ValueError(f"{name!r} does not exist. Check the spelling, relative to {repo}")
        _measure(path)
    files.write_json(_list(state, repo), dict(paths=list(dict.fromkeys(names))))


def selection(state, repo, say=lambda text: None):
    record = _list(state, repo)
    paths = files.read_json(record, {}, limit=512 * 1024).get("paths") if record.exists() else []
    if not isinstance(paths, list):
        raise ValueError(f"kirX cannot read your copy list. Choose again with: kirx worktree files PATH… (the old one is {record})")
    present = []
    for name in paths:
        if _checked(repo, name):
            present.append(name)
        else:
            say(f"Skipping {name!r}: it is not in the main checkout any more")
    return present


def plan(state, repo, tree, report):
    """What to copy: {path: bytes}. Checked before anything is made, and again by finish."""
    sizes = {name: _measure(Path(repo, name)) for name in selection(state, repo, report.say) if not os.path.lexists(os.path.join(tree, name))}
    size = sum(sizes.values())
    disk = os.statvfs(repo)
    shares = trash.mounts()[trash.holding(repo)] in ("btrfs", "xfs", "bcachefs")     # These copy without using new space.
    spare = min(256 * 10**6, disk.f_blocks * disk.f_frsize // 20)                    # A full disk stops far more than this copy.
    free = disk.f_bavail * disk.f_frsize
    if size and not shares and size + spare > free:
        raise ValueError(f"The ignored files need {human(size)} and only {human(free)} is free. Free some space or copy less. {CHOOSE}")
    if size > LARGE:
        report.say(f"Copying {human(size)} of ignored files ({', '.join(sizes)})")
    return sizes


def _written(pid):
    try:
        return int(re.search(r"wchar: (\d+)", Path(f"/proc/{pid}/io").read_text())[1])
    except (OSError, TypeError):
        return 0


def _cp(source, part, hear):
    """Plain `cp`: it never follows a link and shares blocks where it can. Waiting for the disk after every few files was measured to
    hold up other programs' writes six times longer than leaving that to the kernel (12,000 files on ext4)."""
    if os.path.lexists(part):       # From a copy that was killed. It may hold read-only folders.
        subprocess.run(["chmod", "-R", "u+rwX", part], stderr=subprocess.DEVNULL)
    args = ["cp", "-RPT", "--reflink=auto", "--preserve=mode,timestamps", "--remove-destination", source, part]
    with subprocess.Popen(args, stdin=subprocess.DEVNULL, stderr=subprocess.PIPE, text=True, errors="replace") as cp:
        try:
            while True:
                try:
                    _, err = cp.communicate(timeout=0.2)
                    break
                except subprocess.TimeoutExpired:
                    hear(_written(cp.pid))
        except BaseException:
            cp.kill()
            raise
    if cp.returncode:
        raise ValueError((err.strip().splitlines() or ["cp stopped early"])[-1])


def copy(repo, tree, sizes, report):
    """Each path is filled in a folder of ours inside the checkout, then renamed into place whole. A kill leaves the folder for `finish`."""
    stage = os.path.join(tree, STAGE)
    for name, size in sizes.items():
        source, target = os.path.join(repo, name), os.path.join(tree, name)
        if not _ignored(tree, name, os.path.isdir(source)) or os.path.realpath(os.path.dirname(target)) != os.path.dirname(target):
            report.say(f"Left out {name!r}: this branch does not ignore it. Copy it yourself if you need it")
            continue
        part = os.path.join(stage, hashlib.sha256(os.fsencode(name)).hexdigest()[:16])
        os.makedirs(stage, mode=0o700, exist_ok=True)
        _cp(source, part, lambda n: setattr(report, "label", f"Copying {name}, {human(n)} of {human(size)}"))
        os.makedirs(os.path.dirname(target), exist_ok=True)
        mode = os.stat(part).st_mode
        if os.path.isdir(part):
            os.chmod(part, 0o700)           # A read-only folder cannot move.
        try:
            trash.rename_new(part, target)
            os.chmod(target, mode)
        except FileExistsError:
            report.say(f"Kept the {name!r} that was already there")
    if os.path.isdir(stage):
        try:
            os.rmdir(stage)        # Works only when empty.
        except OSError:
            report.say(f"A copy nobody needs is left in {stage}. Delete it if you like")
