"""A module-level or runtime-namespace dict, list, set or deque that something keeps adding to is a leak waiting for a long enough session.
This lists every one that exists — both plain module globals and `sys.modules["_kittymux_*_rt"]` containers (including nested ones) — and why it is
safe. A new one fails this test: bound it (python/kittymux_bounded.py) or add a line here saying what bounds it."""
import ast
import glob
import os
import unittest
from unittest import mock

ROOT = os.path.join(os.path.dirname(__file__), "..")

SAFE = {
    ("sockets.py", "_LS_MEMO"): "one listing per socket in a single short-lived CLI command",
    ("kittymux_agents.py", "TOOLS"): "filled once at import from a constant table",
    ("kittymux_agents.py", "TOOL_MARKS"): "filled once at import from a constant table",
    ("kittymux_barsize.py", "_DEFAULTS"): "a fixed set of named fields; copied into sys.modules['_kittymux_barsize_rt'], never grown",
    ("kittymux_git.py", "_cache"): "capped at _CACHE_MAX, oldest dropped",
    ("kittymux_keymap.py", "_MOD_NAME"): "a copy of a constant table",
    ("pane-state.py", "_state"): "one entry per live window; popped in on_close",
    ("tab_bar.py", "_MEMO"): "emptied at the start of every pass (_per_pass)",
    ("tab_bar.py", "_dump_rows"): "test hook (KITTYMUX_BAR_DUMP), one row per tab id, off by default",
    ("tab_bar.py", "_AWI_CACHE"): "pruned past 64 entries by age",
    ("tab_bar.py", "_ERR_SEEN"): "capped by kittymux_bounded.seen_within",
}

