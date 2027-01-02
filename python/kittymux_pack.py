"""A branch with its uncommitted work, as one file another computer can unpack (assets/remote/unpack.sh). No kitty imports.

Nothing is written into the repository: no object, index, ref, lock or log. Git reads it through a git folder of OUR OWN under kirX's
state folder, with our own index, objects and settings, so no filter, hook or helper of the person's or the repository's can run. The steps that write objects do not even see the
repository's own ones (`alone`): git sets the time of an object it finds there already.
A pack that is killed leaves only that private folder, which the next one removes.

What goes: this branch's history, what is staged, what is changed, and new files git does not ignore.
What stays: ignored files, other branches, stashes, `.git/config` (a token inside a remote's address stays with it), submodules,
and every version of a file that by its name or its words holds a secret, unless that very version is already committed.

An agent may be writing meanwhile, so a path that was looked at proves nothing about what git read a moment later. First git reads
the files into the private folder (`_capture`); then the captured OBJECTS are judged, with the rules as they are by then (`_judge`);
the two commits are made from what passed and nothing else. `pack()` says all of it, so a person can read it before it is sent.
"""
from __future__ import annotations

import contextlib
import errno
import hashlib
import os
import re
import shutil
import stat
import subprocess
import tempfile
from dataclasses import dataclass, field

TIMEOUT_S = 600
ROUNDS = 3                    # an agent may be writing: a file that changed while it was read is read again this often
SCAN_MAX = 4 * 1024 * 1024    # of a larger file only this much is searched for keys, and it is named
PIECE = 1024 * 1024           # of a file that stays, which is hashed whole
LOOK_MAX = 1_000_000          # files and folders of the project that are looked at, by name
WHO = {f"GIT_{role}_{what}": value for role in ("AUTHOR", "COMMITTER") for what, value in (("NAME", "kirx"), ("EMAIL", "kirx@localhost"))}

# File names, as patterns. No such list is ever complete: what protects is that the report names every new file that goes.
SECRET_NAMES = """
    *.env *.env.* *.pem *.key *.p12 *.pfx *.ppk *.jks *.keystore *.kdbx id_rsa* id_dsa* id_ecdsa* id_ed25519*
    .npmrc .yarnrc.yml .pypirc .netrc _netrc .git-credentials .htpasswd .pgpass .vault-token .vault_pass* credentials
    credentials.json credentials.toml credentials.y*ml secret.y*ml secrets.y*ml secrets.json secrets.toml secrets.txt service-account*.json
    service_account*.json client_secret*.json kubeconfig *.tfvars terraform.tfvars.json *.tfstate *.tfstate.*
""".split()
_SECRET_NAME = re.compile("|".join(re.escape(x).replace(r"\*", ".*") for x in SECRET_NAMES), re.S)
SECRET_PATHS = (".aws/config", ".docker/config.json")
SAMPLES = (".env.example", ".env.sample", ".env.template")      # these very names and no other: `.env.example.com` is a real one
SECRET_WORDS = re.compile(
    rb"-----BEGIN [A-Z ]*PRIVATE KEY(?: BLOCK)?-----|\b(?:AKIA|ASIA)[0-9A-Z]{16}\b|\bgh[pousr]_[A-Za-z0-9]{30,}|\bgithub_pat_[A-Za-z0-9_]{30,}"
    rb"|\bglpat-[\w-]{20,}|\bsk-[A-Za-z0-9_-]{24,}|\b[sr]k_live_[A-Za-z0-9]{16,}|\bsbp_[a-z0-9]{24,}|\bxox[abprs]-[\w-]{12,}|\bAIza[\w-]{35}|\bnpm_[A-Za-z0-9]{36}"
    rb"|[a-z][a-z0-9+.-]*://[^\s/:@'\"]*:[^\s/@'\"{}$<>]{6,}@(?!localhost|127\.)")
WIDE = re.compile(rb"(?:[ -~]\0){11}")                # words in UTF-16, either way around; the shortest key above is 12 letters
NO_ROOM = "This computer has no room for the copy."
FULL = re.compile("No space left|Out of diskspace|quota exceeded", re.I)        # a full disk, in the words of git and of the system


# The only settings of theirs that git gets: how it reads files, ignore rules and attributes. None of them names a program.
SETTINGS = {f"core.{x}" for x in """autocrlf eol excludesfile attributesfile ignorecase precomposeunicode symlinks filemode trustctime checkstat
    protecthfs protectntfs bigfilethreshold sparsecheckout sparsecheckoutcone""".split()} | {"sparse.expectfilesoutsideofpatterns"}
OURS = {"core.ignorecase": "false", "core.precomposeunicode": "false", "core.symlinks": "true", "core.filemode": "true",     # not as the disk of our folder is
        "core.splitindex": "false", "core.untrackedcache": "false"}
