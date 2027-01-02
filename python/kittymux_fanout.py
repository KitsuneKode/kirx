"""kittymux fanout — one task, several agents, each in its own git worktree (no kitty imports; unit-tested against real git repositories).

`create` makes `<repo>/.worktrees/<name>-<agent>` on a new branch `<name>-<agent>` from one base commit for every agent, all-or-nothing (a failure removes what it made). The fan-out is
recorded in the state dir so `compare` can later say what each agent did relative to that base (committed or not: it diffs the base tree against each worktree's current tree through
kittymux_changes, never writing into the repositories), and `clean` can remove exactly what `create` made.
"""

from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import tempfile
import time

import kittymux_changes as C

NAME_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9._-]{0,40}$")
KEEP = 50
TASK_FILE = ".kirx/task.md"


def _git(args: list[str], cwd: str, timeout: float = 60.0, data: bytes | None = None, **more) -> tuple[int, str, str]:
    env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_")}
    env.update({"GIT_TERMINAL_PROMPT": "0", "GIT_PAGER": "cat", "LC_ALL": "C", **more})
    try:
        r = subprocess.run(["git", "-c", "core.fsmonitor=false", "-c", "gc.auto=0", "-c", "maintenance.auto=false", *args], cwd=cwd, env=env,
                           capture_output=True, timeout=timeout, **({"stdin": subprocess.DEVNULL} if data is None else {"input": data}))
    except (OSError, subprocess.SubprocessError) as e:
        return 1, "", str(e)
    return r.returncode, r.stdout.decode("utf-8", "replace").strip(), r.stderr.decode("utf-8", "replace").strip()


def main_repo(cwd: str) -> str | None:
    """The MAIN checkout of the repository around `cwd` (a linked worktree's toplevel is the worktree itself), else None."""
    if not cwd or not os.path.isdir(cwd):
        return None
    rc, out, _ = _git(["rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir"], cwd)
    lines = out.split("\n")
    if rc != 0 or len(lines) < 2:
        return None
    top, common = lines[0], lines[1]
    return os.path.dirname(common) if os.path.basename(common) == ".git" and os.path.isdir(os.path.dirname(common)) else top


def resolve_base(repo: str, ref: str | None) -> str | None:
    ref = (ref or "HEAD").strip()
    if not ref or ref.startswith("-") or any(c in ref for c in "\0\n"):
        return None
    rc, out, _ = _git(["rev-parse", "--verify", "-q", f"{ref}^{{commit}}"], repo)
    return out if rc == 0 and re.fullmatch(r"[0-9a-f]{40,64}", out) else None


def valid_branch(name: str, repo: str) -> bool:
    return _git(["check-ref-format", "--branch", name], repo)[0] == 0 and not name.startswith("-")


def plan(repo: str, name: str, agents: list[str]) -> list[dict]:
    return [{"agent": a, "branch": f"{name}-{a}", "path": os.path.join(repo, ".worktrees", f"{name}-{a}")} for a in agents]


def _exclude_worktrees(repo: str) -> None:
    """Keep `.worktrees/` out of `git status` through the repository's local exclude file (not a tracked .gitignore) — the same convention as `mux-agent-new`."""
    rc, common, _ = _git(["rev-parse", "--path-format=absolute", "--git-common-dir"], repo)
    if rc != 0:
        return
    path = os.path.join(common, "info", "exclude")
    try:
        os.makedirs(os.path.dirname(path), exist_ok=True)
        existing = ""
        if os.path.exists(path):
            with open(path, encoding="utf-8") as f:
                existing = f.read()
        if ".worktrees/" not in existing.split():
            with open(path, "a", encoding="utf-8") as f:
                f.write(("" if existing.endswith("\n") or not existing else "\n") + ".worktrees/\n")
    except OSError:
        pass


