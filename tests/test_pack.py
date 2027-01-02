"""Packing a project for another computer: nothing of it is lost, no secret is in the file, and the repository is the same to the
last byte afterwards, also when the packing is killed. Real git, real repositories, the real script of the other side. Every
secret here is filler made at run time."""
import hashlib
import os
import re
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import unittest
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))
import kittymux_pack as P  # noqa: E402

KEY = "sbp_" + "x" * 40                       # shaped like a key, and nobody's
WORD = "filler-" + "y" * 20                   # a secret no pattern can know: only the file's name tells
GIT = {"GIT_CONFIG_GLOBAL": "/dev/null", "GIT_CONFIG_SYSTEM": "/dev/null", "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t",
       "GIT_COMMITTER_NAME": "t", "GIT_COMMITTER_EMAIL": "t@t",
       # a commit starts git's own upkeep in the background, and that writes into .git while a test watches it
       "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "maintenance.auto", "GIT_CONFIG_VALUE_0": "false"}


def everything(root):
    """Every file under `root`, .git too: mode, time and content."""
    got = {}
    for folder, dirs, files in os.walk(os.fsencode(root)):
        for name in dirs + files:
            path = os.path.join(folder, name)
            st = os.lstat(path)
            what = os.readlink(path) if os.path.islink(path) else b""
            if os.path.isfile(path) and not os.path.islink(path) and st.st_mode & 0o400:
                with open(path, "rb") as f:
                    what = hashlib.sha256(f.read()).digest()
            got[path] = st.st_mode, st.st_mtime_ns, what
    return got


class Case(unittest.TestCase):
    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.t = Path(t.name)
        self.far, self.state, self.repo, self.out = self.t / "far", self.t / "state", self.t / "web", self.t / "web.bundle"
        self.far.mkdir()
        self.enterContext(mock.patch.dict(os.environ, GIT))
        self.git("init", "-q", "-b", "login", str(self.repo), cwd=self.t)
        self.write("src/app.py", "one\n")
        self.write("README.md", "hello\n")
        self.write(".gitignore", "node_modules/\n*.log\n")
        self.commit("first")

    def git(self, *args, cwd=None, ok=True):
        r = subprocess.run(["git", *args], cwd=cwd or self.repo, capture_output=True, timeout=60)
        if ok and r.returncode:
            self.fail(f"git {args}: {r.stderr.decode()}")
        return r.stdout.decode("utf-8", "surrogateescape")

    def write(self, name, text, root=None):
        p = (root or self.repo) / name
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_bytes(text if isinstance(text, bytes) else text.encode())
        return p

    def commit(self, message="more"):
        self.git("add", "-A", "-f")
        self.git("commit", "-qm", message)

    def pack(self, folder=None):
        """Pack, and see that nothing in the project changed and nothing of ours was left behind."""
        before = everything(self.repo)
        try:
            return P.pack(str(folder or self.repo), str(self.out), str(self.state))
        finally:
            after = everything(self.repo)
            self.assertEqual([p for p in after.keys() | before.keys() if after.get(p) != before.get(p)], [], "packing wrote into the repository")
            self.assertEqual(list((self.state / "pack-tmp").iterdir()), [])
            self.assertFalse(Path(str(self.out) + ".part").exists())

    def unpack(self, name="web", ok=0):
        env = {"PATH": os.environ["PATH"], "HOME": str(self.far), **GIT}
        sent = shutil.copy(self.out, self.t / "sent.bundle")
        r = subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, name], env=env, cwd=self.far, capture_output=True, text=True)
        self.assertEqual(r.returncode, ok, r.stderr)
        self.assertEqual([x for x in os.listdir(self.far) if x.startswith(".kirx")], [], "left behind there")
        self.assertTrue(ok == 2 or not os.path.exists(sent), "the copy itself stayed there")
        return Path(r.stdout.splitlines()[-1]) if not ok else r.stderr

    def send(self):
        self.packed = self.pack()
        return self.unpack()

    def status(self, root):
        # without the locks: a plain `git status` may write the index anew, and the next comparison would blame the pack
        return sorted(self.git("--no-optional-locks", "status", "--porcelain", "-z", "--no-renames", cwd=root).split("\0"))

    def same(self, there, but=()):
        """The same commit, branch, staged files and changes there."""
        for args in (("rev-parse", "HEAD"), ("branch", "--show-current"), ("diff", "--cached", "--binary", "--no-renames"), ("log", "--format=%H %s")):
            self.assertEqual(self.git(*args, cwd=there), self.git(*args), args)
        self.assertEqual(self.status(there), [x for x in self.status(self.repo) if x[3:] not in but])

    def reach(self):
        """Every byte a person could get out of the file, unpacked by git itself."""
        bare = self.t / "opened"
        shutil.rmtree(bare, ignore_errors=True)
        self.git("init", "-q", "--bare", str(bare), cwd=self.t)
        self.git("fetch", "-q", str(self.out), "refs/*:refs/*", cwd=bare)
        r = subprocess.run("git cat-file --batch-all-objects --batch --unordered; git for-each-ref", shell=True, cwd=bare, capture_output=True)
        return r.stdout + self.out.read_bytes()

    def why(self, which):
        return {path: why for path, why in which}