RAW_FILTERS = ("lfs", "nbstripout")     # what these hide from git is size or noise. Any other may hide a secret: git-crypt, age, sops


class CannotPack(Exception):
    """One sentence for the person. Nothing was made."""


@dataclass
class Pack:
    top: str = ""                                       # the project's own folder; the one that was asked for may be inside it
    branch: str = ""                                    # "" when no branch is checked out
    head: str = ""                                      # "" before the first commit
    changes: int = 0                                    # files that differ from the last commit and go
    new: list = field(default_factory=list)             # those of them that the last commit does not have
    bytes: int = 0
    stays: list = field(default_factory=list)           # (path, why): not in the file
    goes: list = field(default_factory=list)            # (path, why): in the file, and a person may want to know
    moving: list = field(default_factory=list)          # still changing after ROUNDS: send again once the agent has stopped


def secret_name(path: str) -> bool:
    *folders, name = path.lower().split("/")
    if any(x.startswith(".env") and x not in SAMPLES for x in (*folders, name)):
        return True
    was = re.sub(r"(\.bak|\.old|\.orig|~)+$", "", name)            # a backup of it holds the same
    return name not in SAMPLES and bool(_SECRET_NAME.fullmatch(was)) or "/".join((*folders[-1:], was)) in SECRET_PATHS


def can_arrive(name: str) -> bool:
    """Can a folder of this name be made in the home of the other computer? unpack.sh has the same rule. `.ssh` would decide who may
    log in, and `.kirx-unpack-` is what the script calls its own folders, which it deletes."""
    return not re.fullmatch(r"(?is)|-.*|\.|\.\.|\.git|\.ssh|\.kirx-unpack-.*|.*[/\n].*", name)


def _split(out: bytes) -> list[str]:
    return [os.fsdecode(x) for x in out.split(b"\0") if x]


def _joined(paths) -> bytes:
    return b"".join(os.fsencode(p) + b"\0" for p in paths)


