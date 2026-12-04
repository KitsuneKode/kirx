"""Validated contexts and argv orchestration for the shell key-binding entry points."""
from dataclasses import dataclass
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
import shlex
import stat
import sys
import tempfile
import time
from kittymux_files import positive_id


@dataclass(frozen=True)
class Context:
    os_id: int
    tab_id: int
    window_id: int
    host: dict
    tab: dict
    window: dict


def contexts(data):
    if not isinstance(data, list):
        raise ValueError('invalid kitty snapshot')
    out = []
    for host in data[:128]:
        if not isinstance(host, dict) or not positive_id(host.get('id')) or not isinstance(host.get('tabs'), list):
            raise ValueError('invalid OS window')
        for tab in host['tabs'][:4096]:
            if not isinstance(tab, dict) or not positive_id(tab.get('id')) or not isinstance(tab.get('windows'), list):
                raise ValueError('invalid tab')
            for window in tab['windows'][:4096]:
                if not isinstance(window, dict) or not positive_id(window.get('id')):
                    raise ValueError('invalid pane')
                out.append(Context(host['id'], tab['id'], window['id'], host, tab, window))
    return out


def context(data, source=''):
    all_contexts = contexts(data)
    if source:
        if not str(source).isdecimal() or int(source) <= 0:
            raise ValueError('invalid source pane')
        found = next((c for c in all_contexts if c.window_id == int(source)), None)
    else:
        found = next((c for c in all_contexts if c.host.get('is_focused') and c.tab.get('is_active') and c.window.get('is_focused')), None)
        found = found or next((c for c in all_contexts if c.host.get('is_focused') and c.tab.get('is_active')), None)
    if not found:
        raise ValueError('cannot identify source pane')
    return found


def cycle(names, current, direction):
    if not names:
        raise ValueError('no live sessions')
    if current not in names:
        return names[0]
    return names[(names.index(current) + (-1 if direction == 'prev' else 1)) % len(names)]


def active_context(target):
    tab = next((t for t in target.host['tabs'] if t.get('is_active')), target.tab)
    if not tab['windows']:
        raise ValueError('active tab is closing; retry after it settles')
    window = next((w for w in tab['windows'] if w.get('is_active') or w.get('is_focused')), tab['windows'][0])
    return tab, window


def scratch_record(tab):
    if not isinstance(tab, dict) or tab.get('title') != '!scratch' or not positive_id(tab.get('id')):
        return None
    for window in tab.get('windows', []):
        variables = window.get('user_vars')
        token = variables.get('kittymux_scratch') if isinstance(variables, dict) else None
        if positive_id(window.get('id')) and isinstance(token, str) and re.fullmatch('[0-9a-f]{32}', token):
            return f"{tab['id']}\t{window['id']}\t{token}"
    return None


def runtime_dir(state_dir):
    base = os.environ.get('XDG_RUNTIME_DIR', '')
    if base and os.path.isdir(base) and os.stat(base).st_uid == os.getuid():
        path = Path(base, 'kittymux')
    else:
        path = Path(state_dir, 'run')
    path.mkdir(mode=0o700, parents=True, exist_ok=True)
    if path.is_symlink() or path.stat().st_uid != os.getuid():
        raise ValueError('untrusted runtime directory')
    path.chmod(0o700)
    return path


def scratch_path(sock, os_id, state_dir):
    path = sock.removeprefix('unix:')
    info = os.stat(path)
    if not sock.startswith('unix:') or not stat.S_ISSOCK(info.st_mode) or info.st_uid != os.getuid() or not positive_id(os_id):
        raise ValueError('untrusted scratch owner')
    key = hashlib.sha256(f'{path}:{info.st_dev}:{info.st_ino}'.encode()).hexdigest()
    return runtime_dir(state_dir) / f'scratch-{key}-{os_id}'