class Work(Case):
    def test_staged_changed_deleted_new_and_half_staged_files_arrive_as_they_are(self):
        self.write("gone.txt", "x\n")
        self.write("run.sh", "#!/bin/sh\n")
        self.commit()
        self.write("src/app.py", "two\n")
        self.git("add", "src/app.py")
        self.write("src/app.py", "three\n")
        self.write("src/new.py", "new\n")
        self.write("added.py", "added\n")
        self.git("add", "added.py")
        (self.repo / "gone.txt").unlink()
        (self.repo / "run.sh").chmod(0o755)
        self.write("empty", "")
        self.write("node_modules/x/index.js", "big")
        self.write("debug.log", "noise")
        there = self.send()
        self.same(there)
        self.assertEqual((there / "src/app.py").read_text(), "three\n")
        self.assertTrue(os.access(there / "run.sh", os.X_OK))
        self.assertFalse((there / "node_modules").exists() or (there / "debug.log").exists())
        self.assertEqual(self.packed.changes, 6)
        self.assertEqual(self.why(self.packed.stays), {"node_modules/": "ignored", "debug.log": "ignored"})

    def test_a_clean_project_a_subfolder_and_a_second_send(self):
        self.packed = self.pack(self.repo / "src")
        self.same(self.unpack())
        self.assertEqual(self.packed.changes, 0)
        self.pack()
        self.assertEqual(self.unpack().name, "web-2")
        (self.far / "web-3").symlink_to("nowhere")
        self.pack()
        self.assertEqual(self.unpack().name, "web-4")

    def test_names_with_newlines_quotes_and_bytes_that_are_not_text(self):
        odd = ["a\nb.py", 'q"uote.py', "tab\there", " lead", "-rf", "é.txt", "back\\slash", ":(top)x", "*", os.fsdecode(b"raw\xff")]
        for name in odd[:5]:
            self.write(name, "1")
        self.commit()
        for name in odd:
            self.write(name, "2" + KEY[:3])
        self.same(self.send())

    def test_a_branch_and_a_tag_of_one_name(self):
        for branch in ("login", "heads/login", "heads/heads/x"):
            with self.subTest(branch):
                self.git("checkout", "-q", "-B", branch)
                self.git("tag", "-f", branch)
                packed = self.pack()
                there = self.unpack()
                self.assertEqual((packed.branch, self.git("symbolic-ref", "HEAD", cwd=there)), (branch, f"refs/heads/{branch}\n"))

    def test_a_rename_that_only_changes_case(self):
        self.git("mv", "README.md", "readme.md")
        os.rename(self.repo / "src/app.py", self.repo / "src/App.py")
        there = self.send()
        self.same(there)
        self.assertEqual(sorted(os.listdir(there / "src")), ["App.py"])

    def test_a_computer_that_cannot_hold_both_cases_says_so_and_keeps_nothing(self):
        self.write("Readme.md", "other\n")
        self.pack()
        real = shutil.which("git")
        self.write("git", f'#!/bin/sh\n"{real}" "$@"; e=$?\ncase " $* " in *" read-tree --reset -u "*) printf "hello\\n" > Readme.md;; esac\nexit $e\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertIn("differ only in case", self.unpack(ok=4))
        self.assertEqual(os.listdir(self.far), [])

    def test_links_go_as_links_and_what_they_point_to_outside_never_does(self):
        self.write("private/notes", WORD, self.t)
        (self.repo / "out").symlink_to(self.t / "private/notes")
        (self.repo / "dir").symlink_to(self.t / "private")
        (self.repo / "in").symlink_to("README.md")
        (self.repo / "through").symlink_to("src/app.py")        # out again, by way of src
        shutil.rmtree(self.repo / "src")
        (self.repo / "src").symlink_to(self.t / "private")
        there = self.send()
        self.same(there)
        self.assertEqual(os.readlink(there / "in"), "README.md")
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({p for p, why in self.packed.goes if why == "link to outside"}, {"out", "dir", "src", "through"})

    def test_links_to_outside_are_named_from_every_tree(self):
        (self.repo / "committed").symlink_to("../up")
        (self.repo / "deep").mkdir()
        (self.repo / "deep/fine").symlink_to("../README.md")
        (self.repo / "deep/loop").symlink_to("loop")
        self.commit()
        (self.repo / "staged").symlink_to("deep/../../up")
        self.git("add", "staged")
        (self.repo / "staged").unlink()
        (self.repo / "committed").unlink()
        (self.repo / "disk").symlink_to(self.repo / "README.md")     # inside here, and nowhere there
        self.send()
        self.assertEqual(sorted(self.packed.goes), [(x, "link to outside") for x in ("committed", "disk", "staged")])

    def test_a_file_that_became_a_folder_and_a_folder_that_became_a_file(self):
        self.write("lib/x.py", "x")
        self.commit()
        (self.repo / "README.md").unlink()
        self.write("README.md/deep/a", "a")
        self.write("README.md/.env", WORD)
        shutil.rmtree(self.repo / "lib")
        self.write("lib", "now a file")
        self.same(self.send(), but=["README.md/"])
        self.assertTrue((self.far / "web/README.md/deep/a").exists())
        self.assertNotIn(WORD.encode(), self.reach())

    def test_no_commit_yet_no_branch_and_a_worktree(self):
        self.git("checkout", "-q", "--detach")
        self.write("x", "x")
        self.same(self.send())
        tree = self.t / "tree"
        self.git("worktree", "add", "-q", "-b", "side", str(tree))
        self.write("y", "y", tree)
        self.packed = self.pack(tree)
        there = self.unpack("tree")
        self.assertEqual(self.git("branch", "--show-current", cwd=there), "side\n")
        self.assertEqual(self.status(there), self.status(tree))
        self.git("checkout", "-q", "--orphan", "fresh")
        self.pack()
        there = self.unpack("orphan")
        self.assertEqual(self.status(there), self.status(self.repo))

    def test_with_no_commit_yet_it_arrives_on_its_branch(self):
        for branch in ("fresh", "heads/login", "deep/er/x"):
            with self.subTest(branch):
                self.git("checkout", "-q", "--orphan", branch)
                self.write("x", branch)
                packed = self.pack()
                there = self.unpack()
                self.assertEqual((packed.branch, self.git("symbolic-ref", "HEAD", cwd=there)), (branch, f"refs/heads/{branch}\n"))
                self.assertEqual(self.git("for-each-ref", cwd=there), "")
                self.assertEqual(self.status(there), self.status(self.repo))

    def test_a_name_git_refuses_is_named(self):
        for name in ("sub/.GIT/x", "git~1", "sub/fine.txt"):
            self.write(name, "x")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("sub/.GIT/x", "git~1"), "git refuses its name"))
        self.assertTrue((there / "sub/fine.txt").exists())
        self.assertEqual(self.packed.new, ["sub/fine.txt"])

    def test_every_new_file_that_goes_is_named(self):
        self.write("staged.py", "s")
        self.git("add", "staged.py")
        for name in ("loose.py", "a/b.txt", ".env", "node_modules/x"):
            self.write(name, name)
        self.write("src/app.py", "two\n")
        self.send()
        self.assertEqual(self.packed.new, ["a/b.txt", "loose.py", "staged.py"])

    def test_new_files_whose_line_ends_change_are_named(self):
        self.git("config", "core.autocrlf", "input")
        self.write(".gitattributes", "kept.txt -text\nback.txt text eol=crlf\n")
        self.commit()
        for name in ("dos.txt", "kept.txt", "back.txt"):
            self.write(name, "a\r\nb\r\n")
        self.write("unix.txt", "a\nb\n")
        there = self.send()
        self.assertEqual(self.packed.goes, [("dos.txt", "other line ends")])
        self.assertEqual({x: (there / x).read_bytes() for x in ("dos.txt", "kept.txt", "back.txt")}, {"dos.txt": b"a\nb\n", "kept.txt": b"a\r\nb\r\n", "back.txt": b"a\r\nb\r\n"})

    def test_a_promised_file_is_new_and_not_staged(self):
        self.write("later.py", "later\n")
        self.git("add", "-N", "later.py")
        there = self.send()
        self.assertEqual(self.git("diff", "--cached", "--name-only", cwd=there), "")
        self.assertEqual((there / "later.py").read_text(), "later\n")

    def test_line_ends_are_kept_as_git_keeps_them_here(self):
        self.write("dos.txt", "a\r\nb\r\n")
        self.commit()
        self.write(".gitattributes", "* text=auto\n")
        self.write("dos.txt", "a\r\nc\r\n")
        there = self.send()
        self.assertEqual(self.git("diff", "--binary", cwd=there), self.git("diff", "--binary"))
        self.assertEqual((there / "dos.txt").read_bytes(), b"a\r\nc\r\n")

    def test_the_index_in_any_form(self):
        for key, value in (("core.splitIndex", "true"), ("index.version", "4"), ("core.untrackedCache", "true")):
            with self.subTest(key):
                self.git("config", key, value)
                self.write("src/app.py", key)
                self.git("add", "src/app.py")
                self.write("src/app.py", key + "!")
                self.git("status")
                self.pack()
                self.same(self.unpack())


