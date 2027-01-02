"""Read an action once into bounded memory. Review, hash and run those same bytes, and know the programs outside the folder they start."""
import functools
import hashlib
import json
import os
from pathlib import Path
import re
import shlex
import shutil
import stat
import tempfile
import tomllib

from kittymux_custom import KEY, valid_name
from .action_runner import unpack  # noqa: F401 (the same bytes, in the run's own folder)
from .common import STATE

MANIFEST = "action.toml"
MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 512
MAX_PROGRAM = 512 * 1024 * 1024   # above this a program is known by its size and dates, not by its bytes
# These run the file they are given, so that file is part of what you approve.
RUNNERS = {"sh", "bash", "zsh", "dash", "ksh", "fish", "nu", "python", "node", "bun", "deno", "ruby", "perl", "lua", "php"}


def root():
    config = Path(os.environ.get("XDG_CONFIG_HOME") or Path.home() / ".config")
    if not Path(STATE).is_absolute():
        raise ValueError("use an absolute kirX state directory")
    if not config.is_absolute():
        raise ValueError("use an absolute XDG_CONFIG_HOME")
    path = config / "kirx/actions"
    if path.parent.is_symlink() or path.is_symlink():
        raise ValueError(f"{path}:1: replace the symlink with a directory")
    return path


def starter(name):
    folder = root() / name
    try:
        folder.mkdir(mode=0o700, parents=True)
    except FileExistsError:
        raise ValueError(f"{folder}:1: choose another name or edit the existing action") from None
    (folder / MANIFEST).write_text(f'''title = "Hello from {name}"
run = ["python3", "hello.py"]
where = ["palette", "tab-menu"]
show = "quiet"
needs = []
''')
    (folder / "hello.py").write_text('''import json
import sys

ctx = json.load(sys.stdin)
print("Hello from", ctx["cwd"])
''')
    return folder


def atomic(path, text):
    path.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
    with tempfile.NamedTemporaryFile(dir=path.parent, mode="w", delete=False) as f:
        f.write(text)
    os.replace(f.name, path)


