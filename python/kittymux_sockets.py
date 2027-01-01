"""Owned kitty resolution shared by CLI workflows; invalid explicit targets fail closed."""
import glob
import os
import re
import socket
import stat


def directories() -> list[str]:
    override = os.environ.get("KITTYMUX_SOCKET_DIRS")             # ':'-separated: confine discovery (tests, or a setup that keeps its sockets elsewhere)
    if override:
        return [d for d in override.split(":") if d and os.path.isdir(d)]
    dirs = ["/tmp"]
    rt = os.environ.get("XDG_RUNTIME_DIR")
    if rt and os.path.isdir(rt):
        dirs.insert(0, rt)                     # the private place first
    return dirs


def discover(directories) -> list[str]:
    """Kitty sockets we may trust: real sockets owned by us, in /tmp or $XDG_RUNTIME_DIR."""
    # a kitty that exited can leave its socket file behind: it is not a kitty (doctor warned about it, upgrade tried to reload it)
    socks = [s for d in directories for s in glob.glob(os.path.join(d, "mykitty-*"))
             if is_owned_socket(s) and pid_alive(os.path.basename(s))]
    env = os.environ.get("KITTY_LISTEN_ON", "")
    ok_env = [env] if env.startswith("unix:") and is_owned_socket(env[5:]) else []
    every = list(dict.fromkeys(ok_env + [f"unix:{s}" for s in socks]))
    by_path = {e: e[5:] for e in every}                                       # a socket and its /tmp compatibility link are ONE kitty: list it once
    kept = dedupe(list(by_path.values()))
    return [e for e in every if by_path[e] in kept]


def socket_pid(sock: str) -> int | None:
    tail = sock.rsplit("-", 1)[-1]
    return int(tail) if tail.isdigit() else None


def socket_fd(target):
    """Only an open, owned, connected Unix socket can be an inherited handle."""
    if not isinstance(target, str) or not target.startswith('fd:') or not target[3:].isdecimal():
        return None
    fd = int(target[3:])
    if fd < 3:
        return None
    try:
        info = os.fstat(fd)
        if not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid():
            return None
        with socket.socket(fileno=os.dup(fd)) as endpoint:
            if endpoint.family != socket.AF_UNIX:
                return None
            endpoint.getpeername()
        return fd
    except OSError:
        return None


def own(directories, owned, env=None, ppid=None):
    env = os.environ if env is None else env
    ppid = os.getppid() if ppid is None else ppid
    for directory in directories:
        path = f'{directory}/mykitty-{ppid}'
        if owned(path):
            return 'unix:' + path
    hint = env.get('KITTY_LISTEN_ON', '')
    if socket_fd(hint) is not None:
        return hint
    if hint.startswith('unix:') and owned(hint[5:]):
        return hint
    pid = env.get('KITTY_PID', '')
    if pid.isdecimal():
        for directory in directories:
            path = f'{directory}/mykitty-{pid}'
            if owned(path):
                return 'unix:' + path
    return None


def target_how(own_socket, directories, owned, env=None):
    """(socket, how): `how` is "explicit" (KITTYMUX_TARGET), "own" (the kitty we were started in), "newest" (a guess: the newest socket we own) or "none"."""
    env = os.environ if env is None else env
    explicit = env.get('KITTYMUX_TARGET', '')
    if explicit:
        ok = (explicit.startswith('unix:') and owned(explicit[5:])) or socket_fd(explicit) is not None
        return (explicit, 'explicit') if ok else (None, 'none')
    current = own_socket()
    if current:
        return current, 'own'
    candidates = []
    for directory in directories:
        for path in glob.glob(os.path.join(directory, 'mykitty-*')):
            if owned(path) and pid_alive(os.path.basename(path)):      # a kitty that exited can leave its socket file behind
                try:
                    candidates.append((os.stat(path).st_mtime_ns, path))
                except OSError:
                    pass
    return ('unix:' + max(candidates)[1], 'newest') if candidates else (None, 'none')


def target(own_socket, directories, owned, env=None):
    return target_how(own_socket, directories, owned, env)[0]


# ── the old place ─────────────────────────────────────────────────────────────
# kitty names its control socket <listen_on>-<pid>. kittymux recommends putting it in $XDG_RUNTIME_DIR (a private 0700 directory), but a lot of
# scripts written for `listen_on unix:/tmp/mykitty` look for /tmp/mykitty-<pid> and nowhere else: when the socket moved, every one of them
# silently stopped finding its kitty. A link at the old path keeps them working. The link grants nothing: the socket's permissions and its
# private directory are what protect it, and the link is only ever created by the kitty's own user, never over anything that exists.
_NAME = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.]*-\d+$")