def read_record(path):
    try:
        fd = os.open(path, os.O_RDONLY | os.O_NOFOLLOW | os.O_NONBLOCK)
        with os.fdopen(fd, 'rb') as f:
            info = os.fstat(f.fileno())
            if not stat.S_ISREG(info.st_mode) or info.st_uid != os.getuid():
                return None
            raw = f.read(1025)
        return raw.decode('ascii').strip() if len(raw) <= 1024 else None
    except (OSError, UnicodeError):
        return None


SNAPSHOT_BACKOFF = (0.5, 1.0, 2.0)
SNAPSHOT_COOLDOWN = 3.5
SNAPSHOT_UNAVAILABLE = 'kitty snapshot unavailable'


def _unavailable_path(state_dir, key=''):
    """One cooldown marker per kitty socket: a kitty that cannot answer must not make a healthy one look sessionless."""
    if not key:
        return os.path.join(state_dir, 'find-session-unavailable')
    import hashlib
    return os.path.join(state_dir, 'find-session-unavailable-' + hashlib.sha1(str(key).encode()).hexdigest()[:12])


def _snapshot_cooled(state_dir, now, key=''):
    try:
        with open(_unavailable_path(state_dir, key), encoding='ascii') as handle:
            stamp = float(handle.read().strip())
    except (OSError, ValueError):
        return False
    return 0 <= now - stamp < SNAPSHOT_COOLDOWN


def _mark_snapshot_unavailable(state_dir, now, key=''):
    path = _unavailable_path(state_dir, key)
    tmp = f'{path}.{os.getpid()}.tmp'
    try:
        fd = os.open(tmp, os.O_WRONLY | os.O_CREAT | os.O_TRUNC, 0o600)
        with os.fdopen(fd, 'w', encoding='ascii') as handle:
            handle.write(f'{now}\n')
        os.replace(tmp, path)
    except OSError:
        try:
            os.unlink(tmp)
        except OSError:
            pass


def fetch_snapshot(fetch, state_dir, *, sleep, clock=None, key=''):
    """Call `fetch` until it returns a kitty snapshot. Wait 0.5 s, 1 s and 2 s when the failure is exactly
    'kitty snapshot unavailable', then log that once and return None. A later call for the same `key` (the kitty
    socket) within 3.5 s returns None at once and does not log again. Any other error propagates, with no retry.
    When the lock cannot be set up (a read-only or missing state dir), the lookup still runs, once, unlocked."""
    if clock is None:
        clock = time.time
    import fcntl
    try:
        os.makedirs(state_dir, mode=0o700, exist_ok=True)
        lock = os.open(os.path.join(state_dir, 'find-session.lock'), os.O_RDWR | os.O_CREAT, 0o600)
    except OSError as exc:
        import kittymux_diag
        kittymux_diag.log_failure(state_dir, 'workflow find-session', f'lock: {exc}')
        try:
            return fetch()
        except ValueError as exc2:
            if str(exc2) != SNAPSHOT_UNAVAILABLE:
                raise
            return None
    try:
        fcntl.flock(lock, fcntl.LOCK_EX)
        if _snapshot_cooled(state_dir, clock(), key):
            return None
        last = None
        for attempt in range(len(SNAPSHOT_BACKOFF) + 1):
            if attempt:
                sleep(SNAPSHOT_BACKOFF[attempt - 1])
            try:
                return fetch()
            except ValueError as exc:
                if str(exc) != SNAPSHOT_UNAVAILABLE:
                    raise
                last = exc
        _mark_snapshot_unavailable(state_dir, clock(), key)
        import kittymux_diag
        kittymux_diag.log_failure(state_dir, 'workflow find-session', f'ValueError: {last}')
        print('kittymux workflow find-session: kitty snapshot unavailable', file=sys.stderr)
        return None
    finally:
        fcntl.flock(lock, fcntl.LOCK_UN)
        os.close(lock)