SAFE_RT = {
    ("kittymux_ending.py", "_kittymux_ending_rt.panes"): "panes closed in the last 0.15 s; emptied by the one look after it, or when kitty quits",
    ("kittymux_undo.py", "_kittymux_undo_rt.kept"): "capped at MOST (10); every entry ends by a timer, 30 s to 5 min after its close",
    ("kittymux_focushist.py", "_kittymux_focus_rt.bookmarks"): "one pending focus per endpoint and session, capped at BOOKMARK_MAX",
    ("kittymux_focushist.py", "_kittymux_focus_rt.closed"): "capped at CLOSED_MAX and CLOSED_MAX_AGE_S by remember_closed",
    ("kittymux_focushist.py", "_kittymux_focus_rt.cwds"): "popped in on_close, swept against window_id_map and capped at CWDS_MAX",
    ("kittymux_letter.py", "_kittymux_letter_rt.slow"): "emptied when it passes 64 panes; an entry goes when its pane answers",
    ("kittymux_psp.py", "_kittymux_psp_rt.seen"): "capped at 1024 by kittymux_bounded.cap_newest",
    ("kittymux_reopen.py", "_kittymux_reopen_rt.claims"): "the open lock of the one layout this kitty took while it started; kept until it ends",
    ("kittymux_psp.py", "_kittymux_psp_rt.stale"): "capped at 256 by kittymux_bounded.cap_newest",
    ("kittymux_peek.py", "_kittymux_peek_rt.windows"): "one callback set per OS window, pruned against os_window_map in observe()",
    ("kittymux_pxbar.py", "_kittymux_pxbar_rt.expanded"): "pruned to live project groups in prune_expanded",
    ("kittymux_pxbar.py", "_kittymux_pxbar_rt.folds"): "pruned per OS window, fixed activity sections and live projects only",
    ("kittymux_pxbar.py", "_kittymux_pxbar_rt.view"): "one entry per OS window; dropped by clear() and prune()",
    ("kittymux_pxbar.py", "_kittymux_pxbar_rt.windows"): "one entry per OS window; pruned against os_window_map in publish()",
    ("kittymux_scan.py", "_kittymux_scan_rt.accounts"): "capped at 256 by kittymux_bounded.cap_newest",
    ("kittymux_scan.py", "_kittymux_scan_rt.alerted"): "pruned to live windows every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.autosave"): "fixed 4-key state dict (sig, since, last, pending)",
    ("kittymux_scan.py", "_kittymux_scan_rt.book"): "one entry per live agent window; pruned every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.changes"): "fixed 2-key state dict (procs, last)",
    ("kittymux_scan.py", "_kittymux_scan_rt.changes.last"): "cleared past 512 entries in _checkpoint",
    ("kittymux_scan.py", "_kittymux_scan_rt.changes.procs"): "capped at CHANGES_MAX (2) and drained by reap_children",
    ("kittymux_scan.py", "_kittymux_scan_rt.children"): "drained non-blockingly every scan_all tick and capped at CHILDREN_MAX",
    ("kittymux_scan.py", "_kittymux_scan_rt.decisions"): "deque(maxlen=DECISION_KEEP)",
    ("kittymux_scan.py", "_kittymux_scan_rt.journal"): "fixed state dict (recs, keys, dirty, flushed, beat, agents, seen)",
    ("kittymux_scan.py", "_kittymux_scan_rt.journal.keys"): "pruned to live agent windows every _journal_tick (even when journal is off)",
    ("kittymux_scan.py", "_kittymux_scan_rt.journal.recs"): "pruned to RECORD_MAX unpinned and MAX_AGE_S by _journal_prune_memory",
    ("kittymux_scan.py", "_kittymux_scan_rt.journal.seen"): "pruned to live windows every tick by closed_events",
    ("kittymux_scan.py", "_kittymux_scan_rt.mutes"): "only the latest set of muted window ids for this kitty",
    ("kittymux_scan.py", "_kittymux_scan_rt.panes"): "only the latest parsed watcher snapshot for this kitty",
    ("kittymux_scan.py", "_kittymux_scan_rt.prompt_on"): "one frozenset drawn from the fixed prompt features",
    ("kittymux_scan.py", "_kittymux_scan_rt.notified"): "pruned to live windows every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.pending_inbox"): "deque(maxlen=256), drained 8 per scan tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.prompt"): "pruned to live windows every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.prompt_seen"): "intersected with live windows every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.rings"): "intersected with live windows every _sync_rings tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.unread"): "intersected with live windows every scan_all tick",
    ("kittymux_scan.py", "_kittymux_scan_rt.unread_here"): "intersected with live windows every scan_all tick, beside unread",
    ("kittymux_scan.py", "_kittymux_scan_rt.verdicts"): "one entry per live agent window; pruned every scan_all tick",
    ("kittymux_timers.py", "_kittymux_timers_rt.stable"): "fixed set of (module, func) timer pairs pinned for process lifetime",
    ("palette-kit.py", "_kittymux_palette_rt.args"): "short-lived overlay kitten; holds one invocation's argv",
}

CONTAINERS = {"dict", "list", "set", "deque", "OrderedDict", "defaultdict"}


def _python_files():
    return sorted(glob.glob(os.path.join(ROOT, "python", "*.py")) + glob.glob(os.path.join(ROOT, "python", "collectors", "*.py"))
                  + glob.glob(os.path.join(ROOT, "python", "kirx_cli", "*.py")))


def _is_container(node) -> bool:
    if isinstance(node, ast.Tuple):
        return any(_is_container(item) for item in node.elts)
    if isinstance(node, (ast.Dict, ast.List, ast.Set)):
        return True
    if isinstance(node, ast.Call):
        fn = getattr(node.func, "id", getattr(node.func, "attr", None))
        if fn in CONTAINERS:
            return True
    return False


def _collect_nested(base: str, prefix: str, node, out: set) -> None:
    if isinstance(node, ast.Tuple):
        for item in node.elts:
            _collect_nested(base, prefix, item, out)
    if isinstance(node, ast.Dict):
        for k, v in zip(node.keys, node.values):
            if isinstance(k, ast.Constant) and isinstance(k.value, str) and _is_container(v):
                sub = f"{prefix}.{k.value}"
                out.add((base, sub))
                _collect_nested(base, sub, v, out)