class Kinds(Case):
    """Repositories that are more than files."""

    def test_an_unfinished_merge_or_rebase_is_refused_before_anything_is_made(self):
        self.git("checkout", "-qb", "other")
        self.write("README.md", "theirs\n")
        self.commit()
        self.git("checkout", "-q", "login")
        self.write("README.md", "ours\n")
        self.commit()
        for command, words in ((("merge", "other"), "Finish the merge first."), (("rebase", "other"), "Finish the rebase first.")):
            with self.subTest(command):
                self.git(*command, ok=False)
                with self.assertRaisesRegex(P.CannotPack, words):
                    self.pack()
                self.assertFalse(self.out.exists())
                self.git(command[0], "--abort")
        self.git("merge", "other", ok=False)
        (self.repo / ".git/MERGE_HEAD").unlink()           # a conflict without its merge, as `stash pop` leaves
        with self.assertRaisesRegex(P.CannotPack, "Resolve the conflicts first."):
            self.pack()

    def test_a_submodule_stays_and_is_named(self):
        sub = self.t / "sub"
        self.git("init", "-q", str(sub), cwd=self.t)
        self.write("inner", WORD, sub)
        self.git("add", ".", cwd=sub)
        self.git("commit", "-qm", "s", cwd=sub)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "libs/sub")
        self.git("commit", "-qm", "sub")
        self.write("libs/sub/inner", "changed " + WORD)
        self.write("src/app.py", "two\n")
        there = self.send()
        self.assertIn(("libs/sub", "submodule"), self.packed.stays)
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.git("ls-files", "--stage", "libs/sub", cwd=there), self.git("ls-files", "--stage", "libs/sub"))
        self.assertEqual((there / "src/app.py").read_text(), "two\n")

    def test_a_repository_inside_stays(self):
        self.git("init", "-q", str(self.repo / "nested"))
        self.write("nested/a", WORD)
        self.send()
        self.assertEqual(self.why(self.packed.stays), {"nested/": "another project"})
        self.assertNotIn(WORD.encode(), self.reach())

    def test_a_sparse_checkout_arrives_whole_and_nothing_reads_as_deleted(self):
        self.write("docs/big.md", "docs\n")
        self.commit()
        for extra in ([], ["--sparse-index"]):
            with self.subTest(extra):
                self.git("sparse-checkout", "set", "--cone", *extra, "src")
                self.assertFalse((self.repo / "docs").exists())
                self.write("src/app.py", "two\n")
                self.packed = self.pack()
                there = self.unpack()
                self.assertEqual((there / "docs/big.md").read_text(), "docs\n")
                self.assertEqual(self.status(there), ["", " M src/app.py"])
                self.assertEqual(self.packed.changes, 1)

    def filter(self, name, clean):
        """A clean filter that, like git-lfs, writes into .git when it runs."""
        self.write(".gitattributes", f"*.bin filter={name}\n")
        os.utime(self.write("big.bin", "the real thing\n"), (1, 1))     # older than the index, as in any project of more than a second
        self.git("config", f"filter.{name}.clean", f"sh -c 'touch .git/ran-$$; {clean}'")
        self.git("config", f"filter.{name}.smudge", "false")
        self.git("config", f"filter.{name}.required", "true")
        self.commit()

    def test_large_files_arrive_with_their_content_and_git_lfs_never_runs(self):
        self.filter("lfs", "echo pointer")
        self.write("src/app.py", "two\n")
        there = self.send()
        self.assertEqual((there / "big.bin").read_text(), "the real thing\n")
        self.assertEqual(self.git("show", ":big.bin", cwd=there), "pointer\n")
        self.assertEqual(self.packed.changes, 1)
        self.write("big.bin", "changed\n")
        self.assertEqual(self.pack().changes, 2)
        self.assertEqual((self.unpack() / "big.bin").read_text(), "changed\n")

    def test_what_git_crypt_keeps_closed_never_leaves_open(self):
        self.filter("git-crypt", "echo closed")
        self.write("big.bin", WORD)
        self.write("new.bin", WORD)
        self.write("loose.bin", "closed\n")
        self.git("add", "-f", "loose.bin")
        self.write("loose.bin", WORD)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("big.bin", "new.bin", "loose.bin"), "changed by a git filter"))
        self.assertEqual((there / "big.bin").read_text(), "closed\n")
        self.assertFalse((there / "loose.bin").exists())    # staged, and nobody can tell here whether it was closed

    def test_staged_under_a_filter_that_is_not_installed_stays(self):
        """Git stores the open words without a sound when the rule is there and the program is not."""
        self.write("old.bin", "committed\n")
        self.write(".gitattributes", "*.bin filter=git-crypt diff=git-crypt\n*.sec filter=age\n")
        self.commit()
        for name in ("old.bin", "new.bin", "deep/new.sec", "gone.bin", "promised.bin"):
            self.write(name, WORD + name)
        self.git("add", "old.bin", "new.bin", "deep/new.sec", "gone.bin")
        self.git("add", "-N", "promised.bin")
        (self.repo / "gone.bin").unlink()
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("old.bin", "new.bin", "deep/new.sec", "gone.bin", "promised.bin"), "changed by a git filter"))
        self.assertEqual((there / "old.bin").read_text(), "committed\n")
        self.assertNotIn(WORD.encode(), self.reach())

    def test_a_shallow_copy_sends_its_last_version(self):
        for i in range(4):
            self.write("n", str(i))
            self.commit()
        shallow = self.t / "shallow"
        self.git("clone", "-q", "--depth", "2", f"file://{self.repo}", str(shallow), cwd=self.t)
        self.repo = shallow
        self.write("n", "changed")
        self.write("m", "new")
        there = self.send()
        self.assertIn(("", "only the last version"), self.packed.goes)
        self.assertEqual(self.status(there), self.status(shallow))
        self.assertEqual(self.git("rev-parse", "HEAD^{tree}", cwd=there), self.git("rev-parse", "HEAD^{tree}"))

    def test_a_partial_copy_is_refused_when_something_was_never_downloaded(self):
        self.write("README.md", "newer\n")
        self.commit()
        self.git("config", "uploadpack.allowFilter", "true")
        for part in ("blob:none", "tree:0"):
            with self.subTest(part):
                there = self.t / part
                self.git("clone", "-q", "--no-checkout", f"--filter={part}", f"file://{self.repo}", str(there), cwd=self.t)
                before = everything(there)
                with self.assertRaisesRegex(P.CannotPack, "never downloaded"):
                    P.pack(str(there), "", str(self.state))
                self.assertEqual(everything(there), before)

    def test_somebody_elses_project_and_a_name_of_two_lines(self):
        real = shutil.which("git")
        anyone = self.write("system", "[safe]\n\tdirectory = *\n", self.t)          # as on GitHub's machines
        self.write("git", f'#!/bin/sh\nexport GIT_TEST_ASSUME_DIFFERENT_OWNER=1 GIT_CONFIG_SYSTEM="{anyone}"\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
        settings = self.write("global", "[safe]\n\tdirectory =\n", self.t)          # empty: forget what the system's said
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}", "GIT_CONFIG_GLOBAL": str(settings)}):
            with self.assertRaisesRegex(P.CannotPack, "belongs to somebody else.*safe.directory"):
                self.pack()
            settings.write_text(f"[safe]\n\tdirectory =\n\tdirectory = {self.repo}\n")
            self.assertEqual(self.pack().head, subprocess.check_output([real, "rev-parse", "HEAD"], cwd=self.repo, text=True).strip())
        self.repo = self.repo.rename(self.t / "we\nb")
        with self.assertRaisesRegex(P.CannotPack, "cannot read this folder"):
            self.pack()

    def test_a_folder_that_is_no_project_and_a_damaged_one(self):
        with self.assertRaisesRegex(P.CannotPack, "cannot read this folder"):
            P.pack(str(self.far), str(self.out), str(self.state))
        oid = self.git("rev-parse", "HEAD:README.md").strip()
        (self.repo / ".git/objects" / oid[:2] / oid[2:]).unlink()
        with self.assertRaises(P.CannotPack):
            self.pack()
        self.assertFalse(self.out.exists())