class _Git:
    """The source repository, read only, with everything git would like to write sent to `tmp`."""

    def __init__(self, folder: str, tmp: str):
        self.tmp = tmp
        self.objects = os.path.join(tmp, "objects")
        os.makedirs(os.path.join(self.objects, "pack"))
        self.env = {k: v for k, v in os.environ.items() if not k.startswith("GIT_") or k.startswith("GIT_CONFIG_GLOBAL")}
        self.env.update(WHO, GIT_OPTIONAL_LOCKS="0", GIT_TERMINAL_PROMPT="0", GIT_NO_LAZY_FETCH="1", GIT_NO_REPLACE_OBJECTS="1", LC_ALL="C")
        self.cwd = folder
        try:
            out = self("rev-parse", "--path-format=absolute", "--show-toplevel", "--git-common-dir", "--absolute-git-dir", "--show-object-format", "--is-shallow-repository").split(b"\n")
        except _Failed as e:
            out = []
            if "dubious ownership" in e.args[2]:
                raise CannotPack("This project belongs to somebody else, and git reads it only when it is in your safe.directory setting.") from None
        if len(out) != 6:                                   # more: a folder name of two lines
            raise CannotPack("Git cannot read this folder as a project.")
        self.top, self.common, self.dir, self.kind, shallow = (os.fsdecode(x) for x in out[:5])
        self.cwd, self.shallow = self.top, shallow == "true"
        self.head = self("rev-parse", "-q", "--verify", "HEAD^{commit}", ok=(0, 1)).decode().strip()
        self.branch = os.fsdecode(self("symbolic-ref", "-q", "HEAD", ok=(0, 1)).strip()).removeprefix("refs/heads/")      # git's short name changes with the tags
        self.own()

    def own(self) -> None:
        """From here on git has a folder of our own for its own, and the project only as files. What the person or the repository sets up to
        run, a hook, a clean filter (git-lfs's writes into .git), a program that checks signatures, is not in its settings, whenever it was
        set up. The ignore rules and attributes of their git folder are read where they are: they may change, and run nothing."""
        pairs = OURS | {key: value if given else "true" for key, given, value in (x.partition("\n") for x in _split(self("config", "--list", "-z"))) if key in SETTINGS}
        self.env.update(GIT_CONFIG_GLOBAL="/dev/null", GIT_CONFIG_SYSTEM="/dev/null", GIT_CONFIG_NOSYSTEM="1", GIT_CONFIG_COUNT=str(len(pairs)))
        for i, (key, value) in enumerate(pairs.items()):
            self.env[f"GIT_CONFIG_KEY_{i}"], self.env[f"GIT_CONFIG_VALUE_{i}"] = key, value
        own = os.path.join(self.tmp, "own")
        self("init", "-q", "--template=", f"--object-format={self.kind}", own)
        own = os.path.join(own, ".git")
        self.env.update(GIT_DIR=own, GIT_WORK_TREE=self.top, GIT_OBJECT_DIRECTORY=self.objects,
                        GIT_ALTERNATE_OBJECT_DIRECTORIES=self._quoted(os.path.join(self.common, "objects")))
        os.mkdir(os.path.join(own, "info"))
        for where, name in ((self.common, "exclude"), (self.common, "attributes"), (self.dir, "sparse-checkout")):
            os.symlink(os.path.join(where, "info", name), os.path.join(own, "info", name))
        self.snapshot(own)

    def snapshot(self, own: str) -> None:
        """A copy of the index: merely reading a split or a sparse one sets file times in .git."""
        copy = os.path.join(own, "index")
        try:
            shutil.copy2(os.path.join(self.dir, "index"), copy)         # with its time: git compares files with it
        except FileNotFoundError:
            return                                                      # nothing staged, ever
        shared = [x for x in os.listdir(self.dir) if x.startswith("sharedindex.")]
        for name in shared:
            shutil.copy2(os.path.join(self.dir, name), own)
        if shared:
            self("update-index", "--no-split-index", "--force-write-index", alone=True)
        with open(copy, "rb") as f:
            if b"sdir\0\0\0\0" not in f.read():                        # the mark of a sparse index
                return
        listed = _split(self("-c", "index.sparse=true", "ls-files", "--sparse", "--stage", "-z", alone=True))
        folders = {x.split(" ")[1] for x in listed if x.startswith("040000 ")}
        if folders:                                                     # git writes trees to open it up: it gets copies of them
            inner = (x for f in folders for x in _split(self("ls-tree", "-r", "-t", "-d", "-z", f)))
            _borrow(self, folders | {x.split("\t")[0].split(" ")[2] for x in inner})
            self("update-index", "--force-write-index", alone=True)

    @staticmethod
    def _quoted(path: str) -> str:
        """An alternates entry: a path with a colon or a quote would end early."""
        return '"' + path.replace("\\", "\\\\").replace('"', '\\"') + '"' if set(path) & set(':"\n') else path

    def start_of(self, oid: str) -> bytes:
        """The first SCAN_MAX bytes of an object."""
        with subprocess.Popen(["git", "cat-file", "blob", oid], cwd=self.cwd, env=self.env, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL) as r:
            words = r.stdout.read(SCAN_MAX)
            r.kill()
        if not words:
            raise _Failed("read", 1, "missing")
        return words

    def __call__(self, *args, feed: bytes = b"", ok=(0,), index: str = "", alone: bool = False) -> bytes:
        env = self.env | ({"GIT_INDEX_FILE": index} if index else {}) | ({"GIT_ALTERNATE_OBJECT_DIRECTORIES": ""} if alone else {})
        try:
            r = subprocess.run(["git", *args], cwd=self.cwd, env=env, input=feed, capture_output=True, timeout=TIMEOUT_S)
        except subprocess.TimeoutExpired:
            raise CannotPack("Git took longer than ten minutes.") from None
        except OSError:
            raise CannotPack("Git is not installed, or the folder is gone.") from None
        if r.returncode not in ok:
            full = shutil.disk_usage(self.tmp).free < 65536         # git does not always say so: "unable to write new index file"
            raise _Failed(args[0], r.returncode, "No space left" if full else r.stderr.decode("utf-8", "replace"))
        return r.stdout


class _Failed(Exception):
    """A git command failed; its words stay out of what the person sees (they can hold a remote's address)."""


def _busy(git: _Git) -> None:
    for name, words in (("MERGE_HEAD", "the merge"), ("rebase-merge", "the rebase"), ("rebase-apply", "the rebase"),
                        ("CHERRY_PICK_HEAD", "the cherry-pick"), ("REVERT_HEAD", "the revert")):
        if os.path.lexists(os.path.join(git.dir, name)):
            raise CannotPack(f"Finish {words} first.")


def _state(top: str, path: str):
    """What tells that a file was written to, or None when there is none at that path."""
    try:
        st = os.lstat(os.path.join(top, path))
    except (OSError, ValueError):
        return None
    return st.st_mode, st.st_size, st.st_mtime_ns, st.st_ctime_ns, st.st_ino


def _readable(top: str, path: str) -> bool:
    full = os.path.join(top, path)
    try:
        mode = os.lstat(full).st_mode
    except OSError:
        return False
    return stat.S_ISLNK(mode) or stat.S_ISREG(mode) and os.access(full, os.R_OK)


