from pathlib import Path
import os
import sys

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fanout import GitCase, GIT, sh
import kittymux_worktrees as trees


class Ready(GitCase):
    def setUp(self):
        super().setUp()
        self.root = Path(self.repo)
        (self.root / ".git/info/exclude").write_text(".env\ndeps/\ncache/\n-flag\n")
        self.env = self.root / ".env"
        self.env.write_text("sample")
        self.env.chmod(0o600)
        (self.root / "deps").mkdir()
        (self.root / "deps/$(touch surprise)").write_text("sample")
        (self.root / "-flag").touch()

    def test_explicit_copy_and_guarded_cleanup(self):
        self.assertEqual(trees.selection(self.state, self.repo), [])
        trees.configure(self.state, self.repo, [".env", "deps", "-flag"])
        item = trees.create(self.state, self.repo, "lake", "claude")
        path = Path(item["path"])
        copy = path / ".env"
        self.assertEqual(copy.stat().st_mode & 0o777, 0o600)
        self.assertNotEqual(copy.stat().st_ino, self.env.stat().st_ino)
        self.assertFalse(copy.is_symlink())
        self.assertTrue((path / "deps/$(touch surprise)").is_file())
        self.assertTrue((path / "-flag").is_file())
        (path / "new").touch()
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        sh(GIT + ["add", "new"], path)
        sh(GIT + ["commit", "-qm", "change"], path)
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        sh(GIT + ["merge", "--ff-only", "lake"], self.repo)
        trees.remove(self.repo, item)
        self.assertFalse(path.exists())

    def test_replacement_checkout_is_not_ours_to_delete(self):
        item = trees.create(self.state, self.repo, "study", "codex")
        sh(GIT + ["worktree", "remove", item["path"]], self.repo)
        sh(GIT + ["worktree", "add", "-q", item["path"], "study"], self.repo)
        with self.assertRaises(ValueError):
            trees.remove(self.repo, item)
        self.assertTrue(Path(item["path"]).exists())

    def test_paths_and_links(self):
        (self.root / "cache").symlink_to(self.t)
        for name in (".git", "../r/.env", self.repo, "a.txt", "deps/../.env", "cache", "cache/r/.env", "a\n"):
            with self.assertRaises(ValueError, msg=name):
                trees.configure(self.state, self.repo, [name])
        trees.configure(self.state, self.repo, ["deps"])
        (self.root / "deps/link").symlink_to(self.env)
        with self.assertRaises(ValueError):
            trees.create(self.state, self.repo, "test", "claude")
        self.assertFalse((self.root / ".worktrees/test").exists())
        (self.root / ".worktrees").mkdir(exist_ok=True)
        os.rename(self.root / ".worktrees", self.root / "old")
        (self.root / ".worktrees").symlink_to(self.t)
        with self.assertRaises(ValueError):
            trees.create(self.state, self.repo, "test", "claude")