def _maybe_rex_newtab(c: Context, sock: str, state_dir: str, *, home: bool = False) -> int | None:
    """When `rex-persist` is on or the current pane is Rex-backed and local rex-server is ready, open a persistent Rex tab."""
    try:
        import kittymux_rexclient as RC
        import kittymux_switches as S
    except Exception:
        return None
    uv = c.window.get("user_vars") if isinstance(c.window.get("user_vars"), dict) else {}
    cur_sid = str(uv.get(RC.VAR_SESSION) or "")
    cur_bid = str(uv.get(RC.VAR_BLOCK) or "")
    cur_srv = str(uv.get(RC.VAR_SERVER) or "") or None
    if not cur_sid and not S.enabled("rex-persist", state_dir):
        return None
    if not cur_srv and not RC.is_local_rex_ready():
        return None
    bin_path = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
    if not os.path.isfile(bin_path):
        return None
    try:
        ctrl, srv = RC.connect_client(cur_srv)
        try:
            cwd = os.path.expanduser("~") if home else ""
            if not cwd and cur_sid and cur_bid:
                cwd = RC.query_block_pwd(ctrl, cur_sid, cur_bid)
            if not cwd:
                cwd = str(c.window.get("cwd") or "")
            theme = RC.active_theme_args(state_dir)
            if cur_sid:
                nwid, nbid = RC.create_window(ctrl, cur_sid, cwd=cwd, theme=theme or None)
                sid = cur_sid
            else:
                sessions = ctrl.call("session.list", {}).get("sessions") or []
                if sessions:
                    sid = sessions[0]["session_id"]
                    nwid, nbid = RC.create_window(ctrl, sid, cwd=cwd, theme=theme or None)
                else:
                    sid, view = RC.resolve_or_create_session(ctrl, create=True, cwd=cwd, theme=theme or None)
                    res = RC.open_workspace_in_kitty(sock, bin_path, srv, view)
                    return 0 if (res["opened"] or res["reused"]) else None
        finally:
            ctrl.ws.close(graceful=True)
        kid = RC.launch_attached_pane(sock, bin_path, srv, sid, nwid, nbid, location="tab", tab_title="Rex", pane_title="Rex")
        if kid is None:
            RC.best_effort_close_block(srv, sid, nbid, sock=sock)
            return None
        return 0
    except Exception:
        return None


