"""The other computer's half of a packed project, and the command: what it prints, and how it ends when it cannot go on."""
import errno
import os
from pathlib import Path
import re
import shutil
import signal
import subprocess
import sys
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parent))
from test_pack import Case, ROOT, WORD, everything  # noqa: E402
import kittymux_pack as P  # noqa: E402


class There(Case):
    """The other computer has git settings, hooks and folders of its own."""

    def test_a_full_disk_is_called_that_at_every_step(self):
        self.pack()
        whole, real = self.out.read_bytes(), shutil.which("git")
        for step, words in (("init", "fatal: cannot mkdir x: No space left on device"), ("fetch", "fatal: sha1 file write error. Out of diskspace"),
                            ("read-tree", "error: could not write: Disk quota exceeded")):
            with self.subTest(step):
                self.out.write_bytes(whole)
                self.write("git", f'#!/bin/sh\ncase " $* " in *" {step} "*) echo "{words}" >&2; exit 128;; esac\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
                with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
                    self.assertEqual(self.unpack(ok=4), "this computer has no room for the project\n")
                self.assertEqual(os.listdir(self.far), [])
        self.out.write_bytes(whole)
        self.write("mktemp", "#!/bin/sh\necho 'mktemp: No space left on device' >&2; exit 1\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertEqual(self.unpack(ok=4), "this computer has no room for the project\n")

    def test_a_branch_named_like_the_other_kind_of_repository(self):
        self.git("checkout", "-q", "-b", "object-format=sha256")
        self.pack()
        self.same(self.unpack())
        self.repo, self.out = self.t / "new-kind", self.t / "new-kind.bundle"
        self.git("init", "-q", "--object-format=sha256", "-b", "login", str(self.repo), cwd=self.t)
        self.write("a", "a")
        self.commit()
        self.pack()
        self.same(self.unpack("new-kind"))

    def test_both_sides_take_the_same_names(self):
        for name, fine in ((".dotfiles", True), ("..x", True), (".github", True), (".", False), ("..", False), (".git", False), (".GiT", False), (".ssh", False),
                           (".SSH", False), (".kirx-unpack-AbCdEf", False), ("-n", False), ("a\nb", False), ("", False)):
            with self.subTest(name):
                self.assertEqual(P.can_arrive(name), fine)
                self.pack()
                there = self.unpack(name, ok=0 if fine else 2)
                self.assertEqual(there.name if fine else os.listdir(self.far), name if fine else [])
                if fine:
                    shutil.rmtree(there)
        self.repo = self.repo.rename(self.t / "-web")
        with self.assertRaisesRegex(P.CannotPack, "folder's name"):
            self.pack()

    def test_none_of_its_git_settings_hooks_or_filters_runs(self):
        self.write("words.txt", "as they are\n")
        self.commit()
        self.write(".gitattributes", "*.txt filter=up\n")
        self.commit()
        ran, hooks = self.t / "ran", self.t / "hooks"
        hooks.mkdir()
        for name in ("reference-transaction", "post-checkout", "post-index-change"):
            self.write(name, f"#!/bin/sh\necho {name} >>'{ran}'\n", hooks).chmod(0o755)
        text = (f"[core]\n\thooksPath = {hooks}\n\tfsmonitor = \"echo monitor >>'{ran}'; false\"\n\tattributesFile = {self.t}/attributes\n[init]\n\ttemplateDir = {self.t}/template\n"
                f"[filter \"up\"]\n\tsmudge = \"echo smudge >>'{ran}'; tr a-z A-Z\"\n\tclean = tr A-Z a-z\n\trequired = true\n")
        self.write("attributes", "*.py filter=up\n", self.t)
        self.write("template/hooks/reference-transaction", f"#!/bin/sh\necho template >>'{ran}'\n", self.t).chmod(0o755)
        settings = self.write("settings", text, self.t)
        one = {"GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "include.path", "GIT_CONFIG_VALUE_0": str(settings)}
        for where, env in (("global", {"GIT_CONFIG_GLOBAL": str(settings)}), ("system", {"GIT_CONFIG_SYSTEM": str(settings)}), ("inherited", one),
                           ("parameters", {"GIT_CONFIG_PARAMETERS": f"'include.path'='{settings}'"}), ("home", {}), ("xdg", {"XDG_CONFIG_HOME": str(self.t / "xdg")}),
                           ("template", {"GIT_TEMPLATE_DIR": str(self.t / "template")})):
            with self.subTest(where):
                (self.far / ".gitconfig").write_text(text if where == "home" else "")
                self.write("xdg/git/config", text, self.t)
                self.pack()
                sent = shutil.copy(self.out, self.t / "sent.bundle")
                r = subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, "web"], cwd=self.far, capture_output=True, text=True,
                                   env={"PATH": os.environ["PATH"], "HOME": str(self.far), **env})
                self.assertEqual(r.returncode, 0, r.stderr)
                there = Path(r.stdout.splitlines()[-1])
                self.assertEqual(((there / "words.txt").read_text(), (there / "src/app.py").read_text()), ("as they are\n", "one\n"))
                self.assertEqual(ran.read_text() if ran.exists() else "", "")

    def test_there_is_one_way_to_call_git(self):
        text = (ROOT / "assets/remote/unpack.sh").read_text()
        body = text.replace(text[text.index("g() {"):text.index('"$@"; }')], "")
        calls = [x for x in body.splitlines() if re.search(r"(?<![\w./-])git ", x.split("#")[0]) and "command -v git" not in x and "git is too old" not in x]
        self.assertEqual(calls, [], "git without its protection")
        self.assertEqual(len(re.findall(r"\b(?:g|try) [a-z]", body)), 13)

    def race(self, folder):
        """Unpack while somebody makes ~/web at the last moment: between the look and the rename."""
        real = shutil.which("mv")
        self.write("mv", f'#!/bin/sh\nif [ ! -e "$HOME/raced" ]; then : >"$HOME/raced"; {folder}; fi\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            there = self.unpack()
        (self.far / "raced").unlink()
        return there

    def test_a_folder_that_appears_at_the_last_moment_is_never_touched(self):
        self.pack()
        # as if it had just been made: whatever is at the name by then, with something in it
        there = self.race('mkdir -p "$HOME/web"; echo mine >"$HOME/web/file"')
        self.assertEqual(there.name, "web-2")
        self.assertEqual(sorted(os.listdir(self.far / "web")), ["file"])
        self.assertEqual((there / "README.md").read_text(), "hello\n")
        shutil.rmtree(self.far / "web")
        shutil.rmtree(there)
        self.pack()
        there = self.race('rmdir "$HOME/web" 2>/dev/null; echo mine >"$HOME/web"')
        self.assertEqual((there.name, (self.far / "web").read_text()), ("web-2", "mine\n"))

    def test_it_renames_without_gnu_mv(self):
        self.pack()
        self.write("mv", "#!/bin/sh\necho 'mv: illegal option -- T' >&2; exit 64\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            self.assertEqual(self.unpack().name, "web")
        self.same(self.far / "web")

    def test_only_its_own_abandoned_folders_go(self):
        gone = subprocess.Popen(["true"])
        gone.wait()
        mine = self.far / ".kirx-unpack-AbCdEf"
        other = [self.far / x for x in (".kirx-unpack-notes-of-mine", ".kirx-unpack-GhIjKl", ".kirx-unpack-MnOpQr", ".kirx-unpack-StUvWx")]
        for folder in (mine, *other[:3]):
            folder.mkdir()
        (mine / "pid").write_text(f"kirx-unpack {gone.pid}\n")
        (other[0] / "pid").write_text(f"kirx-unpack {gone.pid}\n")     # not a name mktemp makes
        (other[1] / "pid").write_text(f"{gone.pid}\n")                 # not our mark
        (other[2] / "pid").write_text(f"kirx-unpack {os.getpid()}\n")  # still going
        other[3].symlink_to(self.t / "state")                          # a link to somewhere else
        self.write("state/pid", f"kirx-unpack {gone.pid}\n", self.t)
        self.pack()
        sent = shutil.copy(self.out, self.t / "sent.bundle")
        subprocess.run(["sh", str(ROOT / "assets/remote/unpack.sh"), sent, "web"], env={"PATH": os.environ["PATH"], "HOME": str(self.far)}, cwd=self.far, check=True, capture_output=True)
        self.assertEqual(sorted(x for x in os.listdir(self.far) if x.startswith(".kirx")), sorted(x.name for x in other))


class Command(Case):
    def run_it(self, *args, cwd=None):
        env = {**os.environ, "KITTYMUX_STATE": str(self.state)}
        before = everything(self.repo)
        # a test run in the background hands down "ignore Ctrl+C"
        r = subprocess.run([str(ROOT / "bin/kirx"), "continue", *args], cwd=cwd or self.repo, env=env, capture_output=True, text=True, timeout=60,
                           preexec_fn=lambda: signal.signal(signal.SIGINT, signal.default_int_handler))
        self.assertEqual(everything(self.repo), before)
        self.assertFalse(list(self.state.glob("pack-tmp/*")), "the copy was left behind")
        return r

    def test_the_dry_run_says_what_goes_and_what_stays_and_keeps_nothing(self):
        self.write("old.pem", "x")
        self.commit()
        self.write("src/app.py", "two\n")
        self.write(".env", WORD)
        self.write("esc\033[31m\n.env", WORD)
        for i in range(20):
            self.write(f"{i}.log", "x")
        r = self.run_it("--dry-run", cwd=self.repo / "src")
        self.assertEqual((r.returncode, r.stderr), (0, ""))
        self.assertIn("web, branch login\n  1 changed file, ", r.stdout)
        for line in (r"  \.env +holds a secret, by its name", r"  esc \[31m \.env +holds", r"  0\.log +ignored by git", r"  and 8 more: ignored by git", r"  old\.pem +committed before"):
            self.assertRegex(r.stdout, line)
        self.assertNotIn(WORD, r.stdout)
        self.assertNotIn("\033", r.stdout)

    def test_a_long_list_of_new_files_is_cut_and_shown_whole_when_asked(self):
        for i in range(45):
            self.write(f"new{i:02}.py", "x")
        self.write("long/" + "n" * 90 + "/end.py", "x")
        r = self.run_it("--dry-run")
        named = re.findall(r"^  (?:new\d\d\.py|long/n{90}/end\.py)$", r.stdout, re.M)
        self.assertEqual(len(named), 40)
        self.assertIn("  and 6 more. To see all: kirx continue --dry-run --all\n", r.stdout)
        r = self.run_it("--dry-run", "--all")
        self.assertEqual(len(re.findall(r"^  (?:new\d\d\.py|long/n{90}/end\.py)$", r.stdout, re.M)), 46)
        self.assertNotIn(" more", r.stdout)

    def test_ctrl_c_ends_it_with_one_sentence(self):
        real = shutil.which("git")
        self.write("git", f'#!/bin/sh\n[ "$1" != check-attr ] || {{ kill -INT $PPID; sleep 1; }}\nexec "{real}" "$@"\n', self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            r = self.run_it("--dry-run")
        self.assertEqual((r.returncode, r.stdout, r.stderr), (130, "", "kirx continue: Stopped. Nothing was sent.\n"))

    def test_a_full_disk_is_one_sentence(self):
        """Whoever meets it first: git, in either of its wordings, or Python at any of its own writes."""
        room, full = "This computer has no room for the copy.", OSError(errno.ENOSPC, "No space left on device")
        for words in ("error: No space left on device", "fatal: sha1 file write error. Out of diskspace", "fatal: Disk quota exceeded"):
            real = P._Git.__call__

            def git(this, *args, words=words, **kw):
                if args[0] == "update-index":
                    raise P._Failed("update-index", 128, words)
                return real(this, *args, **kw)
            self.write("new.txt", "x")
            with self.subTest(words), mock.patch.object(P._Git, "__call__", git), self.assertRaisesRegex(P.CannotPack, room):
                self.pack()
        self.write("git", f"#!/bin/sh\n[ \"$1\" = update-index ] || exec '{shutil.which('git')}' \"$@\"\necho 'fatal: unable to write new index file' >&2; exit 128\n", self.t / "bin").chmod(0o755)
        with mock.patch.dict(os.environ, {"PATH": f"{self.t}/bin:{os.environ['PATH']}"}):
            with mock.patch.object(P.shutil, "disk_usage", return_value=mock.Mock(free=0)), self.assertRaisesRegex(P.CannotPack, room):
                self.pack()
        for where, what in ((P.os, "makedirs"), (P.tempfile, "mkdtemp"), (P.os, "mkdir"), (P.shutil, "copy2"), (P.shutil, "copyfileobj")):
            with self.subTest(what), mock.patch.object(where, what, side_effect=full), self.assertRaisesRegex(P.CannotPack, room):
                P.pack(str(self.repo), str(self.out), str(self.state))
        with mock.patch.object(P.tempfile, "mkdtemp", side_effect=PermissionError(13, "no")), self.assertRaisesRegex(P.CannotPack, "could not be written"):
            P.pack(str(self.repo), str(self.out), str(self.state))

    def test_every_reason_has_words(self):
        source = (ROOT / "python/kittymux_pack.py").read_text()
        from kirx_cli import continue_on
        for why in continue_on.STAYS | continue_on.GOES:
            self.assertIn(f'"{why}"', source)
        p = P.Pack("/x", stays=[("a", w) for w in continue_on.STAYS], goes=[("a", w) for w in continue_on.GOES], moving=["a"])
        self.assertEqual(len(continue_on.report(p, "x")), 2 + 2 + len(continue_on.STAYS) + 2 + len(continue_on.GOES) + 3 + 3)

    def test_it_sends_nothing_yet_and_says_why_it_cannot_pack(self):
        self.assertEqual([self.run_it(*a).returncode for a in ((), ("studio",), ("--dry-run", "a", "b"), ("--dry-run", "--x"), ("--help",))], [2, 2, 2, 2, 0])
        r = self.run_it("--dry-run", str(self.far))
        self.assertEqual((r.returncode, r.stderr), (1, "kirx continue: Git cannot read this folder as a project.\n"))


if __name__ == "__main__":
    unittest.main()