def snapshot(folder):
    # Never follow a directory entry between stat and open. In particular a
    # symlink, FIFO or device cannot make discovery read outside the tree or wait.
    files = {}
    total = 0

    def visit(fd, prefix, depth):
        nonlocal total
        if depth > 16:
            raise ValueError("reduce nesting to 16 levels")
        with os.scandir(fd) as entries:
            for entry in entries:
                if len(files) >= MAX_FILES:
                    raise ValueError(f"reduce the folder to {MAX_FILES} entries")
                name = prefix + entry.name
                mode = entry.stat(follow_symlinks=False).st_mode
                if stat.S_ISDIR(mode):
                    files[name] = (mode, None)
                    child = os.open(entry.name, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW, dir_fd=fd)
                    try:
                        visit(child, name + "/", depth + 1)
                    finally:
                        os.close(child)
                elif stat.S_ISREG(mode):
                    flags = os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK
                    with os.fdopen(os.open(entry.name, flags, dir_fd=fd), "rb") as src:
                        info = os.fstat(src.fileno())
                        if not stat.S_ISREG(info.st_mode) or info.st_nlink != 1:
                            raise ValueError(f"replace {name!a} with a regular, unlinked file")
                        data = src.read(MAX_BYTES - total + 1)
                    total += len(data)
                    if total > MAX_BYTES:
                        raise ValueError("reduce the folder to 8 MiB")
                    files[name] = (info.st_mode, data)
                else:
                    raise ValueError(f"replace {name!a} with a regular file (no symlinks or devices)")
    fd = os.open(folder, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    try:
        root_mode = os.fstat(fd).st_mode
        visit(fd, "", 0)
    finally:
        os.close(fd)
    digest = hashlib.sha256(f"{root_mode}\n".encode())
    for name, (mode, data) in sorted(files.items()):
        digest.update(json.dumps([name, mode, len(data or b"")]).encode() + b"\n")
        digest.update(data or b"")
    return files, digest.hexdigest()


def line(text, field):
    return next((n for n, s in enumerate(text.splitlines(), 1)
                 if re.match(rf"""\s*["']?{re.escape(field)}["']?\s*=""", s)), 1)


def manifest(files):
    if MANIFEST not in files or files[MANIFEST][1] is None:
        raise ValueError(f"add a regular {MANIFEST}")
    raw = files[MANIFEST][1]
    if len(raw) > 8192:
        raise ValueError("shorten the manifest to 8192 bytes")
    text = raw.decode()
    try:
        fields = tomllib.loads(text)
    except tomllib.TOMLDecodeError as e:
        loc = re.search(r"at line (\d+)", str(e))
        n = int(loc[1]) if loc else max(1, len(text.splitlines()))
        raise ValueError(f"{n}: fix the TOML syntax ({e})") from None

    def require(condition, field, fix):
        if not condition:
            raise ValueError(f"{line(text, field)}: {fix}")

    for field in fields:
        require(field in ("title", "run", "where", "show", "needs", "key"), field, f"remove unknown field {field!a}")
    title = fields.get("title")
    require(isinstance(title, str) and title.strip() and title.isprintable() and len(title) <= 80,
            "title", "set title to 1–80 printable characters")
    run = fields.get("run")
    require(isinstance(run, list) and run and all(isinstance(v, str) and v.isprintable() for v in run)
            and run[0].strip() and len(json.dumps(run)) <= 512, "run", 'set run to a short argument list like ["./review.sh"]')
    for field, values in (("where", ("palette", "tab-menu")), ("needs", ("read-screen", "open-panes"))):
        value = fields.setdefault(field, ["palette"] if field == "where" else [])
        require(isinstance(value, list) and all(v in values for v in value) and len(set(value)) == len(value),
                field, f"set {field} to a list from {', '.join(values)}")
    require(fields.setdefault("show", "quiet") in ("quiet", "pane", "float"), "show", "use quiet, pane or float")
    if "key" in fields:
        key = fields["key"]
        mods = key.split("+")[:-1] if isinstance(key, str) else []
        require(mods and KEY.fullmatch(key) and len(set(mods)) == len(mods) and set(mods) != {"shift"},
                "key", "choose one chord with ctrl, alt or super and a letter, digit or f1–f12")
    require(fields["where"] or "key" in fields, "where", "add palette, tab-menu or a key")
    return fields, line(text, "key"), line(text, "run")


def executable(prog):
    # Ignore relative PATH entries, including the directory a shell entered.
    search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    return shutil.which(prog, path=search) if search else None


def start(run, files):
    """(the command that is really started, the files outside the folder it depends on). Scripts are followed to their interpreter, and
    `#!/usr/bin/env tool` to the tool, so neither can become something else after the approval. ValueError says what to fix."""
    argv, outside = list(run), []
    for _ in range(5):                                           # as deep as Linux follows one
        prog = argv[0]
        if prog.startswith("./"):
            mode, data = files.get(prog[2:], (0, None))
            if data is None or not mode & stat.S_IXUSR:
                raise ValueError(f"add {prog!a} and make it executable")
            head = data[:256]
        else:
            path = prog if os.path.isabs(prog) and os.access(prog, os.X_OK) else None if "/" in prog else executable(prog)
            if not path:
                raise ValueError(f"install {prog!a} on PATH or use ./program")
            argv[0] = path
            outside.append(path)
            try:
                with open(path, "rb") as f:
                    head = f.read(256)
            except OSError:
                head = b""                                       # may be run, not read: known by its dates
        if not head.startswith(b"#!"):
            break
        words = head[2:].split(b"\n")[0].decode(errors="replace").strip().split(None, 1)
        if not words:
            break
        if os.path.basename(words[0]) == "env":
            rest = words[1] if len(words) > 1 else ""
            try:
                words = shlex.split(rest[2:]) if rest.startswith("-S") else rest.split()
            except ValueError:
                words = []
            if not words or words[0].startswith("-") or "=" in words[0]:
                raise ValueError(f"name the program in the first line of {os.path.basename(prog)!a} without env options")
        argv = words + argv
    runner = os.path.basename(argv[0]).rstrip("0123456789.") in RUNNERS
    for arg in argv[1:]:
        if runner and arg in ("-c", "-e", "-m"):
            runner = False                                       # what follows is code or a module's name
        script = runner and not arg.startswith("-")
        if os.path.isabs(arg) and os.path.isfile(arg) and (script or os.access(arg, os.X_OK)):
            outside.append(arg)
        runner = runner and not script
    return argv, sorted(set(outside))


@functools.lru_cache(maxsize=256)
def _bytes_of(path, *_facts):
    with open(path, "rb") as f:
        return hashlib.file_digest(f, "sha256").hexdigest()


def fingerprint(path):
    """[as named, where it really is, its mode, what is in it]: one that was replaced or edited gets another."""
    real = os.path.realpath(path)
    try:
        info = os.stat(real)
        facts = info.st_ino, info.st_size, info.st_mtime_ns, info.st_ctime_ns
        try:
            content = _bytes_of(real, *facts) if info.st_size <= MAX_PROGRAM else list(facts)
        except PermissionError:
            content = list(facts)
    except OSError as e:
        raise ValueError(f"check {path!a}: {e.strerror}") from None
    return [path, real, info.st_mode, content]


def inspect(name):
    if not valid_name(name):
        raise ValueError("choose a lowercase name with letters, numbers, underscores or hyphens")
    folder = root() / name
    try:
        files, digest = snapshot(folder)
        fields, key_line, run_line = manifest(files)
    except (OSError, ValueError, RecursionError, OverflowError) as e:
        message = str(e)
        if not re.match(r"^\d+: ", message):
            message = "1: check the action folder and files: " + message
        raise ValueError(f"{folder / MANIFEST}:{message}") from None
    try:
        argv, outside = start(fields["run"], files)
        seen = [fingerprint(path) for path in outside]
    except ValueError as e:
        fields.update(name=name, error=f"{folder / MANIFEST}:{run_line}: {e}", reason="Missing program", approved=False)
        return fields, {}
    digest = hashlib.sha256(json.dumps([digest, argv, seen]).encode()).hexdigest()
    fields.update(name=name, digest=digest, program=argv[0], argv=argv, programs=[real for _, real, _, _ in seen], key_line=key_line)
    return fields, files


def approval(name):
    return Path(STATE) / "action-approvals" / name