def _leads_to(path: str, links: dict) -> str | None:
    """Where this link, followed inside a tree with these `links` ({path: target}), leads, or None when that is out of the project. An
    absolute one always leads out there, also when it points into the project here."""
    at, todo, hops = path.split("/")[:-1], links[path].split("/"), 0
    if links[path].startswith("/"):
        return None
    while todo:
        name = todo.pop(0)
        if name == "..":
            if not at:
                return None
            at.pop()
        elif name not in ("", "."):
            at.append(name)
            target = links.get("/".join(at))
            if target is not None:
                hops += 1
                if target.startswith("/"):
                    return None
                if hops > 40:
                    return path                         # a circle: it leads nowhere
                at.pop()
                todo = target.split("/") + todo
    return "/".join(at)


@contextlib.contextmanager
def private(state_dir: str):
    """A folder of our own, and the ones of packs that were killed gone."""
    base = os.path.join(state_dir, "pack-tmp")
    os.makedirs(base, mode=0o700, exist_ok=True)
    for name in os.listdir(base):
        pid = name.split("-", 1)[0]
        if pid.isdigit() and not _alive(int(pid)):
            shutil.rmtree(os.path.join(base, name), ignore_errors=True)
    tmp = tempfile.mkdtemp(prefix=f"{os.getpid()}-", dir=base)
    try:
        yield tmp
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


def _alive(pid: int) -> bool:
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except OSError:
        pass
    return True


def pack(folder: str, out: str, state_dir: str) -> Pack:
    """Write `folder`'s project to the file `out` (0600, complete or not there), or to none when that is "": then it is only looked at.
    Raises CannotPack with the reason."""
    try:
        with private(state_dir) as tmp:
            return _pack(_Git(folder, tmp), out)
    except OSError as e:
        raise CannotPack(NO_ROOM if e.errno in (errno.ENOSPC, errno.EDQUOT) else "The copy could not be written.") from None
    except _Failed as e:
        step, _code, words = e.args
        if FULL.search(words):
            raise CannotPack(NO_ROOM) from None
        if "missing" in words or "bad object" in words or "unable to read" in words or "not a tree object" in words:
            raise CannotPack("Part of this project was never downloaded, so it cannot be copied whole.") from None
        raise CannotPack(f"Git could not {step.replace('-', ' ')} here.") from None


def _pack(git: _Git, out: str) -> Pack:
    p = Pack(git.top, git.branch, git.head)
    if not can_arrive(os.path.basename(git.top)):
        raise CannotPack("This folder's name cannot be used on another computer.")
    _busy(git)
    committed = _tree(git, p.head)
    staged = _staged(git)
    filters = _filters(git, staged, "--cached")
    index = os.path.join(git.tmp, "index")
    _fill(git, index, staged)
    before = _closed(git)
    work, held, p.moving = _capture(git, index, staged, filters)
    staged, work = _judge(git, p, index, committed, staged, work, held, filters, before)
    _fill(git, index, staged)
    c_staged = _commit(git, index, p.head, "staged")
    _fill(git, index, work)
    c_work = _commit(git, index, c_staged, "work")

    p.new = sorted(x for x, (mode, _oid) in (staged | work).items() if x not in committed and mode != "160000")
    p.goes += [(path, "other line ends") for path in _unix_ends(git, {x: work[x] for x in p.new if x in work and x not in filters})]
    p.goes += [(path, "committed") for path in sorted(committed) if secret_name(path)]
    if git.shallow:                                     # its older commits were never downloaded: a pack of them would not open
        p.goes.append(("", "only the last version"))
    elif p.head:
        p.goes += [(path, "in the history") for path in _once_committed(git, p.head, committed)]
    p.goes += [(path, "link to outside") for path in sorted(_outward(git, committed) | _outward(git, staged) | _outward(git, work))]
    same = {x for x, f in filters.items() if f in RAW_FILTERS} - _changed(git).keys()
    names = {x for a, b in ((p.head, c_staged), (c_staged, c_work)) for x in _differ(git, a, b)}
    p.changes = len(names - {x for x in same if staged.get(x) == committed.get(x)})
    _bundle(git, p, out, c_staged, c_work)
    return p


def _differ(git: _Git, a: str, b: str) -> list:
    return _split(git("diff-tree", "-r", "--no-renames", "--no-commit-id", "--name-only", "-z", *((a, b) if a else ("--root", b))))


def _tree(git: _Git, head: str) -> dict:
    """{path: (mode, object)} of the last commit."""
    got = {}
    for line in _split(git("ls-tree", "-r", "-z", "--full-tree", head)) if head else ():
        meta, path = line.split("\t", 1)
        mode, _kind, oid = meta.split(" ")
        got[path] = mode, oid
    return got


def _entries(git: _Git, index: str = "") -> dict:
    """An index as {path: (mode, object)}. Read as text, so a split, sparse or cached one is all the same."""
    got = {}
    for line in _split(git("ls-files", "--stage", "-z", index=index)):
        meta, path = line.split("\t", 1)
        mode, oid, stage = meta.split(" ")
        if stage != "0":
            raise CannotPack("Resolve the conflicts first.")
        got[path] = mode, oid
    return got