def empty_containers():
    found = []
    for path in _python_files():
        with open(path, encoding="utf-8") as f:
            src = f.read()
        for node in ast.parse(src).body:
            if not isinstance(node, (ast.Assign, ast.AnnAssign)) or node.value is None:
                continue
            target = node.targets[0] if isinstance(node, ast.Assign) else node.target
            name = getattr(target, "id", None)
            v = node.value
            empty_literal = isinstance(v, (ast.Dict, ast.List, ast.Set)) and not (getattr(v, "keys", None) or getattr(v, "elts", None))
            constructor = isinstance(v, ast.Call) and getattr(v.func, "id", getattr(v.func, "attr", None)) in CONTAINERS
            if name and (empty_literal or constructor):
                found.append((os.path.basename(path), name))
    return found


def _rt_call_name(node) -> str | None:
    if (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setdefault"
            and node.args and isinstance(node.args[0], ast.Constant) and isinstance(node.args[0].value, str)):
        name = node.args[0].value
        if name.startswith("_kittymux_") and name.endswith("_rt"):
            return name
    return None


def rt_containers():
    """Every container attached to a `sys.modules["_kittymux_*_rt"]` runtime namespace, including nested dict containers."""
    found: set[tuple[str, str]] = set()
    for path in _python_files():
        with open(path, encoding="utf-8") as f:
            src = f.read()
        tree = ast.parse(src)
        base = os.path.basename(path)
        rt_vars: dict[str, str] = {}   # module-level alias -> "_kittymux_*_rt"
        helper_prefix: dict[str, str] = {}  # helper fn name (e.g. "_journal_rt") -> "_kittymux_scan_rt.journal"

        for node in tree.body:
            if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                ns = _rt_call_name(node.value)
                if ns:
                    rt_vars[node.targets[0].id] = ns
                    call = node.value.args[1] if len(node.value.args) > 1 else None
                    if isinstance(call, ast.Call):
                        for kw in call.keywords:
                            if kw.arg and _is_container(kw.value):
                                key = f"{ns}.{kw.arg}"
                                found.add((base, key))
                                _collect_nested(base, key, kw.value, found)
                        if (isinstance(call.func, ast.Call) and len(call.func.args) >= 3
                                and isinstance(call.func.args[2], ast.Dict)):
                            for k, v in zip(call.func.args[2].keys, call.func.args[2].values):
                                if isinstance(k, ast.Constant) and isinstance(k.value, str) and _is_container(v):
                                    key = f"{ns}.{k.value}"
                                    found.add((base, key))
                                    _collect_nested(base, key, v, found)
            elif isinstance(node, ast.If):
                for stmt in node.body:
                    if isinstance(stmt, ast.Assign) and len(stmt.targets) == 1 and isinstance(stmt.targets[0], ast.Attribute):
                        t = stmt.targets[0]
                        ns = rt_vars.get(getattr(t.value, "id", ""))
                        if ns and _is_container(stmt.value):
                            key = f"{ns}.{t.attr}"
                            found.add((base, key))
                            _collect_nested(base, key, stmt.value, found)
            elif isinstance(node, ast.FunctionDef):
                for stmt in node.body:
                    if (isinstance(stmt, ast.Return) and isinstance(stmt.value, ast.Call)
                            and isinstance(stmt.value.func, ast.Attribute) and stmt.value.func.attr == "setdefault"
                            and len(stmt.value.args) >= 2 and isinstance(stmt.value.args[0], ast.Constant)):
                        recv = stmt.value.func.value
                        if (isinstance(recv, ast.Call) and getattr(recv.func, "id", None) == "vars" and recv.args
                                and getattr(recv.args[0], "id", "") in rt_vars):
                            ns = rt_vars[recv.args[0].id]
                            helper_prefix[node.name] = f"{ns}.{stmt.value.args[0].value}"

        def record_setdefault(prefix: str, call: ast.Call) -> None:
            if (isinstance(call.func, ast.Attribute) and call.func.attr == "setdefault"
                    and len(call.args) >= 2 and isinstance(call.args[0], ast.Constant)
                    and isinstance(call.args[0].value, str) and _is_container(call.args[1])):
                key = f"{prefix}.{call.args[0].value}"
                found.add((base, key))
                _collect_nested(base, key, call.args[1], found)

        for node in ast.walk(tree):
            # Tuple elements may be local names (e.g. (sig, data)), so audit those too.
            if not isinstance(node, ast.Assign) or not (_is_container(node.value) or isinstance(node.value, ast.Tuple)):
                continue
            for target in node.targets:
                if not isinstance(target, ast.Subscript) or not isinstance(target.slice, ast.Constant):
                    continue
                recv = target.value
                if isinstance(recv, ast.Call) and getattr(recv.func, "id", None) == "vars" and recv.args:
                    ns = rt_vars.get(getattr(recv.args[0], "id", ""))
                    if ns and isinstance(target.slice.value, str):
                        key = f"{ns}.{target.slice.value}"
                        found.add((base, key))
                        _collect_nested(base, key, node.value, found)

        for fn in [n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef)]:
            local_aliases: dict[str, str] = {}
            for node in ast.walk(fn):
                if isinstance(node, ast.Assign) and len(node.targets) == 1 and isinstance(node.targets[0], ast.Name):
                    val = node.value
                    if (isinstance(val, ast.Call) and getattr(val.func, "id", None) == "vars" and val.args
                            and getattr(val.args[0], "id", "") in rt_vars):
                        local_aliases[node.targets[0].id] = rt_vars[val.args[0].id]
                    elif isinstance(val, ast.Call) and getattr(val.func, "id", None) in helper_prefix:
                        local_aliases[node.targets[0].id] = helper_prefix[val.func.id]
            for node in ast.walk(fn):
                if not (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.func.attr == "setdefault"):
                    continue
                recv = node.func.value
                if (isinstance(recv, ast.Call) and getattr(recv.func, "id", None) == "vars" and recv.args
                        and getattr(recv.args[0], "id", "") in rt_vars):
                    record_setdefault(rt_vars[recv.args[0].id], node)
                elif isinstance(recv, ast.Name) and recv.id in local_aliases:
                    record_setdefault(local_aliases[recv.id], node)
    return sorted(found)