def is_owned_socket(path):
    """A real socket (a link to one counts) owned by the current user."""
    try:
        info = os.stat(path)
    except OSError:
        return False
    return stat.S_ISSOCK(info.st_mode) and info.st_uid == os.getuid()


def legacy_link(listening_on, legacy_dir="/tmp"):
    """Make /tmp/<name>-<pid> point at kitty's real socket when that lives elsewhere. Returns what happened as short text; never raises."""
    try:
        if not isinstance(listening_on, str) or not listening_on.startswith("unix:"):
            return "not a unix socket path"
        path = listening_on[5:]
        if not path.startswith("/"):
            return "not a unix socket path"                      # relative paths and abstract sockets (@name) have no file to link to
        path = os.path.normpath(path)
        name = os.path.basename(path)
        if not _NAME.match(name):
            return "name is not kitty's <name>-<pid>: not ours to link"
        if os.path.realpath(os.path.dirname(path)) == os.path.realpath(legacy_dir):
            return "not needed"
        if not is_owned_socket(path):
            return "not a socket we own"
        link = os.path.join(legacy_dir, name)
        if os.path.lexists(link):
            if os.path.islink(link) and os.readlink(link) == path:
                return "already linked"
            return "left alone: something else is already at " + link
        os.symlink(path, link)
        return "linked"
    except OSError as e:
        return f"could not link: {e.strerror or e}"
    except Exception as e:                                       # a helper that runs inside kitty must never raise into it
        return f"could not link: {type(e).__name__}"


def pid_alive(name):
    """True unless the kitty a `mykitty-<pid>` name belongs to has exited. No claim (True) when the name carries no ASCII pid
    (`kitty --listen-on …/mykitty-work` keeps the name as given) or when /proc cannot see this very process (macOS, no /proc).
    Best effort: a reused pid reads as alive, and a container with its own procfs looking at a host's socket directory would
    see every kitty there as gone."""
    tail = name.rsplit("-", 1)[-1] if "-" in name else ""
    if not (tail.isascii() and tail.isdigit()) or not os.path.exists(f"/proc/{os.getpid()}"):
        return True
    return os.path.exists("/proc/" + tail)


def prune_links(legacy_dir="/tmp", runtime_dir=None):
    """Remove the links of kitties that have exited. Only a link of ours is touched: a symlink, owned by us, named <name>-<pid> and pointing at a
    file of that SAME name (what legacy_link makes), whose target is gone and whose pid is no longer running. Anything else is left alone."""
    removed = []
    try:
        for name in sorted(os.listdir(legacy_dir)):
            if not _NAME.match(name):
                continue
            path = os.path.join(legacy_dir, name)
            info = os.lstat(path)
            if not stat.S_ISLNK(info.st_mode) or info.st_uid != os.getuid() or os.path.exists(path):
                continue
            if os.path.basename(os.readlink(path)) != name or pid_alive(name):
                continue
            os.unlink(path)
            removed.append(name)
    except OSError:
        pass
    return removed


def dedupe(paths):
    """One entry per real socket, first spelling kept, order kept (a socket and its compatibility link are the same kitty)."""
    seen, out = set(), []
    for p in paths:
        key = os.path.realpath(p)
        if key not in seen:
            seen.add(key)
            out.append(p)
    return out


def target_owner(data: list, parent_of: dict, kitty_pids: set) -> int:
    """Verify one kitty owner from ls pane child PIDs, never OS-window IDs or socket names."""
    parents = {parent_of[w["pid"]]
               for osw in data for tab in osw.get("tabs", [])
               for w in tab.get("windows", []) if w.get("pid") in parent_of}
    if len(parents) == 1:
        pid = next(iter(parents))
        if pid in kitty_pids:
            return pid
    return 0


def target_pid(data: list) -> int:
    """Linux owner verification for a remote ls response; unavailable evidence fails closed."""
    import os
    from pathlib import Path
    parents, kitties = {}, set()
    try:
        for osw in data:
            for tab in osw.get("tabs", []):
                for w in tab.get("windows", []):
                    pid = w.get("pid")
                    if not isinstance(pid, int) or pid <= 0:
                        continue
                    try:
                        stat = Path(f"/proc/{pid}/stat").read_text()
                        parent = int(stat.rsplit(")", 1)[1].split()[1])
                        parents[pid] = parent
                        if Path(os.readlink(f"/proc/{parent}/exe")).name == "kitty":
                            kitties.add(parent)
                    except (OSError, ValueError, IndexError):
                        pass
        return target_owner(data, parents, kitties)
    except (TypeError, AttributeError):
        return 0