class Programs(Case):
    """Packing runs nothing that the person or the repository has set up."""

    def setUp(self):
        super().setUp()
        self.ran = self.t / "ran"
        self.script = self.write("script", f"#!/bin/sh\necho x >>'{self.ran}'\ncat\n", self.t)
        self.script.chmod(0o755)

    def hooks(self, *where):
        for name in ("fmt", "a b.c=d"):
            for event in ("post-index-change", "reference-transaction"):
                self.git("config", *where, "--add", f"hook.{name}.event", event)
            self.git("config", *where, f"hook.{name}.command", str(self.script))

    def test_hooks_that_are_settings_do_not_run(self):
        self.write("new.py", "x")
        for where in (("--local",), ("--global",)):
            with self.subTest(where), mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(self.t / "global")}):
                self.hooks(*where)
                self.pack()
                self.assertFalse(self.ran.exists())
                self.write("README.md", where[0])
                self.git("add", "README.md")                # the control: git itself does run them, where it knows such hooks
                if self.ran.exists():
                    self.ran.unlink()
                elif tuple(map(int, re.findall(r"\d+", self.git("version"))[:2])) >= (2, 98):
                    self.fail("the control saw nothing")
                for name in ("fmt", "a b.c=d"):
                    self.git("config", *where, "--remove-section", f"hook.{name}")

    def test_a_hook_or_lfs_that_is_set_up_while_it_packs_does_not_run(self):
        real, hits = P._Git.__call__, []

        def git(this, *args, **kw):
            if args[0] == "ls-files" and not hits:
                hits.append(1)
                self.hooks("--local")
                self.write(".gitattributes", "*.bin filter=lfs\n*.nb filter=nbstripout\n")
                for name in P.RAW_FILTERS:
                    self.git("config", f"filter.{name}.clean", str(self.script))
            return real(this, *args, **kw)
        self.write("new.bin", "x")
        self.write("new.nb", "y")
        with mock.patch.object(P._Git, "__call__", git):
            P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertTrue(hits)
        self.assertFalse(self.ran.exists())

    def test_no_filter_that_is_set_up_while_it_packs_runs(self):
        """At every git command: each that reads a file would run it, also the one that only compares."""
        real = P._Git.__call__
        for n in range(4):
            for command in ("ls-files", "diff-files", "update-index", "check-attr"):
                with self.subTest(command, n=n):
                    self.write("src/app.py", f"{command} {n}")
                    self.write("new.bin", "x")
                    turn = [n]

                    def git(this, *args, **kw):
                        if args[0] == command:
                            turn[0] -= 1
                            if turn[0] == -1:
                                self.write(".gitattributes", "* filter=mine\n")
                                self.git("config", "filter.mine.clean", str(self.script))
                                (self.repo / "README.md").touch()           # a new time and the same words: git reads it to tell
                        return real(this, *args, **kw)
                    with mock.patch.object(P._Git, "__call__", git):
                        P.pack(str(self.repo), "", str(self.state))
                    self.assertFalse(self.ran.exists())
                    self.ran.unlink(missing_ok=True)
                    self.git("config", "--remove-section", "filter.mine", ok=False)
                    (self.repo / ".gitattributes").unlink(missing_ok=True)

    def test_its_settings_for_reading_files_still_count(self):
        """What is ignored, which attributes hold and how line ends are kept, wherever the person wrote that down."""
        rules = self.write("rules", "*.secretish\n", self.t), self.write("attributes", "*.raw -text\n", self.t)
        self.git("config", "core.excludesFile", str(rules[0]))
        self.git("config", "core.attributesFile", str(rules[1]))
        self.git("config", "core.fileMode", "false")
        tree = self.t / "tree"
        self.git("worktree", "add", "-q", "-b", "side", str(tree))
        self.write(".git/info/exclude", "here-only\n")
        self.write(".git/info/attributes", "*.keep -text\n")
        settings = self.write("global", "[core]\n\tautocrlf = input\n", self.t)
        for root in (self.repo, tree):
            with self.subTest(root.name), mock.patch.dict(os.environ, {"GIT_CONFIG_GLOBAL": str(settings)}):
                for name in ("a.secretish", "here-only", "a.raw", "a.keep", "a.txt"):
                    self.write(name, "a\r\n", root)
                (root / "README.md").chmod(0o755)
                p = self.pack(root)
                there = self.unpack(root.name)
                self.assertEqual(self.why(p.stays), {"a.secretish": "ignored", "here-only": "ignored"})
                self.assertEqual([(there / f"a.{x}").read_bytes() for x in ("raw", "keep", "txt")], [b"a\r\n", b"a\r\n", b"a\n"])
                self.assertFalse(os.access(there / "README.md", os.X_OK))

    def test_a_signed_commit_is_not_checked_with_the_program_for_it(self):
        signed = self.git("cat-file", "commit", "HEAD").replace("\n\n", "\ngpgsig -----BEGIN PGP SIGNATURE-----\n \n filler\n -----END PGP SIGNATURE-----\n\n", 1)
        oid = self.git("hash-object", "-t", "commit", "-w", str(self.write("signed", signed, self.t))).strip()
        self.git("update-ref", "refs/heads/login", oid)
        self.git("config", "log.showSignature", "true")
        self.git("config", "gpg.program", str(self.script))
        self.pack()
        self.assertFalse(self.ran.exists())
        self.git("log", "-1")
        self.assertTrue(self.ran.exists(), "the control saw nothing")


