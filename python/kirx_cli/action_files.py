"""Read an action once into bounded memory. Review, hash and run those same bytes."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import stat
import tempfile
import tomllib

from kittymux_custom import KEY, valid_name
from .common import STATE

MANIFEST = "action.toml"
MAX_BYTES = 8 * 1024 * 1024
MAX_FILES = 512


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


def unpack(files, folder):
    folder.mkdir(mode=0o700)
    for name, (mode, data) in files.items():
        path = folder / name
        if data is None:
            path.mkdir()
        else:
            path.write_bytes(data)
            path.chmod(mode & 0o777)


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
    prog = run[0]
    resolved = prog if prog.startswith("./") else executable(prog) if "/" not in prog else None
    if prog.startswith("./"):
        entry = files.get(prog[2:])
        if not entry or entry[1] is None or not entry[0] & stat.S_IXUSR:
            resolved = None
    return fields, line(text, "key"), resolved, line(text, "run")


def executable(prog):
    # Ignore relative PATH entries, including the directory a shell entered.
    search = os.pathsep.join(p for p in os.get_exec_path() if os.path.isabs(p))
    return shutil.which(prog, path=search) if search else None


def inspect(name):
    if not valid_name(name):
        raise ValueError("choose a lowercase name with letters, numbers, underscores or hyphens")
    folder = root() / name
    try:
        files, digest = snapshot(folder)
        fields, key_line, resolved, run_line = manifest(files)
    except (OSError, ValueError, RecursionError, OverflowError) as e:
        message = str(e)
        if not re.match(r"^\d+: ", message):
            message = "1: check the action folder and files: " + message
        raise ValueError(f"{folder / MANIFEST}:{message}") from None
    if not resolved:
        prog = fields["run"][0]
        fix = f"add {prog!a} and make it executable" if prog.startswith("./") else f"install {prog!a} on PATH or use ./program"
        fields.update(name=name, error=f"{folder / MANIFEST}:{run_line}: {fix}", reason="Missing program", approved=False)
        return fields, {}
    digest = hashlib.sha256((digest + "\0" + resolved).encode()).hexdigest()
    fields.update(name=name, digest=digest, program=resolved, key_line=key_line)
    return fields, files


def approval(name):
    return Path(STATE) / "action-approvals" / name