def run(argv, sock, call, snapshot, state_dir):
    """call takes RC argv, returns (status, text); all paths remain argv elements."""
    if not argv:
        return 2
    op, args = argv[0], argv[1:]
    def rc(*parts):
        return call(['kitty', '@', '--to', sock, *parts], 8)
    def ls(*parts):
        status, raw = rc('ls', *parts)
        if status or len(raw.encode()) > 8 * 1024 * 1024:
            raise ValueError('kitty snapshot unavailable')
        data = json.loads(raw)
        contexts(data)
        return data
    source = os.environ.get('KITTY_WINDOW_ID', '')
    # Remote control supplies the calling overlay identity to kitty itself.
    c = context(snapshot, source)
    if source:
        status, raw = rc('ls', '--match', 'state:overlay_parent')
        parents = [] if status else json.loads(raw) if len(raw.encode()) <= 8 * 1024 * 1024 else []
        parent = next((p for p in contexts(parents) if p.os_id == c.os_id and p.tab_id == c.tab_id and p.window_id != c.window_id), None)
        c = parent or c
    if op == 'pane':
        # `pane last`: the highest-numbered pane of this tab (the numbers ctrl+alt+e draws; nth_window counts the same order)
        if args != ['last']:
            return 2
        wins = [w for w in c.tab['windows'] if positive_id(w.get('id'))]
        return rc('focus-window', '--match', f"id:{wins[-1]['id']}")[0] if wins else 1
    if op == 'nav':
        action = args[0] if args else 'next'
        if len(args) > 1 or (action not in ('prev', 'next', 'last') and (not action.isdecimal() or int(action) < 1)):
            return 2
        name = c.window.get('session_name', '')
        tabs = [t for t in c.host['tabs'] if name and any(w.get('session_name') == name for w in t['windows'])]
        if action == 'last':
            # the last REAL tab: the !scratch tab always sits at the end and has its own keys, so it is passed over unless it is all there is
            pool = tabs or c.host['tabs']
            real = [t for t in pool if not scratch_record(t)] or pool
            return rc('focus-tab', '--match', f"id:{real[-1]['id']}")[0] if real else 1
        if not tabs:
            action = 'previous_tab' if action == 'prev' else 'next_tab' if action == 'next' else f'goto_tab {int(action)}'
            return rc('action', '--match', f'id:{c.window_id}', action)[0]
        ids = [t['id'] for t in tabs]
        if action.isdecimal():
            if int(action) > len(ids):
                return 1
            target = ids[int(action)-1]
        else:
            target = cycle(ids, c.tab_id, action)
        return rc('focus-tab', '--match', f'id:{target}')[0]
    if op == 'newtab':
        if any(a not in ('--home', '--next', '--local') for a in args):
            return 2
        if '--local' not in args:
            rex_rc = _maybe_rex_newtab(c, sock, state_dir, home='--home' in args)
            if rex_rc is not None:
                return rex_rc
        cwd = os.path.expanduser('~') if '--home' in args else 'current'
        scratch = next((t for t in c.host['tabs'] if scratch_record(t)), None)
        location, target = ('after', c.tab_id) if '--next' in args and c.tab is not scratch else ('before', scratch['id']) if scratch else ('last', c.tab_id)
        return rc('launch', '--type=tab', '--match', f'id:{target}', '--source-window', f'id:{c.window_id}', '--cwd', cwd, '--location', location)[0]
    if op == 'scratch':
        cwd, command = os.path.expanduser('~'), []
        while args:
            part, args = args[0], args[1:]
            if part == '--cwd':
                if not args: return 2
                cwd, args = args[0], args[1:]
            elif part == '--':
                command = args; break
            else:
                command.append(part)
        path = scratch_path(sock, c.os_id, state_dir)
        record = read_record(path)
        old = next((t for t in c.host['tabs'] if record and scratch_record(t) == record), None)
        if path.is_symlink():
            raise ValueError('untrusted scratch record')
        # Create first, so invocation from the old scratch has a live source.
        token = secrets.token_hex(16)
        launch = ['launch', '--type=tab', '--match', f'window_id:{c.window_id}', '--tab-title', '!scratch', '--var', 'kittymux_scratch='+token, '--cwd', cwd, '--location', 'last']
        if command: launch += ['--', *command]
        status, raw = rc(*launch)
        if status: return status
        if not raw.strip().isdecimal(): raise ValueError('invalid launched pane')
        created = next((x for x in contexts(ls()) if x.window_id == int(raw.strip()) and x.os_id == c.os_id), None)
        if not created or scratch_record(created.tab) != f'{created.tab_id}\t{created.window_id}\t{token}':
            raise ValueError('scratch launch identity unavailable')
        fd, tmp = tempfile.mkstemp(prefix='.scratch-', dir=path.parent)
        try:
            with os.fdopen(fd, 'w') as f: f.write(scratch_record(created.tab)+'\n')
            os.replace(tmp, path)
        finally:
            if os.path.exists(tmp): os.unlink(tmp)
        if old:
            # Refresh before the destructive operation; never trust an old snapshot.
            fresh = next((t for h in ls() if h['id'] == c.os_id for t in h['tabs'] if scratch_record(t) == record), None)
            if fresh: return rc('close-tab', '--match', f"id:{fresh['id']}")[0]
        return 0
    if op == 'find-session' and len(args) == 1:
        pattern = 'session:^'+re.escape(args[0])+'$'
        def fetch():
            return ls('--match-tab', pattern)
        data = fetch_snapshot(fetch, state_dir, sleep=time.sleep, key=sock)
        if not data:
            return 1
        host = next((h for h in data if h['tabs']), None)
        if not host: return 1
        print(host['id']); return 0
    if op == 'save-session' and len(args) == 2:
        wid, path = args
        target = context(snapshot, wid)
        active_tab, active_window = active_context(target)
        name = active_window.get('session_name', '')
        selected = [w for t in target.host['tabs'] for w in t['windows'] if w.get('session_name', '') == name]
        selected_ids = {w['id'] for w in selected}
        selected_tabs = [t for t in target.host['tabs'] if any(w['id'] in selected_ids for w in t['windows'])]
        focus = next((i for i, t in enumerate(selected_tabs) if t['id'] == active_tab['id']), 0)
        match = ' or '.join('id:' + str(w['id']) for w in selected)
        if not match:
            return 1
        final = Path(path)
        if final.is_symlink():
            raise ValueError('untrusted session destination')
        final.parent.mkdir(mode=0o700, parents=True, exist_ok=True)
        # Native save is async. A private pending directory keeps the last good
        # file available until capture and its single-OS focus correction succeed.
        with tempfile.TemporaryDirectory(prefix='.pending-native-', dir=final.parent) as pending:
            capture = Path(pending, 'capture.kitty-session')
            action = shlex.join(['--save-only', '--use-foreground-process', '--match='+match, str(capture)])
            status, _ = rc('action', '--match', f'id:{target.window_id}', 'save_as_session', action)
            if status:
                return status
            deadline = time.monotonic() + 6
            while not capture.is_file() and time.monotonic() < deadline:
                time.sleep(.05)
            with capture.open('rb') as f:
                raw = f.read(8 * 1024 * 1024 + 1)
            if len(raw) > 8 * 1024 * 1024:
                raise ValueError('session capture too large')
            lines = raw.decode('utf-8').splitlines()
            # Kitty indexes focus against all original tabs, even when filtered.
            # This helper captures one OS window, so normalize its first prefix.
            seen_tab = False
            normalized = []
            for line in lines:
                if not seen_tab and line.strip() == 'new_os_window':
                    continue
                if line.startswith('new_tab'):
                    seen_tab = True
                normalized.append(f'focus_tab {focus}' if line.startswith('focus_tab ') else line)
            fd, tmp = tempfile.mkstemp(prefix='.session-', dir=final.parent)
            try:
                with os.fdopen(fd, 'w', encoding='utf-8') as f:
                    f.write('\n'.join(normalized)+'\n')
                    f.flush()
                    os.fsync(f.fileno())
                os.replace(tmp, final)
            finally:
                if os.path.exists(tmp): os.unlink(tmp)
        return 0
    if op in ('session-names', 'session-current', 'session-active', 'session-cycle', 'session-last') and args:
        target = context(snapshot, args[0])
        history_path = Path(state_dir, 'sessions', f'.live-history-{target.os_id}')
        try:
            with history_path.open() as f: history = f.read(65536).splitlines()[:50]
        except OSError: history = []
        files = sorted((f for f in Path(state_dir, 'sessions').glob('*') if f.is_file() and f.suffix in ('.kitty-session', '.kitty_session', '.session')), key=lambda f:f.stat().st_mtime, reverse=True)
        live = {str(w.get('session_name')) for t in target.host['tabs'] for w in t['windows'] if w.get('session_name')}
        ordered = list(dict.fromkeys(n for n in history+[f.stem for f in files] if n in live))
        active_tab, active_window = active_context(target)
        active = active_window.get('session_name', '')
        active = active if active in ordered else ''
        if op == 'session-names': print('\n'.join(ordered)) if ordered else None
        elif op == 'session-active': print(active) if active else None
        elif op == 'session-current': print(active or (ordered[0] if ordered else ''))
        elif op == 'session-last':
            previous = next((n for n in history if n in ordered and n != active), '')
            print(previous) if previous else None
        elif op == 'session-cycle':
            if len(args) != 2 or args[1] not in ('prev', 'next'): return 2
            print(cycle(ordered, active, args[1]))
        return 0
    return 2