class Secrets(Case):
    def test_a_copy_or_a_link_of_a_secret_in_a_project_inside_stays(self):
        sub = self.t / "sub"
        for folder in (sub, self.repo / "inner", self.repo / "node_modules/dep"):
            self.git("init", "-q", str(folder), cwd=self.t)
            self.write("deep/.env", f"{folder.name} {WORD}", folder)
            self.write("plain.txt", folder.name, folder)
            self.git("add", ".", cwd=folder)
            self.git("commit", "-qm", "s", cwd=folder)
        self.git("-c", "protocol.file.allow=always", "submodule", "add", "-q", str(sub), "libs/sub")
        self.git("commit", "-qm", "sub")
        for name in ("inner", "node_modules/dep", "libs/sub"):
            last = name.split("/")[-1]
            shutil.copy(self.repo / name / "deep/.env", self.repo / f"{last}-copy.txt")
            os.link(self.repo / name / "deep/.env", self.repo / f"{last}-link.txt")
            shutil.copy(self.repo / name / "plain.txt", self.repo / f"{last}-plain.txt")
        self.git("add", "inner-copy.txt", "sub-link.txt")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x for x, why in self.packed.stays if why == "the same as a secret"}, {f"{x}-{kind}.txt" for x in ("inner", "dep", "sub") for kind in ("copy", "link")})
        self.assertTrue(all((there / f"{x}-plain.txt").exists() for x in ("inner", "dep", "sub")))

    def test_projects_inside_with_too_many_files_to_look_at_keep_all_that_is_not_committed(self):
        self.git("init", "-q", str(self.repo / "inner"))
        for i in range(9):
            self.write(f"inner/{i}", "x")
        self.write("inner/z/.env", WORD)
        self.write("notes.txt", WORD)
        self.write("src/app.py", "two " + WORD)
        with mock.patch.object(P, "LOOK_MAX", 5):
            there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"": "too many files", "inner/": "another project", "notes.txt": "not compared", "src/app.py": "not compared"})
        self.assertEqual((there / "src/app.py").read_text(), "one\n")
        self.assertEqual(self.pack().changes, 1)

    def test_names_that_hold_secrets(self):
        secrets = (".env/prod.txt", "a/.env.d/x", "credentials.yml", "credentials.yaml", "secret.yml", "secrets.yaml", "prod.env.local", "my.env.example", "server.pem.bak",
                   "id_rsa.old", "credentials.json.orig", ".npmrc~", "a.key.bak~", "terraform.tfvars.json", ".aws/config", "home/.docker/config.json", ".env.example.bak")
        for name in secrets:
            self.assertTrue(P.secret_name(name), name)
        for name in (".env.example", "a/.env.sample", ".env.template/readme", "env/prod.txt", "vite-env.d.ts", "config", "docker/config.json", "notes.bak", "aws/config", ".venv/x", "a~"):
            self.assertFalse(P.secret_name(name), name)
        self.write(".env/prod.txt", WORD)
        self.write("server.pem.bak", WORD + "2")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {".env/prod.txt": "secret", "server.pem.bak": "secret"})

    def test_more_shapes_of_keys(self):
        for i, words in enumerate(("redis://:" + "z" * 12 + "@db.invalid/0", "-----BEGIN PGP " + "PRIVATE KEY BLOCK-----", "sk_" + "live_" + "x" * 24, "rk_" + "live_" + "x" * 24)):
            self.write(f"k{i}.txt", f"a\n{words}\n")
        for how in ("utf-16", "utf-16-le", "utf-16-be"):
            self.write(f"{how}.txt", f"a\nkey={KEY}\n".encode(how))
        self.write("fine.txt", "a\nredis://db.invalid/0\n".encode("utf-16"))
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("k0.txt", "k1.txt", "k2.txt", "k3.txt", "utf-16.txt", "utf-16-le.txt", "utf-16-be.txt"), "looks like a key"))
        self.assertTrue((there / "fine.txt").exists())

    def test_an_uncommitted_secret_stays_however_far_it_got(self):
        """New, staged, promised and changed after it was committed: four ways a file can hold something nobody has sent anywhere."""
        self.write(".env", "MODE=dev\n")
        self.commit()
        self.write(".env", WORD)
        self.git("add", "-f", ".env")
        self.write("new/.env.local", WORD)
        self.write("staged/server.pem", WORD)
        self.git("add", "-f", "staged/server.pem")
        self.write("promised/.npmrc", WORD)
        self.git("add", "-N", "promised/.npmrc")
        self.write("UPPER/.ENV", WORD)
        self.write("keys/id_ed25519", WORD)
        self.write(".env.example", "MODE=\n")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {
            ".env": "secret changes", "new/.env.local": "secret", "staged/server.pem": "secret", "promised/.npmrc": "secret",
            "UPPER/.ENV": "secret", "keys/id_ed25519": "secret"})
        self.assertEqual((there / ".env").read_text(), "MODE=dev\n")
        self.assertTrue((there / ".env.example").exists())
        self.assertIn((".env", "committed"), self.packed.goes)

    def test_the_search_can_see_a_secret(self):
        """The control: under a name that says nothing the same words do go, and `reach` finds them."""
        self.write("notes.txt", WORD)
        self.send()
        self.assertIn(WORD.encode(), self.reach())

    def test_a_key_inside_a_file_stays_and_the_committed_version_goes_instead(self):
        for i, text in enumerate((KEY, "-----BEGIN " + "PRIVATE KEY-----\n", "https://me:" + "z" * 12 + "@example.invalid/x")):
            self.write(f"new{i}.py", "a = 1\n" + text)
        self.write("src/app.py", "key = '" + KEY + "'\n")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {**{f"new{i}.py": "looks like a key" for i in range(3)}, "src/app.py": "key in the changes"})
        self.assertEqual(self.packed.goes, [])
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual((there / "src/app.py").read_text(), "one\n")

    def test_a_key_that_is_only_staged_is_found_too(self):
        for name in ("staged.py", "cleaned.py", "both.py", "deleted.py"):
            self.write(name, KEY)
        self.write("src/app.py", KEY)
        self.git("add", ".")
        self.write("cleaned.py", "gone from here, not from the index")
        self.write("both.py", KEY + "!")
        self.write("src/app.py", "gone here too")
        (self.repo / "deleted.py").unlink()
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {
            "staged.py": "looks like a key", "both.py": "looks like a key", "cleaned.py": "key in the staged version",
            "src/app.py": "key in the staged version", "deleted.py": "key in the staged version"})
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual((there / "src/app.py").read_text(), "gone here too")
        self.assertEqual(self.git("show", ":src/app.py", cwd=there), "one\n")

    def test_a_key_on_disk_over_a_clean_staged_version(self):
        self.write("src/app.py", "two\n")
        self.git("add", ".")
        self.write("src/app.py", KEY)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {"src/app.py": "key in the changes"})
        self.assertNotIn(KEY.encode(), self.reach())
        self.assertEqual(self.git("show", ":src/app.py", cwd=there) + (there / "src/app.py").read_text(), "two\ntwo\n")

    def test_when_the_version_that_goes_has_a_key_too_that_is_said(self):
        self.write("src/app.py", KEY)
        self.commit()
        self.write("src/app.py", KEY + "\nmore")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {"src/app.py": "key in the changes"})
        self.assertEqual(self.packed.goes, [("src/app.py", "looks like a key")])

    def test_every_name_that_begins_with_env_is_a_secret_but_three_samples(self):
        samples = (".env.example", "deep/.env.sample", ".ENV.template")
        secrets = (".env_local", ".env-prod", ".env2", ".envrc", "deep/.ENV_x", ".env.example.com", ".env.example.local", ".env.local.example", ".env.dist",
                   "my.env.example.env", "prod.tfstate.example")
        for name in (*samples, *secrets):
            self.write(name, WORD + name)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(secrets, "secret"))
        self.assertTrue(all((there / name).exists() for name in samples))

    def test_another_name_of_a_file_that_stays_stays_too(self):
        self.write(".gitignore", "private.pem\n.env.ignored\n")
        self.write("known.txt", "x\n")
        self.commit()
        self.write(".env", "A=" + WORD)
        self.write(".env.ignored", "B=" + WORD)
        self.write("private.pem", "C=" + WORD)
        os.link(self.repo / ".env", self.repo / "hard.txt")
        os.link(self.repo / "private.pem", self.repo / "hard2.txt")
        self.write("copy.txt", "B=" + WORD)
        self.write("known.txt", "B=" + WORD)
        self.write(".env.empty", "")
        self.write("empty.txt", "")
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x: w for x, w in self.packed.stays if w == "the same as a secret"}, dict.fromkeys(("hard.txt", "hard2.txt", "copy.txt", "known.txt"), "the same as a secret"))
        self.assertEqual((there / "known.txt").read_text(), "x\n")
        self.assertTrue((there / "empty.txt").exists())

    def test_another_name_of_one_that_stays_stays_when_it_is_staged_and_at_any_size(self):
        """Staged, on disk or both, small or too large to search: one rule."""
        self.write(".gitignore", "ignored.key\n")
        self.commit()
        filler = {"small": "", "large": "x" * 9000}
        for size, more in filler.items():
            for name in ("backup.key", "ignored.key"):
                self.write(f"{size}/{name}", f"{size} {name} {WORD} {more}\r\n")
                os.link(self.repo / size / name, self.repo / size / f"{name}-link")
                self.write(f"{size}/{name}-copy", f"{size} {name} {WORD} {more}\r\n")
                self.write(f"{size}/{name}-unix", f"{size} {name} {WORD} {more}\n")       # as git stores it with text=auto
            self.git("add", "-f", *(f"{size}/{name}-{kind}" for name in ("backup.key", "ignored.key") for kind in ("link", "copy", "unix")))
            self.write(f"{size}/ignored.key-copy", "harmless by now")
        with mock.patch.object(P, "SCAN_MAX", 5000):
            there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x for x, why in self.packed.stays if why == "the same as a secret"},
                         {f"{size}/{name}-{kind}" for size in filler for name in ("backup.key", "ignored.key") for kind in ("link", "copy", "unix")})
        self.assertEqual((there / "small/ignored.key-copy").read_text(), "harmless by now")

    def test_a_staged_link_to_an_older_version_of_a_secret_stays(self):
        """The same file under two names, staged, then written to: its words differ now, and it is still that file."""
        self.write("backup.key", WORD)
        os.link(self.repo / "backup.key", self.repo / "data.bin")
        self.git("add", "data.bin")
        with open(self.repo / "backup.key", "a") as f:
            f.write(" and more")
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"backup.key": "secret", "data.bin": "the same as a secret"})

    def test_what_a_link_that_stays_points_to_stays(self):
        self.write("settings.txt", WORD)
        os.symlink("settings.txt", self.repo / ".env")
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {".env": "secret", "settings.txt": "the same as a secret"})

    def test_what_a_staged_or_committed_link_of_a_secret_name_points_to_stays(self):
        """The link is only in the index, only in the last commit, or leads through another link into a folder."""
        (self.repo / "old").mkdir()
        (self.repo / "old/.env").symlink_to("../later.txt")
        self.commit()
        for link, to in ((".env", "settings.txt"), ("server.key", "way/in"), (".netrc", str(self.repo / "whole.txt"))):
            (self.repo / link).symlink_to(to)
        (self.repo / "way").symlink_to("conf")
        for name in ("settings.txt", "conf/in/deep.txt", "whole.txt", "later.txt"):
            self.write(name, name + WORD)
        self.write("conf/fine.txt", "fine")
        self.git("add", "-f", ".env", "settings.txt", "server.key", "way", "conf", ".netrc", "whole.txt")
        for link in (".env", "server.key", ".netrc"):
            (self.repo / link).unlink()
        self.write("settings.txt", "changed " + WORD)
        there = self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual({x for x, why in self.packed.stays if why == "the same as a secret"}, {"settings.txt", "conf/in/deep.txt", "whole.txt", "later.txt"})
        self.assertEqual(self.packed.new, ["conf/fine.txt", "way"])
        self.assertTrue((there / "conf/fine.txt").exists())

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_secrets_inside_that_cannot_be_read_cannot_be_compared(self):
        self.git("init", "-q", str(self.repo / "inner"))
        env = self.write("inner/private/.env", WORD)
        self.write("copy.txt", WORD)
        for shut in (env.parent, env):
            with self.subTest(shut.name):
                mode = shut.stat().st_mode
                shut.chmod(0)
                try:
                    self.packed = self.pack()
                finally:
                    shut.chmod(mode)
                self.assertEqual(self.why(self.packed.stays), {"inner/": "another project", "copy.txt": "not compared",
                                                               str(shut.relative_to(self.repo)) + "/" * (shut != env): "cannot be read"})
                self.assertNotIn(WORD.encode(), self.reach())

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_a_folder_that_cannot_be_read_is_named_and_nothing_can_be_compared(self):
        """With any of its rights gone: git says so to nobody and goes on, with what was committed there."""
        self.write(".gitignore", "data/\n")
        self.write("shut/known.txt", "committed\n")
        self.commit()
        for name in ("shut/known.txt", "shut/new.txt", "deep/er/new.txt", "data/.env", "copy.txt"):
            self.write(name, WORD)
        self.write("data/.env", "another " + WORD)
        for mode in (0o000, 0o400, 0o100):
            for name in ("shut", "deep/er", "data"):
                with self.subTest(name, mode=oct(mode)):
                    (self.repo / name).chmod(mode)
                    try:
                        p = P.pack(str(self.repo), str(self.out), str(self.state))
                    finally:
                        (self.repo / name).chmod(0o755)
                    stays = self.why(p.stays)
                    self.assertEqual((stays[name + "/"], stays["copy.txt"], p.new), ("cannot be read", "not compared", []))
                    self.assertEqual([x for x, _why in p.stays].count(name + "/"), 1)
                    self.assertNotIn(WORD.encode(), self.reach())
                    self.assertEqual((self.unpack() / "shut/known.txt").read_text(), "committed\n")

    @unittest.skipIf(os.geteuid() == 0, "root reads everything")
    def test_what_is_somebody_elses_and_shut_is_named_and_holds_nothing_back(self):
        """A container's data folder. The person's programs could not read it either, unless they can go through it, or could a moment ago."""
        self.write(".gitignore", "data/\n")
        self.commit()
        self.write("data/pg/server.key", WORD)
        env = self.write("data/.env", WORD + "2")
        self.write("plain.txt", "plain")
        real = P._capture
        for shut, mode, late, free in ((env.parent, 0, False, True), (env.parent, 0o400, False, True), (env, 0, False, True), (env.parent, 0o100, False, False),
                                       (env.parent, 0, True, False), (env, 0, True, False)):
            with self.subTest(shut.name, mode=oct(mode), late=late):
                was = shut.stat().st_mode

                def capture(*args):
                    got = real(*args)
                    if late:
                        shut.chmod(mode)
                    return got
                if not late:
                    shut.chmod(mode)
                try:
                    with mock.patch.object(P, "_capture", capture), mock.patch.object(P.os, "geteuid", return_value=os.geteuid() + 1):
                        p = P.pack(str(self.repo), str(self.out), str(self.state))
                finally:
                    shut.chmod(was)
                stays = self.why(p.stays)
                name = str(shut.relative_to(self.repo)) + "/" * (shut != env)
                self.assertEqual((p.new, stays.get("plain.txt")), (["plain.txt"], None) if free else ([], "not compared"))
                self.assertEqual(stays[name], "cannot be read" if mode == 0o100 else "somebody else's")
                self.assertNotIn(WORD.encode(), self.reach())

    def test_an_empty_secret_keeps_no_other_empty_file(self):
        for name in (".env", "a/__init__.py", "b.txt"):
            self.write(name, "")
        self.git("add", ".env", "b.txt")
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), {".env": "secret"})
        self.assertTrue((there / "a/__init__.py").exists() and (there / "b.txt").exists())

    def test_a_file_is_hashed_as_git_hashes_it(self):
        for words in (b"a\r\nb\r\n", b"\r\r\n\r\r\r\nx\r", b"no end", b"a\n\r\n" * 9, b"x" * 50):
            (self.repo / "f").write_bytes(words)
            for rule in ("-text", "text eol=crlf"):
                want = self.git("-c", f"core.attributesFile={self.write('../rule', f'* {rule}')}", "hash-object", "f").strip()
                for piece in (1, 2, 3, 1000):
                    with self.subTest(words=words, rule=rule, piece=piece), mock.patch.object(P, "PIECE", piece), open(self.repo / "f", "rb") as f:
                        self.assertIn(want, P._objects(f, "sha1"))

    def test_a_copy_of_what_a_filter_closes_stays(self):
        self.write(".gitattributes", "closed.txt filter=git-crypt\n")
        self.commit()
        self.write("closed.txt", WORD)
        self.git("add", "closed.txt")
        self.write("closed.txt", "other words")
        self.write("copy.txt", WORD)
        self.send()
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.why(self.packed.stays), {"closed.txt": "changed by a git filter", "copy.txt": "the same as a secret"})

    def test_a_sample_that_is_committed_and_equal_to_a_secret_is_no_reason(self):
        self.write(".env.example", "MODE=dev\n")
        self.commit()
        self.write(".env", "MODE=dev\n")
        self.write("mode.txt", "MODE=dev\n")
        self.send()
        self.assertEqual(self.why(self.packed.stays), {".env": "secret"})

    def test_one_too_large_to_search_is_named_and_its_beginning_is_searched(self):
        with mock.patch.object(P, "SCAN_MAX", 5000):
            self.write("staged.bin", "x" * 6000 + " " + KEY)
            self.git("add", "staged.bin")
            self.write("disk.bin", "y" * 6000)
            self.write("early.bin", KEY + " " + "z" * 6000)
            self.write("small.bin", "z")
            self.pack()
            self.packed = P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertEqual(self.packed.goes, [("disk.bin", "too large to search"), ("staged.bin", "too large to search")])
        self.assertEqual(self.why(self.packed.stays), {"early.bin": "looks like a key"})

    def test_a_secret_name_that_only_a_merge_brought_is_in_the_history(self):
        self.git("checkout", "-qb", "side")
        self.write("side.txt", "s")
        self.commit()
        self.git("checkout", "-q", "login")
        self.write("main.txt", "m")
        self.commit()
        self.git("merge", "-q", "--no-commit", "--no-ff", "side")
        self.write("evil/.env", WORD)
        self.commit("merge")
        self.git("rm", "-q", "-f", "evil/.env")
        self.git("commit", "-qm", "away")
        self.send()
        self.assertEqual(self.packed.goes, [("evil/.env", "in the history")])

    def test_what_git_was_told_to_overlook_stays_and_is_named(self):
        self.write("local.ini", "a\n")
        self.write("other.ini", "a\n")
        self.commit()
        self.git("update-index", "--skip-worktree", "local.ini")
        self.git("update-index", "--assume-unchanged", "other.ini")
        self.write("local.ini", WORD)
        self.write("other.ini", WORD)
        there = self.send()
        self.assertEqual(self.why(self.packed.stays), dict.fromkeys(("local.ini", "other.ini"), "git overlooks its changes"))
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual((there / "local.ini").read_text(), "a\n")

    def test_an_address_without_a_real_password_is_no_secret(self):
        for i, text in enumerate(("postgres://app:${PASSWORD}@db/x", "https://me:{token}@example.invalid", "redis://app:" + "z" * 8 + "@localhost/0")):
            self.write(f"new{i}.py", text)
        self.send()
        self.assertEqual(self.packed.stays, [])

    def test_one_that_was_removed_is_still_in_the_history_and_that_is_said(self):
        self.write("old/.env", WORD)
        self.commit()
        self.git("rm", "-q", "old/.env")
        self.git("commit", "-qm", "away")
        self.send()
        self.assertEqual(self.packed.goes, [("old/.env", "in the history")])

    def test_a_token_in_a_remote_other_branches_stashes_and_reflogs_stay(self):
        self.git("remote", "add", "origin", f"https://x-token:{WORD}@example.invalid/web.git")
        self.git("config", "http.extraHeader", "Authorization: " + WORD)
        for where in ("stash", "branch", "reset"):
            self.write("leak.txt", WORD + where)
            self.git("add", "leak.txt")
            if where == "stash":
                self.git("stash", "-q")
                continue
            if where == "branch":
                self.git("checkout", "-qb", "elsewhere")
            self.git("commit", "-qm", where)
            self.git(*(("checkout", "-q", "login") if where == "branch" else ("reset", "-q", "--hard", "HEAD^")))
        self.write("src/app.py", "two\n")
        there = self.send()
        self.same(there)
        self.assertNotIn(WORD.encode(), self.reach())
        self.assertEqual(self.git("remote", cwd=there) + self.git("for-each-ref", "--format=%(refname)", cwd=there), "refs/heads/login\n")
        self.assertNotIn(WORD, "".join(p.read_text(errors="replace") for p in (there / ".git").rglob("*") if p.is_file()))

    def test_a_failure_never_repeats_what_git_said(self):
        with mock.patch.object(P.subprocess, "run", return_value=mock.Mock(returncode=1, stdout=b"", stderr=WORD.encode())):
            with self.assertRaises(P.CannotPack) as e:
                P.pack(str(self.repo), str(self.out), str(self.state))
        self.assertNotIn(WORD, str(e.exception) + repr(e.exception.__cause__))

    def test_the_file_is_private(self):
        self.pack()
        self.assertEqual(self.out.stat().st_mode & 0o777, 0o600)


if __name__ == "__main__":
    unittest.main()