def _staged(git: _Git) -> dict:
    promised = {path for path, letter in _changed(git).items() if letter == "A"}       # `git add -N`: a promise, not a staged file
    return {path: entry for path, entry in _entries(git).items() if path not in promised}


def _sizes(git: _Git, oids) -> dict:
    sizes = dict(x.split() for x in git("cat-file", "--batch-check=%(objectname) %(objectsize)", feed="".join(f"{x}\n" for x in oids).encode()).decode().splitlines())
    if any(not size.isdigit() for size in sizes.values()):
        raise _Failed("read", 1, "missing")
    return {oid: int(size) for oid, size in sizes.items()}


def _contents(git: _Git, oids):
    """(object, its bytes, were those all) for each of them. Of one larger than SCAN_MAX only the beginning."""
    batch, full = [], 0
    for oid, size in [*_sizes(git, oids).items(), ("", 0)]:
        if size > SCAN_MAX:
            yield oid, git.start_of(oid), False
            continue
        if batch and (not oid or full > 8 * SCAN_MAX):
            out, at = git("cat-file", "--batch", feed="".join(f"{x}\n" for x in batch).encode()), 0
            while at < len(out):                        # "<object> blob <size>\n", the words, "\n"
                start = out.index(b"\n", at) + 1
                name, _kind, length = out[at:start].decode().split()
                at = start + int(length) + 1
                yield name, out[start:at - 1], True
            batch, full = [], 0
        batch.append(oid)
        full += size


def _links(git: _Git, entries: dict) -> dict:
    """{path: target} of the links in this tree."""
    of = {path: oid for path, (mode, oid) in entries.items() if mode == "120000"}
    to = {oid: os.fsdecode(words) for oid, words, _all in _contents(git, set(of.values()))} if of else {}
    return {path: to[oid] for path, oid in of.items()}


def _outward(git: _Git, entries: dict) -> set:
    """The links of this tree that lead out of the project."""
    links = _links(git, entries)
    return {path for path in links if _leads_to(path, links) is None}


def _behind(git: _Git, entries: dict) -> set:
    """What the links with a secret's name lead to in this tree, as `_inside` wants it: a file, or a folder with all that is in it."""
    links = {x: os.path.relpath(to, os.path.dirname(os.path.join(git.top, x))) if to.startswith(git.top + "/") else to for x, to in _links(git, entries).items()}
    return {x for path in links if secret_name(path) for to in [_leads_to(path, links)] if to for x in (to, to + "/")}


def _overlooked(git: _Git) -> list:
    """Files git was told to pretend are unchanged (`skip-worktree`, `assume-unchanged`), often to keep a local value out of a commit."""
    tags = (x.split(" ", 1) for x in _split(git("ls-files", "-v", "-z")))
    return [path for tag, path in tags if (tag == "S" or tag.islower()) and _state(git.top, path) is not None]


def _filters(git: _Git, paths, *where: str, index: str = "", attr: str = "filter") -> dict:
    """{path: filter} for files git does not store the way they are on disk (git-lfs, git-crypt)."""
    out = _split(git("check-attr", *where, "-z", "--stdin", attr, feed=_joined(paths), index=index))
    return {path: value for path, _, value in zip(out[::3], out[1::3], out[2::3]) if value not in ("unspecified", "unset", "set")}


def _fill(git: _Git, index: str, entries: dict) -> None:
    feed = b"".join(f"{mode} {oid} 0\t".encode() + os.fsencode(path) + b"\0" for path, (mode, oid) in entries.items())
    git("read-tree", "--empty", index=index)
    git("update-index", "-z", "--replace", "--index-info", feed=feed, index=index)


def _commit(git: _Git, index: str, parent: str, name: str) -> str:
    tree = git("write-tree", "--missing-ok", index=index, alone=True).decode().strip()
    return git("commit-tree", tree, *(("-p", parent) if parent else ()), "-m", name).decode().strip()


def _changed(git: _Git) -> dict:
    """{path: letter} of tracked files whose file is not what is staged. Files left out on purpose (sparse checkout) are not among them."""
    parts = _split(git("diff-files", "--raw", "--no-renames", "--ignore-submodules=all", "-z"))
    return {path: meta.rsplit(" ", 1)[-1][:1] for meta, path in zip(parts[::2], parts[1::2])}


