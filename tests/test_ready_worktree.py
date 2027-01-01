"""Worktrees kirX makes, puts in the Trash and brings back. Real repositories with sample content, a Trash in a synthetic home."""
import contextlib
import errno
import io
import os
from pathlib import Path
import re
import shutil
import stat
import subprocess
import sys
import threading
import time
from types import SimpleNamespace
from unittest.mock import patch

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_fanout import GitCase, GIT, sh
import kittymux_copies as copies
import kittymux_trash as trash
import kittymux_worktrees as trees

GIT = [*GIT, "-c", "protocol.file.allow=always"]
SEEN = None        # While a list: every deletion, truncation and program the feature under test asks for.
MINE = threading.get_ident()       # Other tests leave threads behind that run programs of their own.


def _watch(event, args):
    if SEEN is None or threading.get_ident() != MINE:
        return
    if event in ("os.remove", "shutil.rmtree", "os.truncate"):
        SEEN.append((event, os.fspath(args[0])))
    elif event == "os.rename" and os.path.lexists(args[1]):
        SEEN.append(("replace", os.fspath(args[1])))
    elif event == "open" and args[2] and args[2] & os.O_TRUNC and isinstance(args[0], (str, bytes)) and os.path.isfile(args[0]):
        SEEN.append(("truncate", os.fspath(args[0])))
    elif event == "subprocess.Popen":
        SEEN.append(("run", [os.fsdecode(a) for a in args[1]]))


sys.addaudithook(_watch)
HARMLESS = {"status", "remote", "rev-list", "rev-parse", "cat-file", "for-each-ref", "log", "ls-files", "check-ignore", "show-ref", "check-ref-format",
            "config", "update-ref"}


def harmful(seen, state):
    """What is left after kirX's own small files: its records, its .trashinfo notes, its lock and the parts of an unfinished copy."""
    own = re.compile(re.escape(state) + r"/|.*/\.?Trash(-\d+)?(/\d+)?/info/[^/]+\.trashinfo$|.*/\.git/worktrees/[^/]+/(locked|kirx-\w+)$|.*/\.kirx-copying/")
    bad = []
    for what, arg in seen:
        if what == "run":
            words = [w for i, w in enumerate(arg) if not w.startswith("-") and arg[i - 1] != "-c"]
            if words[0] in ("cp", "chmod") and ".kirx-copying/" in arg[-1]:
                continue        # Both only write to the last path.
            if words[0] != "git" or words[1] not in HARMLESS and words[1:3] not in (["worktree", "add"], ["worktree", "repair"], ["worktree", "unlock"]):
                bad.append(arg)
        elif not own.match(os.fsdecode(arg)):
            bad.append((what, arg))
    return bad


