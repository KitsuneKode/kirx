"""Bounded reads of kitty config files and their includes for layout and key bindings."""
import os

MAX_CONF_BYTES = 262_144                     # 256 KiB cap: never do unbounded reads on kitty's main thread
MAX_GLOB_MATCHES = 64                        # a globinclude naming more files than this is not read (padding unknown)
MAX_GLOB_ENTRIES = 4096                      # nor one that would examine more directory entries than this
MAX_GLOB_DEPTH = 64                          # nor one whose ** would go deeper than this many folders


MAX_INCLUDE_DEPTH = 8


class TooBig(Exception):
    pass


def bounded_glob(pattern: str) -> list[str]:
    """Files a globinclude names, sorted, matched one path segment at a time as kitty's Path.glob does (`*` within a name,
    `**` any depth including none, symlinked folders not followed); raises TooBig past MAX_GLOB_ENTRIES directory entries
    examined, MAX_GLOB_DEPTH folders deep (never Python's recursion limit) or MAX_GLOB_MATCHES files, so kitty's main thread never waits on a big folder."""
    import fnmatch
    import glob as _glob
    parts = []
    for p in pattern.split(os.sep):
        if p and not (p == "**" and parts and parts[-1] == "**"):
            parts.append(p)
    if len(parts) > MAX_GLOB_DEPTH:
        raise TooBig
    hits: list[str] = []
    examined = 0

    def entries(d: str) -> list:
        nonlocal examined
        out = []
        try:
            with os.scandir(d) as it:
                for e in it:
                    examined += 1
                    if examined > MAX_GLOB_ENTRIES:
                        raise TooBig
                    out.append(e)
        except OSError:
            return []
        return out

    def walk(base: str, i: int, depth: int = 0) -> None:
        if depth > MAX_GLOB_DEPTH:
            raise TooBig
        if i == len(parts):
            if os.path.isfile(base):
                hits.append(base)
                if len(hits) > MAX_GLOB_MATCHES:
                    raise TooBig
            return
        part = parts[i]
        if part == "**":
            walk(base, i + 1, depth)
            for e in entries(base):
                if e.is_dir(follow_symlinks=False):
                    walk(os.path.join(base, e.name), i, depth + 1)
            return
        if not _glob.has_magic(part):
            walk(os.path.join(base, part), i + 1, depth + 1)
            return
        for e in entries(base):
            if fnmatch.fnmatchcase(e.name, part):
                walk(os.path.join(base, e.name), i + 1, depth + 1)

    walk(os.sep if os.path.isabs(pattern) else os.curdir, 0)
    return sorted(set(hits))


def read_conf_state(cfg_dir: str | None = None) -> tuple[str | None, bool]:
    """(text, complete): kitty.conf with its `include` and `globinclude` files spliced in where kitty reads them (a relative
    path against the directory of the file that names it, `**` as kitty's Path.glob, `~` and variables expanded; `geninclude`
    and `envinclude` are not run). (None, True) when kitty.conf is missing or unreadable; (None, False) when any file would take
    the whole past `MAX_CONF_BYTES`, so the padding is unknown, not zero. A missing or unreadable included file is skipped, as kitty does."""
    cdir = cfg_dir or os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty")
    seen: set[str] = set()
    used = 0

    def where(arg: str, base: str) -> str:
        p = os.path.expanduser(os.path.expandvars(arg))
        return p if os.path.isabs(p) else os.path.join(base, p)

    def read(path: str, depth: int) -> str:
        nonlocal used
        real = os.path.realpath(path)
        if real in seen or depth > MAX_INCLUDE_DEPTH:
            return ""
        seen.add(real)
        budget = MAX_CONF_BYTES - used
        if os.stat(path).st_size > budget:
            raise TooBig
        with open(path, encoding="utf-8", errors="replace") as f:
            text = f.read(budget + 1)
        used += len(text.encode("utf-8", errors="replace"))
        if used > MAX_CONF_BYTES:
            raise TooBig
        out = []
        for raw in text.splitlines(keepends=True):
            parts = raw.split("#", 1)[0].split(None, 1)
            if len(parts) == 2 and parts[0] in ("include", "globinclude"):
                arg = parts[1].strip()
                base = os.path.dirname(os.path.abspath(path))
                target = where(arg, base)
                for p in (bounded_glob(target) if parts[0] == "globinclude" else [target]):
                    try:
                        out.append(read(p, depth + 1) + "\n")
                    except OSError:
                        pass
                continue
            out.append(raw)
        return "".join(out)

    try:
        return read(os.path.join(cdir, "kitty.conf"), 0), True
    except TooBig:
        return None, False
    except OSError:
        return None, True