def _capture(git: _Git, index: str, staged: dict, filters: dict) -> tuple[dict, dict, list]:
    """Read what is on disk into the private index, over what is staged: (its entries, {path: why it was not read}, what never settled).

    Each lap looks at every file's state BEFORE it is read, and the next lap compares: one written to meanwhile is read again. One
    that never settles is left as it was staged: half a file never goes. Nothing here decides what may leave; `_judge` does."""
    raw, over, done = {x for x, f in filters.items() if f in RAW_FILTERS}, dict.fromkeys(_overlooked(git), "git overlooks its changes"), {}
    for lap in range(ROUNDS + 1):
        changed = _changed(git)
        gone = {x for x, letter in changed.items() if letter == "D"}
        look = {*changed, *raw, *_split(git("ls-files", "-o", "--exclude-standard", "-z"))} - gone - over.keys()
        rules, held, todo = _filters(git, look), dict(over), {}
        for path in look:
            now = _state(git.top, path)
            why = "" if now is None else _barred(git.top, path, filters.get(path), rules.get(path))
            if why:
                held[path] = why
            elif now is not None and done.get(path) != now:
                todo[path] = now
        if lap == ROUNDS or not todo:
            break
        todo = _take(git, index, staged, todo, lap == ROUNDS - 1)
        done.update(todo)
    work = _entries(git, index)
    for path in done.keys() - look:                     # put back as it was, ignored or gone after it was read
        _back(work, staged, path)
    for path in gone:
        work.pop(path, None)
    held.update(dict.fromkeys(look & done.keys() - work.keys() - todo.keys(), "git refuses its name"))      # `.GIT`, `git~1`: it says so and goes on
    for path in {*held, *todo}:
        _back(work, staged, path)
    return work, held, sorted(todo)


def _barred(top: str, path: str, *filters) -> str:
    """Why this file is not even read."""
    if path.endswith("/"):
        return "another project"
    if secret_name(path):
        return "secret"
    if {*filters} - {None, *RAW_FILTERS}:               # open on disk, perhaps closed in git: only git's own version may go
        return "changed by a git filter"
    return "" if _readable(top, path) else "cannot be read"


def _back(entries: dict, older: dict, path: str) -> None:
    """The older version of this file instead, or none."""
    if path in older:
        entries[path] = older[path]
    else:
        entries.pop(path, None)


def _judge(git: _Git, p: Pack, index: str, committed: dict, staged: dict, work: dict, held: dict, filters: dict, before: tuple) -> tuple[dict, dict]:
    """What may leave of the captured versions: the entries of both commits. Everything is decided from the objects themselves and
    from git's rules as they are now, after the last file was read; what it says in `p` is what it did."""
    staged, work = dict(staged), dict(work)
    tracked = set(_split(git("ls-files", "-z")))
    new = set(_split(git("ls-files", "-o", "--exclude-standard", "-z")))
    ignored = _split(git("ls-files", "-o", "-i", "--exclude-standard", "--directory", "-z"))
    out = set(ignored)
    for path in [x for x in work if x not in tracked and (x not in new or _inside(x, out))]:
        del work[path]                                  # ignored, deleted or in a project of its own by now
    stays = {x: why for x, why in held.items() if x in tracked or x in new}
    stays |= {x: "another project" for x in new if x.endswith("/")} | {x: "submodule" for x, (mode, _oid) in staged.items() if mode == "160000"}

    trees = {"staged": staged, "work": work}
    differ = {where: {x: e for x, e in entries.items() if e != committed.get(x) and e[0] != "160000"} for where, entries in trees.items()}
    paths = {x for entries in differ.values() for x in entries}
    rules = (filters, _filters(git, paths), _filters(git, paths, "--cached", index=index))
    closed = {x for x in paths if {r.get(x) for r in rules} - {None, *RAW_FILTERS}}
    keys, long, blank = _search(git, {oid for entries in differ.values() for _mode, oid in entries.values()})
    behind = _behind(git, staged) | _behind(git, work)

    def why_not(path: str, oid: str) -> str:
        return ("secret" if secret_name(path) else "changed by a git filter" if path in closed else "looks like a key" if oid in keys
                else "the same as a secret" if _inside(path, behind) else "")
    bad = {where: {x: why for x, (_mode, oid) in entries.items() if (why := why_not(x, oid))} for where, entries in differ.items()}
    # the same words or the same file under another name, staged or on disk, stay with the one that stays
    oids, files = _secrets(git, [*(x for x, why in stays.items() if not x.endswith("/") and why != "git refuses its name"), *(before[0].keys() - tracked), *bad["work"]])
    oids |= {differ[where][x][1] for where in trees for x in bad[where]} - blank
    oids -= {oid for _mode, oid in committed.values()}
    after = _closed(git)
    sure = after == before and {*after[1].values()} <= {"somebody else's"}      # one that changed held other words, and they may be in any file that was read by then
    for where, entries in differ.items():
        for path, (_mode, oid) in entries.items():
            if oid in oids or files.get(_file(git.top, path), path) != path:
                bad[where].setdefault(path, "the same as a secret")
            elif not sure:
                bad[where].setdefault(path, "not compared")
    for where, older in (("staged", committed), ("work", staged)):
        for path, why in bad[where].items():
            _back(trees[where], older, path)
            if stays.get(path, "key in the staged version") == "key in the staged version":
                stays[path] = "key in the staged version" if (where, why) == ("staged", "looks like a key") else why
    for path, why in stays.items():                     # an older version goes: say so
        if path in work:
            stays[path] = {"secret": "secret changes", "looks like a key": "key in the changes"}.get(why, why)
    stays = before[1] | after[1] | stays
    p.stays = list(stays.items()) + [(x, "ignored") for x in ignored if x not in stays]
    older = {x: committed[x][1] for entries in bad.values() for x in entries if x in committed and committed[x] in (staged.get(x), work.get(x))}
    found = _search(git, set(older.values()))[0]
    p.goes += [(path, "looks like a key") for path in sorted(older) if older[path] in found]
    p.goes += [(path, "too large to search") for path in sorted({x for e in (staged, work) for x in e if e[x][1] in long and e[x] != committed.get(x)})]
    return staged, work