class BoundedStateTests(unittest.TestCase):
    def test_unlisted_runtime_writes_are_detected(self):
        source = """
_RT = sys.modules.setdefault("_kittymux_example_rt", SimpleNamespace(cache=(0, {})))
def update():
    vars(_RT)["pending"] = []
    vars(_RT)["snapshot"] = (sig, data)
"""
        with mock.patch(__name__ + "._python_files", return_value=["example.py"]), \
                mock.patch("builtins.open", mock.mock_open(read_data=source)):
            for field in ("cache", "pending", "snapshot"):
                with self.subTest(field=field):
                    self.assertIn(("example.py", "_kittymux_example_rt." + field), set(rt_containers()) - SAFE_RT.keys())

    def test_every_module_level_container_has_a_reason(self):
        unlisted = [c for c in empty_containers() if c not in SAFE]
        self.assertEqual(unlisted, [], "a new module-level container: bound it with kittymux_bounded, then add (file, name): reason to SAFE in tests/test_bounded_state.py")

    def test_the_list_has_no_entries_for_things_that_are_gone(self):
        present = set(empty_containers())
        gone = [k for k in SAFE if k not in present]
        self.assertEqual(gone, [], "remove these from SAFE, they no longer exist")

    def test_every_rt_namespace_container_has_a_reason(self):
        unlisted = [c for c in rt_containers() if c not in SAFE_RT]
        self.assertEqual(unlisted, [], "a new _kittymux_*_rt container: bound it, then add (file, path): reason to SAFE_RT in tests/test_bounded_state.py")

    def test_the_rt_list_has_no_entries_for_things_that_are_gone(self):
        present = set(rt_containers())
        gone = [k for k in SAFE_RT if k not in present]
        self.assertEqual(gone, [], "remove these from SAFE_RT, they no longer exist")


if __name__ == "__main__":
    unittest.main()
