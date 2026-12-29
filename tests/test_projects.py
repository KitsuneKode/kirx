import json
import os
from pathlib import Path
import sys
import tempfile
import unittest
from concurrent.futures import ThreadPoolExecutor

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))

import kittymux_place as place
import kittymux_projects as projects


class Projects(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.folder = str(self.root / "long name 日本")
        os.mkdir(self.folder)

    def test_identity(self):
        alias = self.root / "alias"
        alias.symlink_to(self.folder)
        self.assertEqual(place.project(str(alias))[0], self.folder)
        other = self.root / "other" / Path(self.folder).name
        other.mkdir(parents=True)
        self.assertNotEqual(place.project(str(other))[0], self.folder)
        git = Path(self.folder, ".git")
        git.mkdir()
        (git / "HEAD").write_text("ref: refs/heads/main")
        wt = self.root / "experiment"
        (wt / "src").mkdir(parents=True)
        gd = git / "worktrees" / "experiment"
        gd.mkdir(parents=True)
        (gd / "commondir").write_text("../..")
        (gd / "HEAD").write_text("ref: refs/heads/idea")
        (wt / ".git").write_text("gitdir: " + str(gd))
        root, facts = place.project(str(wt / "src"))
        self.assertEqual((root, facts.worktree, facts.branch), (self.folder, "experiment", "idea"))

    def test_save_keeps_only_programs_folders_and_splits(self):
        secret = "sbp_" + "x" * 24
        windows = [dict(id=i, cwd=self.folder, cmdline=cmd, env={"VALUE": secret}, title="private")
                   for i, cmd in enumerate([["claude", "--token", secret, "private"], ["pnpm", "dev"],
                                            ["sh", "-c", "private"]], 1)]
        groups = [dict(id=i+5, window_ids=[i]) for i in range(1, 4)]
        pairs = dict(one=6, two=dict(horizontal=False, one=7, two=8), bias=.6)
        tab = dict(windows=windows, layout="splits", layout_state=dict(pairs=pairs, all_windows=dict(window_groups=groups)))
        plan = projects.capture(tab)
        self.assertEqual([p["argv"] for p in plan["panes"]], [["claude"], ["pnpm", "dev"], ["sh"]])
        self.assertEqual([(p["where"], p["anchor"], p["bias"]) for p in plan["panes"][1:]],
                         [("vsplit", 0, 40), ("hsplit", 1, 50)])
        projects.update(self.root, self.folder, start=plan)
        state = self.root / "projects.json"
        self.assertEqual(state.stat().st_mode & 0o777, 0o600)
        for word in ("private", "VALUE", "token", secret):
            self.assertNotIn(word, state.read_text())
        plan["panes"][0]["argv"] = ["sh", "-c", "bad"]
        with self.assertRaises(ValueError):
            projects.update(self.root, self.folder, start=plan)
        self.assertNotIn("bad", state.read_text())
        with self.assertRaises(ValueError):
            projects.update(self.root, "/" + secret, start=projects.shell(self.folder))

    def test_concurrent_writers_and_removal(self):
        paths = [str(self.root / str(i)) for i in range(20)]
        with ThreadPoolExecutor(4) as pool:
            list(pool.map(lambda p: projects.update(self.root, p, start=projects.shell(p)), paths))
        self.assertEqual(set(projects.load(self.root)), set(paths))
        projects.update(self.root, paths[0], remove=True)
        self.assertEqual(set(projects.load(self.root)), set(paths[1:]))

    def test_history_is_bounded_sorted_and_private(self):
        rec = dict(cwd=self.folder, argv=["unused"], last=100, tab="First", agent="claude")
        records = {"claude:a": rec, "codex:b": dict(rec, last=200, agent="codex", tab="Second"),
                   "codex:c": dict(rec, open=True, kitty_pid=os.getpid()), "codex:d": dict(rec, cwd="/")}
        file = self.root / "agent-sessions.json"
        file.write_text(json.dumps(dict(records=records)))
        rows = projects.history(self.root, self.folder, now=300)
        self.assertEqual([r["title"] for r in rows], ["Second", "First"])
        self.assertEqual(rows[0]["action"], {"op": "reopen", "key": "codex:b"})
        self.assertNotIn("unused", str(rows))
        file.write_bytes(b" " * projects.HISTORY_BYTES + b"{}")
        self.assertEqual(projects.history(self.root, self.folder), [])