class Ready(GitCase):
    def setUp(self):
        super().setUp()
        self.root, self.home = Path(self.repo), Path(self.t, "home")
        for context in (patch.dict(os.environ, HOME=str(self.home), XDG_DATA_HOME=str(self.home / "share"), GIT_CONFIG_GLOBAL="/dev/null"),):
            context.start()
            self.addCleanup(context.stop)
        (self.root / ".git/info/exclude").write_text(".env\ndeps/\ncache/\n-flag\nlocal/\nnode_modules/\n")
        for name, text in {".env": "sample", "deps/$(touch surprise)": "sample", "-flag": "", "sub/c.txt": "c\n"}.items():
            self.write(name, text)
        (self.root / ".env").chmod(0o600)
        sh(GIT + ["add", "sub"], self.repo)
        sh(GIT + ["commit", "-qm", "sub"], self.repo)
        self.said = []
        self.report = SimpleNamespace(label="", say=self.said.append)

    def write(self, name, text, root=None):
        path = Path(root or self.root, name)
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
        return path

    def git(self, cwd, *args, data=None, ok=True, **env):
        out = subprocess.run([*GIT, *args], cwd=cwd, input=data, capture_output=True, text=True, env={**os.environ, **env})
        self.assertFalse(ok and out.returncode, out.stderr)
        return out.stdout.strip()

    def commit(self, tree, name, text="text\n"):
        self.write(name, text, tree)
        self.git(tree, "add", "-A")
        self.git(tree, "commit", "-qm", name)
        return self.git(tree, "rev-parse", "HEAD")

    def act(self, run, *args):
        """Every call into the feature goes through here, and none may delete anything of a person's."""
        global SEEN
        SEEN = []
        try:
            return run(*args)
        finally:
            seen, SEEN = SEEN, None
            self.assertEqual(harmful(seen, self.state), [])

    def make(self, name="lake", base="HEAD"):
        return Path(self.act(trees.create, self.state, self.repo, name, "codex", base, self.report)["path"])

    def away(self, name="lake"):
        return Path(self.act(trees.put_away, self.state, self.repo, str(name))["trash"])

    def back(self, name="lake"):
        return self.act(trees.restore, self.state, self.repo, str(name))

    def view(self, tree):
        """All a person can see: names, kinds, modes, contents, links, and what git says."""
        seen, top = {}, os.fsencode(str(tree))
        for root, dirs, names in os.walk(top):
            for name in dirs + names:
                path = os.path.join(root, name)
                mode = os.lstat(path).st_mode
                seen[os.path.relpath(path, top)] = (mode, os.readlink(path) if stat.S_ISLNK(mode) else Path(os.fsdecode(path)).read_bytes() if stat.S_ISREG(mode) else "")
        return seen, self.git(tree, "status", "--porcelain=v2", "--branch", "--ignored", "-uall").replace(str(tree), "TREE")

    def reach(self, tree):
        """Every object this checkout's refs, index, reflog and stopped operations lead to."""
        admin = trees._admin(tree)
        ids = self.git(tree, "rev-list", "--objects", "--all", "--reflog", "--indexed-objects", "HEAD").split("\n")
        for path in admin.rglob("*"):
            if path.is_file() and path.name != "index" and "modules" not in path.relative_to(admin).parts:
                ids += re.findall(rb"\b[0-9a-f]{40}\b".decode(), path.read_bytes().decode("latin1"))
        rows = self.git(self.repo, "cat-file", "--batch-check", data="".join(i.split()[0] + "\n" for i in ids if i)).split("\n")
        return {row.split()[0] for row in rows if not row.endswith("missing")}

    def year(self):
        """What git does on its own in a year, at once."""
        self.git(self.repo, "reflog", "expire", "--expire=now", "--expire-unreachable=now", "--all")
        self.git(self.repo, "worktree", "prune", "--expire=now")
        self.git(self.repo, "gc", "-q", "--prune=now")

    def missing(self, ids):
        return [r for r in self.git(self.repo, "cat-file", "--batch-check", data="\n".join(ids) + "\n").split("\n") if r.endswith("missing")]

    def assertTidy(self):
        self.assertEqual(self.git(self.repo, "for-each-ref", "refs/kirx"), "")
        self.assertEqual([p for p in self.root.glob(".git/worktrees/*/locked") if p.read_text().startswith(trees.LOCK)], [])
        for info in self.home.rglob("*.trashinfo"):
            self.assertTrue(Path(info.parent.parent, "files", info.stem).exists(), info)

    def round_trip(self, tree, name=None):
        before, ids = self.view(tree), self.reach(tree)
        there = self.away(name or tree.name)
        self.assertFalse(tree.exists())
        self.year()
        self.assertEqual(self.missing(ids), [])
        self.assertEqual(self.back(name or tree.name), (str(tree), ""))
        self.assertFalse(there.exists())
        self.assertEqual(self.view(tree), before)
        self.assertEqual(self.missing(ids), [])

    # ── nothing is lost ───────────────────────────────────────────────────────
    def test_the_watch_sees_a_deletion(self):
        global SEEN
        mine = self.write("mine", "text")
        for run in (lambda: os.unlink(mine), lambda: shutil.rmtree(self.root / "deps"), lambda: open(self.root / "a.txt", "w").close(),
                    lambda: os.replace(self.root / "-flag", self.root / ".env"), lambda: self.git(self.repo, "clean", "-n")):
            SEEN = []
            try:
                run()
            finally:
                seen, SEEN = SEEN, None
            self.assertTrue(harmful(seen, self.state), seen)

    def test_every_kind_of_work_comes_back_after_a_year(self):
        def selected(tree):        # The copy is the last one.
            (self.root / ".env").unlink()
            self.write(".env", "edited", tree)

        def reset(tree):
            self.commit(tree, "gone")
            self.git(tree, "reset", "-q", "--hard", "HEAD~1")

        def amended(tree):
            self.commit(tree, "first")
            self.git(tree, "commit", "-q", "--amend", "-m", "second")

        def private(tree):
            self.git(tree, "checkout", "-q", "--detach")
            self.git(tree, "update-ref", "refs/worktree/keep", self.commit(tree, "only"))
            self.git(tree, "checkout", "-q", "-")

        def detached(tree):
            self.git(tree, "checkout", "-q", "--detach")
            self.commit(tree, "only")

        def index(tree):
            self.write("staged", "staged", tree)
            self.git(tree, "add", "staged")
            self.write("staged", "then edited", tree)

        def hidden(tree):
            self.git(tree, "update-index", "--skip-worktree", "a.txt")
            self.write("a.txt", "hidden", tree)

        def filtered(tree):
            self.git(tree, "config", "filter.strip.clean", "grep -v OUTPUT")
            self.write(".gitattributes", "*.nb filter=strip\n", tree)
            self.write("x.nb", "code\nOUTPUT hours of work\n", tree)
            self.git(tree, "add", "-A")
            self.git(tree, "commit", "-qm", "notebook")

        def cased(tree):
            self.git(tree, "config", "core.ignorecase", "true")
            self.write("A.TXT", "a different file", tree)

        def odd(tree):
            (tree / "local").mkdir()
            Path(os.fsdecode(os.fsencode(tree) + b"/local/\xff\n")).write_text("odd")
            os.mkfifo(tree / "local/pipe")
            (tree / "local/out").symlink_to(self.t)
            (tree / "local").chmod(0o500)
            self.addCleanup(lambda: [p.chmod(0o700) for p in Path(self.t).rglob("local")])

        def clone(tree):
            self.git(self.t, "clone", "-q", self.repo, str(tree / "deps/inner"))
            self.commit(tree / "deps/inner", "only here")

        def bare(tree):
            self.git(self.t, "clone", "-q", "--bare", self.repo, str(tree / "deps/store.git"))

        kinds = (selected, reset, amended, private, detached, index, hidden, filtered, cased, odd, clone, bare)
        copies.configure(self.state, self.repo, [".env"])
        for kind in kinds:
            with self.subTest(kind=kind.__name__):
                tree = self.make(kind.__name__)
                kind(tree)
                ids = self.reach(tree)
                self.round_trip(tree)
                if kind in (reset, amended):        # In place again with an empty reflog: only the spare ref is left to hold these.
                    self.git(self.repo, "gc", "-q", "--prune=now")
                    self.assertEqual(self.missing(ids), [])
        trees_left = [self.make("plain-" + str(n)) for n in range(2)]
        self.round_trip(trees_left[0])
        self.assertTidyExceptKept()

    def assertTidyExceptKept(self):
        """Commits the reflog forgot in the meantime keep their spare ref, or the next gc would take them."""
        for row in self.git(self.repo, "for-each-ref", "--format=%(refname) %(objectname)", "refs/kirx").splitlines():
            ref, oid = row.split()
            self.assertIn(ref.split("/")[3], ("reset", "amended", "private"))
            self.assertEqual(ref.split("/")[4], oid)

    def test_a_stopped_operation_goes_on_after_the_restore(self):
        def rebase(tree):
            for name in "xyz":
                self.commit(tree, name)
            self.git(tree, "rebase", "-i", "HEAD~2", GIT_SEQUENCE_EDITOR="sed -i 1s/pick/edit/")
            return lambda: self.git(tree, "rebase", "--continue") or self.assertTrue((tree / "z").exists())

        def merge(tree):
            self.git(self.repo, "checkout", "-qb", "other")
            self.commit(self.repo, "other.txt")
            self.git(self.repo, "checkout", "-q", "main")
            self.write("a.txt", "not committed\n", tree)
            self.git(tree, "merge", "-q", "--autostash", "--no-commit", "--no-ff", "-s", "ours", "other", ok=False)
            self.assertNotEqual((tree / "a.txt").read_text(), "not committed\n")
            return lambda: self.git(tree, "merge", "--abort") or self.assertEqual((tree / "a.txt").read_text(), "not committed\n")

        def mail(tree):
            patch_ = ("From 1 Mon Sep 17 00:00:00 2001\nFrom: t <t@t>\nDate: Mon, 1 Jan 2026 00:00:00 +0000\nSubject: [PATCH] only here\n\n---\n"
                      "diff --git a/a.txt b/a.txt\n--- a/a.txt\n+++ b/a.txt\n@@ -1 +1 @@\n-zzz\n+PIPED\n-- \n2\n")
            self.git(tree, "am", data=patch_, ok=False)
            return lambda: self.assertIn("PIPED", self.git(tree, "am", "--show-current-patch=raw"))

        def bisect(tree):
            for name in "xyz":
                self.commit(tree, name)
            self.git(tree, "bisect", "start", "HEAD", "HEAD~3")
            return lambda: self.git(tree, "bisect", "good") and self.git(tree, "bisect", "reset")

        for kind in (rebase, merge, mail, bisect):
            with self.subTest(kind=kind.__name__):
                tree = self.make(kind.__name__)
                go_on = kind(tree)
                self.round_trip(tree)
                go_on()

    def test_checkouts_and_submodules_inside_it_work_after_the_restore(self):
        other = self.git(self.t, "init", "-qb", "main", "lib") or Path(self.t, "lib")
        self.commit(other, "lib.txt")
        self.git(self.repo, "submodule", "add", "-q", str(other), "mod")
        self.git(self.repo, "commit", "-qm", "module")
        tree = self.make()
        self.git(tree, "submodule", "update", "-q", "--init")
        mine = self.commit(tree / "mod", "only here")
        self.git(self.repo, "worktree", "add", "-qb", "inner", str(tree / "deps/inner"))
        self.git(tree / "deps/inner", "checkout", "-q", "--detach")
        inner = self.commit(tree / "deps/inner", "detached work")
        for taken in (False, True):
            with self.subTest(place_taken=taken):
                there = self.away()
                self.year()
                self.assertEqual(self.git(there / "deps/inner", "rev-parse", "HEAD"), inner)
                if taken:
                    self.write("note", "somebody's", tree)
                folder, note = self.back()
                self.assertEqual((folder, note), (str(tree) + ("-2" if taken else ""), ""))
                self.assertEqual(self.git(Path(folder, "mod"), "rev-parse", "HEAD", "--show-toplevel"), f"{mine}\n{folder}/mod")
                self.assertEqual(self.git(Path(folder, "deps/inner"), "rev-parse", "HEAD"), inner)
                self.assertIn(f"{folder}/deps/inner ", self.git(self.repo, "worktree", "list"))
                self.git(folder, "status")
        self.assertEqual((tree / "note").read_text(), "somebody's")
        self.assertTidy()
        self.assertEqual(self.away().name, "lake-2")
        self.assertEqual(self.back()[0], folder)

    def test_relative_links_and_a_lock_of_their_own(self):
        self.git(self.repo, "config", "worktree.useRelativePaths", "true")
        tree = self.make()
        self.git(self.repo, "worktree", "lock", "--reason", "mine", str(tree))
        self.round_trip(tree)
        self.assertEqual(next(self.root.glob(".git/worktrees/*/locked")).read_text().strip(), "mine")

    # ── the Trash ─────────────────────────────────────────────────────────────
    def test_the_note_is_one_a_file_manager_reads(self):
        tree = self.make("fix/ü#1")
        there = self.away("fix/ü#1")
        self.assertEqual(there, self.home / "share/Trash/files" / tree.name)
        note = Path(trash.note(there)).read_text().split("\n")
        self.assertEqual(note[:2], ["[Trash Info]", "Path=" + str(self.root) + "/.worktrees/fix-%C3%BC%231"])
        self.assertRegex(note[2], r"^DeletionDate=\d{4}-\d\d-\d\dT\d\d:\d\d:\d\d$")
        self.assertEqual(stat.S_IMODE((self.home / "share/Trash").stat().st_mode), 0o700)
        # The file manager restores it: a rename, and its note goes.
        os.rename(there, Path(self.t, "disk"))      # A new disk first: the same Trash with other inodes.
        shutil.copytree(Path(self.t, "disk"), there, symlinks=True)
        self.assertEqual(trees.where(trees.find(self.state, self.repo, "fix/ü#1")), str(there))
        shutil.rmtree(there)
        os.rename(Path(self.t, "disk"), tree)
        os.unlink(trash.note(there))
        self.git(tree, "status")
        self.assertEqual(self.back("fix/ü#1")[0], str(tree))
        self.assertTidy()

    def test_names_in_the_trash_are_never_reused(self):
        files = self.home / "share/Trash/files"
        (files / "lake").mkdir(parents=True)
        (files.parent / "info").mkdir()
        (files.parent / "info/lake.2.trashinfo").write_text("[Trash Info]\nPath=/elsewhere\n")
        self.make()
        self.assertEqual(self.away().name, "lake.3")
        self.assertEqual(sorted(p.name for p in (files.parent / "info").iterdir()), ["lake.2.trashinfo", "lake.3.trashinfo"])

    def test_a_note_cut_off_before_its_first_word_is_cleared(self):
        self.make()

        def cut(there, *_):
            Path(trash.note(there)).touch()
            raise KeyboardInterrupt
        with patch.object(trash, "_describe", side_effect=cut), self.assertRaises(KeyboardInterrupt):
            self.away()
        self.back()
        self.assertTidy()

    def test_another_disk_uses_its_own_trash_or_nothing_happens(self):
        tree, top, real = self.make(), Path(self.t), trash.rename_new
        before = self.view(tree)

        def apart(src, dst):
            if str(dst).startswith(str(self.home)) or "/.Trash-" in str(dst) and not works:
                raise OSError(errno.EXDEV, os.strerror(errno.EXDEV))
            real(src, dst)

        for works in (False, True):
            with patch.object(trash, "rename_new", side_effect=apart), patch.object(trash, "holding", return_value=str(top)):
                if not works:
                    with self.assertRaisesRegex(ValueError, "Nothing was moved.*another disk.*file manager"):
                        self.away()
                    self.assertEqual(self.view(tree), before)
                    self.assertTidy()
                else:
                    self.assertEqual(self.away(), top / f".Trash-{os.getuid()}/files/lake")
        self.back()
        self.assertEqual(self.view(tree), before)

    def test_an_emptied_trash_is_explained(self):
        tree = self.make()
        kept = self.commit(tree, "work")
        os.rename(self.away(), Path(self.t, "emptied"))
        with self.assertRaisesRegex(ValueError, "no longer in the Trash.*worktree unlock.*prune.*worktree add"):
            self.back()
        self.year()
        self.assertEqual(self.git(self.repo, "rev-parse", "lake"), kept)
        with self.assertRaisesRegex(ValueError, "another name"):
            self.make()

    def test_a_record_git_gave_to_somebody_else_is_said(self):
        tree = self.make()
        self.write("mine", "keep", tree)
        self.away()
        self.git(self.repo, "worktree", "add", "-q", "-f", "-f", str(tree), "lake")
        folder, note = self.back()
        self.assertRegex(note, "do not run git")
        self.assertEqual(Path(folder, "mine").read_text(), "keep")

    # ── what a rename cannot make safe ────────────────────────────────────────
    def test_mounts_are_refused_also_when_they_appear_during_the_move(self):
        tree = self.make()
        before, real, late = self.view(tree), trash.mounts(), []
        for path in (str(tree), f"{tree}/sub"):
            with patch.object(trash, "mounts", return_value={**real, path: "ext4"}), self.assertRaisesRegex(ValueError, f"{path} is mounted.*umount"):
                self.away()
        rename = trash.rename_new

        def mount(src, dst):
            rename(src, dst)
            late[:] = [f"{dst}/sub"] if not late else [f"{tree}/sub"]
        with patch.object(trash, "rename_new", side_effect=mount), patch.object(trash, "mounts", side_effect=lambda: {**real, **dict.fromkeys(late, "ext4")}):
            with self.assertRaisesRegex(ValueError, "umount"):
                self.away()
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

    def test_mount_list_reads_escaped_names(self):
        row = b"36 35 98:0 /a /mnt/two\\040words\\134 rw,noatime shared:1 - btrfs /dev/x rw\n"
        with patch.object(Path, "read_bytes", return_value=row):
            self.assertEqual(trash.mounts(), {"/mnt/two words\\": "btrfs"})

    def test_only_worktrees_and_strangers_only_by_path(self):
        other = Path(self.t, "other")
        self.git(self.repo, "worktree", "add", "-qb", "theirs", str(other))
        with self.assertRaisesRegex(ValueError, "full path.*git worktree list"):
            self.away("theirs")
        for path in (self.repo, str(self.root / "deps"), self.t, str(other / "sub")):
            with self.assertRaisesRegex(ValueError, "git worktree list", msg=path):
                self.away(path)
        self.round_trip(other, str(other))
        self.git(self.t, "clone", "-q", "--bare", self.repo, "store.git")
        for path in ("store.git", "home"):
            Path(self.t, path).mkdir(exist_ok=True)
            with self.assertRaisesRegex(ValueError, "main checkout"):
                trees.main_checkout(os.path.join(self.t, path))

    # ── at the same time ──────────────────────────────────────────────────────
    def test_a_program_keeps_writing_through_the_move(self):
        tree = self.make()
        code = "import sys,time,itertools\nprint('up',flush=True)\nfor i in itertools.count():\n open(f'local.{i}','w').write(str(i));print(i,flush=True);time.sleep(.001)"
        with subprocess.Popen([sys.executable, "-c", code], cwd=tree, stdout=subprocess.PIPE, text=True) as writer:
            writer.stdout.readline()
            there = self.away()
            time.sleep(.05)
            writer.kill()
            last = int(writer.stdout.read().split()[-1])
        self.assertEqual([(there / f"local.{i}").read_text() for i in range(last + 1)], [str(i) for i in range(last + 1)])
        self.back()
        self.assertEqual(len(list(tree.glob("local.*"))) >= last + 1, True)

    def test_two_at_once(self):
        tree, done = self.make(), []
        before = self.view(tree)

        def go(run):
            try:
                done.append(run(self.state, self.repo, "lake"))
            except ValueError as e:
                done.append(str(e))
        for run in (trees.put_away, trees.restore):
            done.clear()
            threads = [threading.Thread(target=go, args=(run,)) for _ in range(4)]
            [t.start() for t in threads]
            [t.join() for t in threads]
            self.assertEqual(sum(not isinstance(d, str) for d in done), 1)
            self.assertTrue(all("try again" in d or "already in" in d or "not in the Trash" in d for d in done if isinstance(d, str)), done)
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

    def test_stopped_at_every_step(self):
        """A kill before each call that changes something, then the next command. A real SIGKILL gives the same states."""
        class Killed(BaseException):
            pass

        def stop_at(n, run):
            left = [n]

            def wrap(real):
                def call(*args, **kw):
                    left[0] -= 1
                    if left[0] == 0:
                        raise Killed
                    return real(*args, **kw)
                return call
            with contextlib.ExitStack() as stack:
                for module, name in ((trees.fanout, "_git"), (trash, "rename_new"), (trash, "_describe"), (trees.files, "write_json"), (os, "link"), (os, "unlink"),
                                     (os, "mkdir")):
                    stack.enter_context(patch.object(module, name, side_effect=wrap(getattr(module, name))))
                try:
                    run()
                    return False
                except Killed:
                    return True

        tree = self.make()
        self.commit(tree, "gone")
        self.git(tree, "reset", "-q", "--hard", "HEAD~1")
        self.write("new", "untracked", tree)
        before, ids, steps = self.view(tree), self.reach(tree), 0
        for start, run in ((self.back, trees.put_away), (self.away, trees.restore)):
            n = 1
            while stop_at(n, lambda: run(self.state, self.repo, "lake")):
                self.assertEqual(self.missing(ids), [], (run, n))
                with contextlib.suppress(ValueError):
                    self.back()
                self.assertEqual(self.view(tree), before, (run, n))
                with contextlib.suppress(ValueError):
                    start()
                n += 1
                steps += 1
            with contextlib.suppress(ValueError):
                self.back()
        self.assertGreater(steps, 25)
        self.assertEqual(self.view(tree), before)
        self.assertTidy()

        copies.configure(self.state, self.repo, [".env", "deps"])
        n = 1
        while stop_at(n, lambda: trees.create(self.state, self.repo, f"new{n}", "codex")):
            name = f"new{n}"
            with self.subTest(create=n):
                if trees._record(self.state, self.repo, name).exists():
                    with self.assertRaisesRegex(ValueError, "unfinished.*finish.*put-away"):
                        self.make(name)
                    if not (self.root / ".worktrees" / name).exists():
                        with self.assertRaisesRegex(ValueError, "no folder yet.*finish"):
                            self.away(name)
                    elif n % 2:
                        self.away(name)
                        self.back(name)
                    self.act(trees.finish, self.state, self.repo, name, self.report)
                else:
                    self.make(name)
                made = self.root / ".worktrees" / name
                self.assertEqual([(made / p).read_text() for p in (".env", "deps/$(touch surprise)", "sub/c.txt")], ["sample", "sample", "c\n"])
                self.assertEqual(self.git(made, "status", "--porcelain"), "")
                self.assertFalse((made / copies.STAGE).exists())
            n += 1
        self.assertGreater(n, 15)

    # ── making one ────────────────────────────────────────────────────────────
    def test_copies_keep_modes_times_and_links(self):
        self.assertEqual(copies.selection(self.state, self.repo), [])
        self.write("deps/bin/run", "run").chmod(0o755)
        (self.root / "deps/link").symlink_to("bin/run")
        (self.root / "deps/bin").chmod(0o555)
        self.addCleanup(lambda: [p.chmod(0o755) for p in Path(self.t).rglob("bin")])
        copies.configure(self.state, self.repo, [".env", "deps", "-flag"])
        tree = self.make()
        for name in (".env", "-flag", "deps/$(touch surprise)", "deps/bin", "deps/bin/run", "deps/link"):
            old, new = (self.root / name).lstat(), (tree / name).lstat()
            self.assertEqual((old.st_mode, old.st_size), (new.st_mode, new.st_size), name)
            self.assertNotEqual(old.st_ino, new.st_ino)
            if stat.S_ISREG(old.st_mode):
                self.assertEqual(old.st_mtime_ns, new.st_mtime_ns)
        self.assertEqual((tree / "deps/link").readlink(), Path("bin/run"))

    def test_choices_that_are_not_plain_copies(self):
        (self.root / "cache").symlink_to(self.t)
        for name in (".git", "../r/.env", self.repo, "a.txt", "deps/../.env", "cache", "cache/r/.env", "a\n", "absent", "sub"):
            with self.assertRaisesRegex(ValueError, "kirx worktree files|Give a relative path|Check the spelling", msg=name):
                copies.configure(self.state, self.repo, [name])
        link = self.root / "deps/escape"
        for target in ("../../.env", str(self.root / ".env"), "../../r/deps", "nowhere"):
            link.symlink_to(target)
            with self.assertRaisesRegex(ValueError, "deps/escape.*link"):
                copies.configure(self.state, self.repo, ["deps"])
            link.unlink()
        copies.configure(self.state, self.repo, ["deps"])
        link.symlink_to(self.t)
        with self.assertRaisesRegex(ValueError, "leads out"):
            self.make()
        self.assertFalse((self.root / ".worktrees/lake").exists())
        link.unlink()
        self.git(self.t, "clone", "-q", self.repo, str(self.root / "deps/inner"))
        with self.assertRaisesRegex(ValueError, "repository of its own"):
            self.make()

    def test_a_link_in_the_branch_is_not_followed(self):
        outside = Path(self.t, "outside")
        outside.mkdir()
        self.write("cache/models/x", "model")
        copies.configure(self.state, self.repo, ["cache/models"])
        self.git(self.repo, "checkout", "-qb", "linked")
        os.rename(self.root / "cache", Path(self.t, "cache"))
        (self.root / "cache").symlink_to(outside)
        self.git(self.repo, "add", "-f", "cache")
        self.git(self.repo, "commit", "-qm", "link")
        self.git(self.repo, "checkout", "-q", "main")
        os.rename(Path(self.t, "cache"), self.root / "cache")
        self.make("lake", "linked")
        self.assertEqual(list(outside.iterdir()), [])
        self.assertIn("Left out 'cache/models'", str(self.said))

    def test_size_space_and_missing_files_are_said_first(self):
        copies.configure(self.state, self.repo, [".env", "-flag"])
        disk = os.statvfs(self.repo)
        full = SimpleNamespace(f_blocks=disk.f_blocks, f_frsize=disk.f_frsize, f_bavail=0)
        with patch.object(trash, "holding", return_value="/"), patch.object(trash, "mounts", return_value={"/": "ext4"}):
            with patch.object(copies.os, "statvfs", return_value=full), self.assertRaisesRegex(ValueError, "only 0 B is free.*Free some space"):
                self.make()
            self.assertFalse((self.root / ".worktrees/lake").exists())
        (self.root / "-flag").unlink()
        with patch.object(copies, "LARGE", 5):
            self.make()
        self.assertEqual(self.said, ["Skipping '-flag': it is not in the main checkout any more", "Copying 6 B of ignored files (.env)"])

    def test_a_full_disk_leaves_something_to_finish(self):
        copies.configure(self.state, self.repo, ["deps"])
        fake = self.write("bin/cp", """#!/bin/sh
for part; do :; done
mkdir -p "$part/bin"; printf %05000d 0 >"$part/bin/half"; chmod 500 "$part/bin"; sleep .5
echo "cp: error writing: No space left on device" >&2; exit 1
""", self.t)
        fake.chmod(0o755)
        self.write("deps/bin/half", "whole")
        with patch.dict(os.environ, PATH=f"{fake.parent}:{os.environ['PATH']}"):
            with self.assertRaisesRegex(ValueError, "No space left on device. lake is unfinished.*finish lake.*put-away lake"):
                self.make()
        self.assertEqual(self.report.label, "Copying deps, 5 KB of 11 B")
        self.act(trees.finish, self.state, self.repo, "lake", self.report)
        self.assertEqual(self.view(self.root / ".worktrees/lake/deps")[0], self.view(self.root / "deps")[0])

    def test_half_a_checkout_goes_to_the_trash_and_starts_over(self):
        real = trees.fanout._git

        def half(args, cwd, *rest):
            if args[:2] == ["worktree", "add"]:
                path = args[-2]
                self.git(self.repo, "worktree", "add", "-q", "--no-checkout", "-b", "lake", path)
                (trees._admin(path) / "index").unlink(missing_ok=True)
                (trees._admin(path) / "locked").write_text("initializing")
                self.write("a.txt", "on", path)
                self.write("mine", "a person's", path)
                raise KeyboardInterrupt
            return real(args, cwd, *rest)
        with patch.object(trees.fanout, "_git", side_effect=half), self.assertRaisesRegex(ValueError, "Stopped.*finish lake"):
            trees.create(self.state, self.repo, "lake", "codex")
        self.act(trees.finish, self.state, self.repo, "lake", self.report)
        tree = self.root / ".worktrees/lake"
        self.assertEqual(self.git(tree, "status", "--porcelain"), "")
        self.assertEqual((self.home / "share/Trash/files/lake/mine").read_text(), "a person's")
        self.assertIn("Starting over", str(self.said))

    def test_names_that_cannot_be_made(self):
        self.git(self.repo, "branch", "fix")
        with self.assertRaisesRegex(ValueError, "refs/heads/fix.*Nothing was made.*another branch name"):
            self.make("fix/login")
        self.assertFalse(trees._record(self.state, self.repo, "fix/login").exists())
        for name, why in (("fix", "already exists.*worktree add"), ("-x", "fix/login"), ("a b", "fix/login"), ("", "fix/login")):
            with self.assertRaisesRegex(ValueError, why, msg=name):
                self.make(name)
        with self.assertRaisesRegex(ValueError, "git branch --all"):
            self.make("lake", "nowhere")
        for name in ("fix#12", "über", "user@x"):
            self.round_trip(self.make(name))
        self.make("lake")
        with self.assertRaisesRegex(ValueError, "already exists at .*another name"):
            self.make("lake")
        self.away()
        with self.assertRaisesRegex(ValueError, "in the Trash.*restore lake"):
            self.make("lake")

    # ── the command ───────────────────────────────────────────────────────────
    def command(self, *args, windows=(), status="idle", answer="", tty=True):
        from kirx_cli import projects
        ran, out = [], io.StringIO()
        data = [dict(id=1, tabs=[dict(id=1, windows=list(windows))])] if windows else [dict(id=1, tabs=[dict(id=1, windows=[dict(id=9, pid=9, cwd="/")])])]

        def run(argv, *rest):
            ran.append(argv)
            data[0]["tabs"].clear()
            return 0, ""
        with (patch.object(projects, "STATE", self.state), patch.object(projects, "_own_kitty_socket", return_value="mock-1"), patch.object(projects, "_ls", return_value=data),
              patch.object(projects.agents, "load_panes", return_value={"2": {"status": status}}), patch.object(projects, "_run", side_effect=run),
              patch.object(projects, "_ask", return_value=answer) as ask, patch.object(projects.sys, "stdin", SimpleNamespace(isatty=lambda: tty)),
              patch.object(projects.os, "getcwd", return_value=self.repo), contextlib.redirect_stdout(out), contextlib.redirect_stderr(out)):
            code = projects.project_cmd(["worktree", *args])
        return code, out.getvalue(), ran, ask.call_count

    def test_one_line_then_the_trash(self):
        tree = self.make()
        self.write("new", "x", tree)
        code, out, ran, asked = self.command("put-away", "lake")
        self.assertRegex(out, r"^Put away lake: 1 uncommitted file, no remote to push to, \d+ KB\. It goes to the Trash\nlake is in the Trash\. Bring it back with: kirx worktree restore lake\n$")
        self.assertEqual((code, ran, asked), (0, [], 0))
        self.assertIn("lake", self.command("restore")[1])
        self.assertEqual(self.command("restore", "lake")[:2], (0, f"lake is back in {tree}\n"))
        self.git(self.repo, "remote", "add", "origin", self.repo)
        self.git(self.repo, "fetch", "-q", "origin")
        self.commit(tree, "ahead")
        self.assertIn("0 uncommitted files, 1 commit not pushed", self.command("put-away", "lake")[1])

    def test_a_busy_agent_is_asked_about_and_its_tab_closed_only_after_a_yes(self):
        tree = self.make()
        token = trees.find(self.state, self.repo, "lake")["token"]
        mine = dict(id=2, pid=3, cwd=str(tree), user_vars=dict(kirx_worktree=token))
        shell = dict(id=4, pid=5, cwd=str(tree), user_vars={})
        for answer, flags, tty in (("", (), True), ("no", ("--yes",), True), ("", ("--yes",), False)):
            code, out, ran, asked = self.command("put-away", "lake", *flags, windows=(mine, shell), status="working", answer=answer, tty=tty)
            self.assertEqual((code, ran, asked), (1, [], int(tty)), out)
            self.assertTrue(tree.exists())
        code, out, ran, asked = self.command("put-away", "lake", windows=(mine, shell), status="working", answer="yes")
        self.assertEqual((code, asked, len(ran)), (0, 1, 1), out)
        self.assertIn(f"id:2 and pid:3 and var:kirx_worktree={token}", ran[0])
        self.assertFalse(tree.exists())
        self.back()
        self.assertEqual(self.command("put-away", "lake", "--yes", windows=(mine,))[3], 0)

    def test_slow_operation_reports_progress(self):
        from kirx_cli import projects
        with contextlib.redirect_stderr(io.StringIO()) as stream:
            with projects._progress("Preparing") as report:
                report.label = "Copying"
                time.sleep(1.15)
        self.assertIn("Copying… 1s", stream.getvalue())