def hand_over(path: str, prompt: str) -> bool:
    """Put the task in `.kirx/` in the agent's own worktree, where it may read without asking: a private file beside a .gitignore that ignores the whole folder, so git
    never shows it, `git add -A` skips it, and it goes with the worktree. False when it cannot be written, or the project has a `.kirx` of its own: then nothing is."""
    folder = os.path.join(path, os.path.dirname(TASK_FILE))
    try:
        os.mkdir(folder, 0o700)
    except OSError:
        return False
    try:
        for name, text in ((".gitignore", "*\n"), (os.path.basename(TASK_FILE), prompt + "\n")):
            fd = os.open(os.path.join(folder, name), os.O_WRONLY | os.O_CREAT | os.O_EXCL | os.O_NOFOLLOW, 0o600)
            with os.fdopen(fd, "w", encoding="utf-8") as f:
                f.write(text)
        return True
    except (OSError, UnicodeError):
        shutil.rmtree(folder, ignore_errors=True)
        return False


def create(repo: str, name: str, base: str, agents: list[str], *, base_ref: str = "HEAD") -> tuple[list[dict], str | None]:
    """Make the worktrees. All or nothing: returns (made, None) or ([], why) after removing whatever it had made. Refuses an existing path or branch (never reuses someone's work)."""
    items = plan(repo, name, agents)
    # Remember the named base even if the main checkout switches branches before cleanup.
    rc, target, err = _git(["rev-parse", "--symbolic-full-name", "--verify", "--end-of-options", base_ref.strip()], repo)
    if rc:
        return [], err or "cannot verify fanout base"
    for it in items:
        it["base_ref"] = target if target.startswith("refs/") else base
        if os.path.exists(it["path"]):
            return [], f"{it['path']} already exists (pick another --name)"
        rc, _, err = _git(["rev-parse", "--verify", "-q", f"refs/heads/{it['branch']}"], repo)
        if rc not in (0, 1):
            return [], err or "could not verify branch availability"
        if rc == 0:
            return [], f"branch {it['branch']} already exists (pick another --name)"
        if not valid_branch(it["branch"], repo):
            return [], f"'{it['branch']}' is not a valid branch name"
    _exclude_worktrees(repo)
    made: list[dict] = []
    for it in items:
        rc, _out, err = _git(["worktree", "add", "-q", "-b", it["branch"], it["path"], base], repo)
        if rc != 0:
            kept = [note for note in remove(repo, made, name=name) if note.startswith("kept")]
            detail = "; " + "; ".join(kept) if kept else ""
            return [], f"git could not create the worktree for {it['agent']}: {err.splitlines()[-1] if err else 'unknown error'}{detail}"
        made.append(it)
    return made, None


def _remove_one(repo: str, item: dict, force: bool, name: str | None) -> str | None:
    branch, path, agent = item["branch"], item["path"], item["agent"]
    expected = os.path.join(repo, ".worktrees", branch)
    if (not branch.endswith("-" + agent) or (name and branch != f"{name}-{agent}")
            or "/" in branch or path != expected or os.path.realpath(path) != expected
            or not valid_branch(branch, repo)):
        return "worktree path or branch does not match the fanout"
    ref = f"refs/heads/{branch}"
    rc, listing, err = _git(["worktree", "list", "--porcelain", "-z"], repo)
    if rc:
        return err or "cannot verify worktree registration"
    entries = [row.split("\0") for row in listing.split("\0\0")]
    entry = next((row for row in entries[1:] if row[0] == "worktree " + path), None)
    rc, tip, err = _git(["rev-parse", "--verify", "-q", ref], repo)
    if rc == 1 and not entry and not os.path.lexists(path):
        return None  # a previously completed item in a partial cleanup
    if rc or not entry or "branch " + ref not in entry or "HEAD " + tip not in entry:
        return err or "cannot verify registered worktree and branch ownership"
    # An old registration can outlive the checkout. Never remove a replacement directory.
    rc, identity, err = _git(["rev-parse", "--show-toplevel", "--path-format=absolute", "--git-common-dir",
                              "--symbolic-full-name", "HEAD"], path)
    if rc or identity.splitlines() != [path, os.path.join(repo, ".git"), ref]:
        return err or "worktree checkout no longer matches its registration"
    if not force:
        # Match git branch -d's merge target before removing even a clean worktree.
        rc, upstream, err = _git(["for-each-ref", "--format=%(upstream)", ref], repo)
        if rc:
            return err or "cannot verify upstream"
        # Older records have no named base. Check Git's deletion target as well,
        # so a checkout switch cannot strand a branch without its worktree.
        targets = [upstream] if upstream else [item.get("base_ref", "HEAD"), "HEAD"]
        for target in dict.fromkeys(targets):
            if not target or target.startswith("-") or target == ref:
                return "cannot verify merge target"
            rc, _, err = _git(["merge-base", "--is-ancestor", tip, target], repo)
            if rc:
                return err or "unmerged commits (merge first or use --force to discard)"
    rc, _, err = _git(["worktree", "remove", *(["--force"] if force else []), path], repo)
    if rc:
        return err or "could not remove worktree"
    rc, _, err = _git(["branch", "-D" if force else "-d", "--", branch], repo)
    if rc:
        return "worktree removed but branch deletion failed: " + (err or branch)
    return None