def _inside(path: str, listed: set) -> bool:
    """Is this path one of these, or in a folder ("a/b/") that is?"""
    return path in listed or any(path[:i + 1] in listed for i, x in enumerate(path) if x == "/")


def _closed(git: _Git) -> tuple[dict, dict]:
    """The files that must stay whatever is in them, by name or by filter, ignored ones and those of projects inside too: ({path: its state},
    {path: why it could not be looked at}). A link counts with the file it leads to."""
    ours = _split(git("ls-files", "-c", "-o", "--exclude-standard", "-z"))
    found, shut = _named(git.top)
    found |= {x for x, name in _filters(git, ours).items() if name not in RAW_FILTERS and not x.endswith("/")}
    states = {x: (now, _state(git.top, os.path.realpath(os.path.join(git.top, x)))) for x in found if (now := _state(git.top, x))}
    return states, shut | {x: _whose(os.path.join(git.top, x)) for x in states if not _readable(git.top, x)}


def _named(top: str) -> tuple[set, dict]:
    """Every file in this folder with a secret's name, and {path: why} for what could not be looked at. Git would pass over a folder that is
    shut and say nothing."""
    found, seen, shut = set(), 0, []
    for at, dirs, files in os.walk(top, onerror=shut.append):
        if not os.access(at, os.X_OK):                  # its names can be read, and nothing else
            shut.append(PermissionError(errno.EACCES, "", at))
            dirs.clear()
        dirs[:] = [x for x in dirs if x != ".git"]
        seen += len(dirs) + len(files)
        if seen > LOOK_MAX:
            return found, {"": "too many files"}
        at = os.path.relpath(at, top)
        names = {os.path.normpath(os.path.join(at, x)): x in files for x in (*files, *dirs)}
        found |= {x for x, file in names.items() if secret_name(x) and (file or os.path.islink(os.path.join(top, x)))}
    return found, {os.path.relpath(e.filename, top) + "/": _whose(e.filename) for e in shut if not isinstance(e, (FileNotFoundError, NotADirectoryError))}


def _whose(path: str) -> str:
    """Why this could not be read. What is another user's (a container's data) was as shut to the person's own programs, so no copy of it can
    be in the project. Except in a folder they may go through: who knows a name in it can read that file."""
    try:
        st = os.lstat(path)
    except OSError:
        return "cannot be read"
    through = stat.S_ISDIR(st.st_mode) and os.access(path, os.X_OK)
    return "cannot be read" if st.st_uid == os.geteuid() or through else "somebody else's"


def _search(git: _Git, oids) -> tuple[set, set, set]:
    """(the objects with a key inside, the ones too large to search to the end, the ones that say nothing)."""
    keys, long, blank = set(), set(), set()
    for oid, words, whole in _contents(git, oids) if oids else ():
        if SECRET_WORDS.search(words) or WIDE.search(words) and SECRET_WORDS.search(words.replace(b"\0", b"")):
            keys.add(oid)
        if not whole:
            long.add(oid)
        elif not words.strip():
            blank.add(oid)
    return keys, long, blank


def _file(top: str, path: str, follow: bool = False):
    """Which file this is, whatever it is called: (device, file number), or None for a folder, a link or nothing."""
    try:
        st = os.stat(os.path.join(top, path), follow_symlinks=follow)
    except OSError:
        return None
    return (st.st_dev, st.st_ino) if stat.S_ISREG(st.st_mode) else None


def _secrets(git: _Git, paths: list) -> tuple[set, dict]:
    """What the files that stay hold, of any size, to know it again under another name: (the objects git would make of it, {file: path})."""
    oids, files = set(), {}
    for path in paths:
        file = _file(git.top, path, True)
        if file is None or file in files:
            continue
        files[file] = path
        with contextlib.suppress(OSError), open(os.path.join(git.top, path), "rb") as f:
            oids |= _objects(f, git.kind)
    return oids, files


def _objects(f, kind: str) -> set:
    """The names git gives the words of this file, as they are and with unix line ends. None when it says nothing."""
    size, ends, says = os.fstat(f.fileno()).st_size, 0, False
    for words in _pieces(f):
        ends += words.count(b"\r\n")
        says = says or bool(words.strip())
    got = set()
    for unix in (False, True) if ends else (False,):
        made = hashlib.new(kind, b"blob %d\0" % (size - ends * unix))
        for words in _pieces(f):
            made.update(words.replace(b"\r\n", b"\n") if unix else words)
        got.add(made.hexdigest())
    return got if says else set()


def _unix_ends(git: _Git, entries: dict) -> list:
    """Which of these files have Windows line ends here and will not have them there: git took them out, and no rule that goes along puts them back."""
    sizes = _sizes(git, {oid for _mode, oid in entries.values()}) if entries else {}
    other = {x: oid for x, (_mode, oid) in entries.items() if (now := _state(git.top, x)) and now[1] != sizes[oid]}
    back, got = _filters(git, other, attr="eol"), []
    for path, oid in other.items():
        with contextlib.suppress(OSError), open(os.path.join(git.top, path), "rb") as f:
            if back.get(path) != "crlf" and oid in _objects(f, git.kind):
                got.append(path)
    return got


def _pieces(f):
    """The whole file, a piece at a time, and no line end cut in two."""
    f.seek(0)
    while words := f.read(PIECE):
        while words.endswith(b"\r") and (more := f.read(1)):
            words += more
        yield words


def _take(git: _Git, index: str, staged: dict, todo: dict, last: bool) -> dict:
    """Read these files into the private index, and give back the ones it has now.

    Git reads all of them or none: one that was cut short under it, or became a folder, is put aside so that the rest still go. The
    next lap looks at it again. A failure while nothing moved is git's own, and after the last lap it is the answer."""
    while todo:
        try:
            _borrow(git, {staged[x][1] for x in staged if x in todo or x.endswith(".gitattributes")})
            git("update-index", "-z", "--add", "--remove", "--replace", "--stdin", feed=_joined(todo), index=index, alone=True)
            break
        except _Failed as e:
            still = {x: was for x, was in todo.items() if _state(git.top, x) == was}
            if FULL.search(e.args[2]) or last and len(still) == len(todo):
                raise
            with contextlib.suppress(FileNotFoundError):
                os.unlink(index + ".lock")              # git that died of a file cut short under it leaves this
            todo = still if len(still) < len(todo) else {}
    return todo


def _borrow(git: _Git, blobs: set) -> None:
    """Copy these into our own store: git looks at a file's staged version, and at .gitattributes, to decide about line ends."""
    if blobs:
        git("pack-objects", "-q", os.path.join(git.objects, "pack", "pack"), feed="\n".join(blobs).encode())


def _once_committed(git: _Git, head: str, committed: dict) -> list:
    """Secret-looking files an earlier commit of this branch has and the last one does not. History goes whole, so these go too.
    `-c`: one that only a merge brought counts as well."""
    names = set(_split(git("log", "--format=", "--name-only", "-c", "--no-renames", "-z", head)))
    return sorted({n.lstrip("\n") for n in names if secret_name(n)} - committed.keys())


def _bundle(git: _Git, p: Pack, out: str, c_staged: str, c_work: str) -> None:
    """One file with the branch and our two commits."""
    head = p.head
    if git.shallow:
        head = _rebuilt(git, p.head, "")
        c_staged = _rebuilt(git, c_staged, head)
        c_work = _rebuilt(git, c_work, c_staged)
    refs = {"refs/kirx/staged": c_staged, "refs/kirx/work": c_work}
    if head:
        refs["refs/kirx/head"] = head
    if p.branch:                                        # before the first commit there is no branch yet, only its name
        refs[f"refs/heads/{p.branch}" if head else f"refs/kirx/unborn/{p.branch}"] = head or c_work
    for name, oid in refs.items():
        git("update-ref", name, oid)
    made, part = os.path.join(git.tmp, "bundle"), out + ".part"        # git's lock file goes with our folder when this is killed
    git("bundle", "create", "-q", made, *refs)
    p.bytes = os.path.getsize(made)
    if not out:
        return
    try:
        with open(os.open(part, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600), "wb") as to, open(made, "rb") as it:
            os.fchmod(to.fileno(), 0o600)
            shutil.copyfileobj(it, to)
        os.replace(part, out)
    finally:
        with contextlib.suppress(OSError):
            os.unlink(part)


def _rebuilt(git: _Git, commit: str, parent: str) -> str:
    return git("commit-tree", f"{commit}^{{tree}}", *(("-p", parent) if parent else ()), "-m", "kirx").decode().strip() if commit else ""