def remove(repo: str, items: list[dict], force: bool = False, *, name: str | None = None) -> list[str]:
    """Refuse ambiguous ownership even with force. Keep a diagnostic for every failed deletion."""
    notes = []
    for item in items:
        try:
            error = _remove_one(repo, item, force, name)
            label = f"{item['agent']} ({item['branch']})"
            notes.append(f"kept {label}: {error}" if error else f"removed {label}")
        except (KeyError, TypeError, ValueError, AttributeError, OSError):
            notes.append("kept item: invalid fanout record")
    return notes


# ── the record ────────────────────────────────────────────────────────────────
def _path(state_dir: str) -> str:
    return os.path.join(state_dir, "fanouts.json")


def load(state_dir: str) -> dict:
    try:
        fd = os.open(_path(state_dir), os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, encoding="utf-8") as f:
            data = json.load(f)
    except (OSError, ValueError):
        return {}
    return {k: v for k, v in data.items() if NAME_RE.match(str(k)) and isinstance(v, dict) and isinstance(v.get("agents"), list)} if isinstance(data, dict) else {}


def _store(state_dir, data):
    fd, tmp = tempfile.mkstemp(dir=state_dir, prefix=".fanouts-")
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as f:
            json.dump(data, f, separators=(",", ":"))
        os.replace(tmp, _path(state_dir))
    except BaseException:
        os.unlink(tmp)
        raise


def save(state_dir: str, name: str, repo: str, base: str, items: list[dict], now: float | None = None) -> None:
    os.makedirs(state_dir, mode=0o700, exist_ok=True)
    data = load(state_dir)
    data[name] = {"repo": repo, "base": base, "created": now if now is not None else time.time(), "agents": items}
    for k in sorted(data, key=lambda k: data[k].get("created", 0), reverse=True)[KEEP:]:
        del data[k]
    _store(state_dir, data)


def forget(state_dir: str, name: str) -> None:
    data = load(state_dir)
    if data.pop(name, None) is not None:
        _store(state_dir, data)


def compare(state_dir: str, rec: dict) -> list[dict]:
    """For each agent of a fan-out: what its worktree holds now relative to the base commit — `summary` (files / +add / −del, committed or not, untracked files included) or None when the
    worktree is gone or unreadable."""
    out = []
    for it in rec.get("agents", []):
        row = {"agent": it.get("agent"), "branch": it.get("branch"), "path": it.get("path"), "summary": None, "exists": os.path.isdir(it.get("path", ""))}
        if row["exists"]:
            snap = C.snapshot(it["path"], state_dir)
            base_tree = C._tree_of(it["path"], rec.get("base", ""), state_dir) if snap else None
            if snap and base_tree:
                row["summary"] = C.summarize(C.numstat(base_tree, snap["tree"], it["path"], state_dir))
        out.append(row)
    return out
