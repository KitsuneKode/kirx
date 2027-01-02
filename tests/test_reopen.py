"""What the next kitty opens of what the last one left: the saved layout, the tabs kept in Rex, and who may open them."""
import gc
import io
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import time
import types
import unittest
from unittest import mock

sys.path[:0] = [os.path.dirname(os.path.abspath(__file__))]
from kept_folder import K, ONE, P, ROOT, THREE, TWO, Folder  # noqa: E402
import kittymux_mask as mask  # noqa: E402
import kittymux_reopen as R  # noqa: E402


LAYOUT = f"""new_os_window
layout splits
launch --env={K.WAS}={ONE}:10:1 --cwd=/one
launch --env={K.WAS}={TWO}:20:1 --cwd=/two

new_tab two
launch --env={K.WAS}={THREE}:30:1 claude

new_tab plain
launch nvim
focus
"""

AFTER = LAYOUT.replace("launch nvim", "launch").replace(" claude", "")


class Reopen(Folder):
    def setUp(self):
        super().setUp()
        (self.dir / "sessions").mkdir()
        os.environ["KITTYMUX_REX_ENDPOINT"] = "unix:///nowhere"
        p = self.start("true")
        p.wait()
        self.kitty = p.pid                                   # a kitty that is gone
        self.saved = self.dir / f"sessions/autosave-{self.kitty}.kitty-session"
        R.conf(str(self.dir))                                # the first kitty of this login; this one is no plain start
        R.claim("start")                                     # and a plain one came too
        R._RT.first = R._RT.claims[-1]
        R.opened()
        self.close_claims()
        self.save(LAYOUT)

    def save(self, text, ago=-5.0):
        self.saved.write_text(text)
        os.utime(self.saved, (time.time() - ago,) * 2)

    def close_claims(self):
        """The kitty that claimed something is gone."""
        R._RT.claims.clear()
        gc.collect()
        for fd in os.listdir("/proc/self/fd"):
            try:
                if "/kirx/claims/" in os.readlink(f"/proc/self/fd/{fd}"):
                    os.close(int(fd))
            except OSError:
                pass

    def test_it_opens_the_layout_without_what_was_closed_since(self):
        pid = self.start("sleep", "60").pid
        self.view(ONE, pid, kitty=self.kitty)
        text = R.session(str(self.dir))
        self.assertIn(ONE, text)
        self.assertNotIn(TWO, text)
        self.assertNotIn(THREE, text)
        self.assertNotIn("new_tab two", text)                # a tab without a pane would open a shell nobody asked for
        self.assertIn("new_tab plain\nlaunch\nfocus", text)  # its folder and its place, not its program

    def test_what_was_opened_after_the_save_gets_a_tab(self):
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        new = "0a1b2c3d-0000-4000-8000-000000000009"
        pid = self.start("sleep", "61", cwd=self.dir).pid
        self.view(new, pid, kitty=self.kitty)
        tail = R.session(str(self.dir)).split("new_tab")[-1]
        self.assertEqual(tail, f"\nlaunch --cwd={self.dir} --env={K.WAS}={new}:{pid}:{P.read(pid).start}\n")

    def test_one_kitty_opens_what_another_left(self):
        """Started in the same moment, or one after the other while the first is still opening its tabs."""
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        read = R.K.views
        first, second = R.session(str(self.dir)), R.session(str(self.dir))
        self.assertIn(ONE, first)
        self.assertEqual(second, "")
        self.assertIs(read, R.K.views)
        self.close_claims()                                    # the first one died before it opened anything
        self.assertIn(ONE, R.session(str(self.dir)))

    def test_what_another_server_has_is_not_opened_here(self):
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty, SERVER="unix:///elsewhere")
        self.assertEqual(R.session(str(self.dir)), "")

    def closed_when_it_died(self, *panes):
        """What this kitty could still undo when it crashed: (window number, its terminal or None)."""
        import kittymux_undo as U
        windows = [types.SimpleNamespace(id=n, child=types.SimpleNamespace(pid=1, _kirx_kept=b and {"id": b})) for n, b in panes]
        entry = types.SimpleNamespace(number=1, what="tab", name="x", agent=False, closed=time.time(), until=time.monotonic() - 1, windows=windows)
        with mock.patch.dict(os.environ, {"KITTYMUX_STATE": str(self.dir)}), mock.patch.object(K, "_viewing", return_value=True):
            U._write([entry])
        os.replace(U.path(str(self.dir), os.getpid()), U.path(str(self.dir), self.kitty))

    def test_what_was_closed_when_kitty_crashed_stays_closed_and_runs_on(self):
        """Closed by a person, and its time to come back was not over. Nobody ended it, so it is in Still running."""
        pids = [self.start("sleep", "60").pid for _ in range(3)]
        for number, (block, pid) in enumerate(zip((ONE, TWO, THREE), pids), 1):
            self.view(block, pid, kitty=self.kitty, KITTY_WINDOW_ID=number)
        plain = "new_tab nvim\nlaunch 'kitty-unserialize-data={\"id\": 7}' --cwd=/seven\n"
        for saved_since in (False, True):
            with self.subTest(saved_since=saved_since):
                self.save("" if saved_since else LAYOUT + plain)
                self.closed_when_it_died((3, THREE), (7, None))
                self.close_claims()
                text = R.session(str(self.dir))
                self.assertEqual([b in text for b in (ONE, TWO, THREE, "/seven")], [True, True, False, False], text)
                self.assertEqual({v["id"] for v in K.alone()}, {ONE, TWO, THREE})
        self.close_claims()
        self.view(THREE, pids[2], kitty=self.kitty, KITTY_WINDOW_ID=3, BLOCK="block:" + THREE)
        self.closed_when_it_died((3, "another"))                                     # Rex started again meanwhile: the window is the same
        self.assertNotIn(THREE, R.session(str(self.dir)))
        other = self.start("true")
        other.wait()
        self.view(THREE, pids[2], kitty=other.pid, KITTY_WINDOW_ID=3)                 # somebody opened it again, in a kitty that is gone too
        self.close_claims()
        self.assertIn(THREE, R.session(str(self.dir)))
        self.reboot()
        self.closed_when_it_died((3, THREE))
        self.assertEqual(R.session(str(self.dir)), AFTER.replace(AFTER[AFTER.index("new_tab two"):AFTER.index("new_tab plain")], ""))

    def test_a_damaged_list_of_what_was_closed_costs_nothing(self):
        """Another kitty wrote it, and this one reads it while it starts."""
        import kittymux_undo as U
        path, good = Path(U.path(str(self.dir), self.kitty)), {"id": 1, "what": "tab", "name": "x", "until": time.time() + 60, "panes": ["7"]}
        for text, closed, rows in (("[]", set(), 0), ("3", set(), 0), ('{"closed": 3}', set(), 0), ('{"closed": [3, {"panes": 4}]}', set(), 0), ("[" * 100000, set(), 0),
                                   (json.dumps({"closed": [good, {**good, "panes": [["x"], "8"], "until": "soon"}]}), {"7", "8"}, 1),
                                   (json.dumps({"closed": [good], "more": "x" * (1 << 21)}), set(), 0)):
            path.write_text(text)
            with self.subTest(text=text[:40]):
                self.assertEqual((U.shut(str(self.dir), self.kitty), len(U.load(str(self.dir), self.kitty))), (closed, rows))
        path.unlink()
        os.mkfifo(path)
        code = f"import sys; sys.path.insert(0, {str(ROOT / 'python')!r}); import kittymux_undo as U; print(U.shut({str(self.dir)!r}, {self.kitty}))"
        self.assertEqual(subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=10).stdout, "set()\n")

    def test_without_a_lock_nothing_is_opened_and_it_says_so(self):
        """Two kitties that start together would both open it. What runs is in Still running."""
        import kittymux_layout
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        (self.dir / "kirx/claims").chmod(0o500)
        self.addCleanup((self.dir / "kirx/claims").chmod, 0o700)
        fake = types.SimpleNamespace(get_boss=lambda: None)
        with mock.patch.object(R, "conf", side_effect=lambda sdir: R.session(sdir)), mock.patch.dict(sys.modules, {"kitty": types.ModuleType("kitty"), "kitty.fast_data_types": fake}), \
                mock.patch.object(kittymux_layout, "_import_here", return_value=R), mock.patch("sys.stderr", io.StringIO()) as said:
            self.assertEqual(kittymux_layout.reopen_conf(str(self.dir)), "")
        self.assertRegex(said.getvalue(), r"^kirx reopen: .*Still running.*\n$")
        self.assertEqual([v["id"] for v in K.alone()], [ONE])

    def test_nothing_is_opened_twice(self):
        path = self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        viewer = self.hold(path)
        self.assertEqual(R.session(str(self.dir)), "")
        viewer.kill()
        viewer.wait()
        self.view(ONE, self.start("sleep", "60").pid, kitty=os.getpid())         # its kitty lives: closed there, and listed as still running
        self.assertEqual(R.session(str(self.dir)), "")

    def test_after_a_reboot_the_last_layout_comes_back_if_it_was_kept(self):
        self.reboot()
        self.assertEqual(R.session(str(self.dir)), AFTER)
        self.assertEqual(R.session(str(self.dir)), "")                            # the second kitty after the reboot
        R.opened()
        self.close_claims()
        self.assertEqual(R.session(str(self.dir)), "")                            # one opened by hand when the first is gone
        self.reboot()
        self.save("new_tab\nlaunch nvim\n", 60)
        self.assertEqual(R.session(str(self.dir)), "")

    def reboot(self):
        shutil.rmtree(self.dir / "kirx")
        self.save(LAYOUT, 60)
        self.close_claims()

    def test_a_first_kitty_that_dies_before_it_has_its_tabs_leaves_them_to_the_next(self):
        self.reboot()
        self.assertEqual(R.session(str(self.dir)), AFTER)
        self.close_claims()                                                       # it died there
        self.assertEqual(R.session(str(self.dir)), AFTER)
        R.opened()
        self.close_claims()
        self.assertEqual(R.session(str(self.dir)), "")

    def test_a_layout_that_cannot_be_read_now_is_not_done_with(self):
        self.reboot()
        self.saved.chmod(0)
        self.assertEqual(R.session(str(self.dir)), "")
        R.opened()
        self.saved.chmod(0o600)
        self.assertEqual(R.session(str(self.dir)), AFTER)

    def test_every_kitty_that_is_gone_gives_its_layout_back(self):
        """Two crashed together, each with an ordinary pane and a kept one. Only the newest layout came back."""
        other = self.start("true")
        other.wait()
        pids = [self.start("sleep", "60").pid for _ in range(2)]
        name = lambda n: f"{K.WAS}={(ONE, TWO)[n]}:{pids[n]}:{P.read(pids[n]).start}"
        for n, (block, kitty) in enumerate(((ONE, self.kitty), (TWO, other.pid))):
            self.view(block, pids[n], kitty=kitty, KITTY_WINDOW_ID=n + 1)
        self.save(f"new_tab one\nlaunch --env={name(0)} --cwd=/one\nlaunch --cwd=/plain-one\nfocus_tab 0\nfocus_os_window\n", ago=0)
        second = self.saved.with_name(f"autosave-{other.pid}.kitty-session")
        second.write_text(f"new_tab two\nlaunch --env={name(1)} --cwd=/two\nlaunch --cwd=/plain-two\n\nnew_os_window\nnew_tab three\nlaunch --cwd=/three\nfocus_os_window\n")
        os.utime(second, (time.time() - 60,) * 2)
        got = R.session(str(self.dir))
        self.assertEqual([line for line in got.splitlines() if line], [
            "new_tab one", f"launch --env={name(0)} --cwd=/one", "launch --cwd=/plain-one", "focus_tab 0", "focus_os_window",
            "new_os_window", "new_tab two", f"launch --env={name(1)} --cwd=/two", "launch --cwd=/plain-two", "new_os_window", "new_tab three", "launch --cwd=/three"])

    def test_the_last_login_and_a_kitty_of_this_one_both_come_back(self):
        self.reboot()
        (self.dir / "kirx/views").mkdir(parents=True)
        os.utime(self.saved, (time.time() - 60,) * 2)
        R._first()
        other = self.start("true")
        other.wait()
        new = "0a1b2c3d-0000-4000-8000-000000000009"
        pid = self.start("sleep", "61").pid
        self.view(new, pid, kitty=other.pid)
        mine = self.saved.with_name(f"autosave-{other.pid}.kitty-session")
        mine.write_text(f"new_tab nine\nlaunch --env={K.WAS}={new}:1:1 --cwd=/nine\nlaunch --cwd=/plain\n")
        os.utime(mine, (time.time() + 5,) * 2)
        self.assertEqual(R.session(str(self.dir)).split("\n\n")[-1], f"new_os_window\nnew_tab nine\nlaunch --env={K.WAS}={new}:{pid}:{P.read(pid).start} --cwd=/nine\nlaunch --cwd=/plain\n")

    def test_after_a_reboot_the_old_number_of_kitty_says_nothing(self):
        """Another program has it by now: any, started before or after."""
        self.reboot()
        self.saved.rename(self.saved.with_name(f"autosave-{os.getpid()}.kitty-session"))
        self.assertEqual(R.session(str(self.dir)), AFTER)

    def test_a_kitty_started_for_something_else_does_not_use_up_the_layout(self):
        """`kitty --class scratch` comes first after the reboot, saves its own layout, and leaves a shell in Rex."""
        self.reboot()
        self.assertEqual(R.conf(str(self.dir)), "")
        mine = self.saved.with_name("autosave-1.kitty-session")
        mine.write_text(f"new_tab\nlaunch --env={K.WAS}={THREE}:1:1\n")
        os.utime(mine, (time.time() + 5,) * 2)
        pid, new = self.start("sleep", "61", cwd=self.dir).pid, "0a1b2c3d-0000-4000-8000-000000000009"
        (self.dir / "kirx/views").mkdir()
        self.view(new, pid, kitty=self.kitty)
        self.assertEqual(R.session(str(self.dir)), AFTER + f"new_tab\nlaunch --cwd={self.dir} --env={K.WAS}={new}:{pid}:{P.read(pid).start}\n")

    def test_what_was_closed_in_this_login_stays_closed(self):
        """The first kitty had the setting off, kept its tabs later, and its person closed them all."""
        shutil.rmtree(self.dir / "kirx/claims")
        self.assertEqual(R.session(str(self.dir)), "")

    def test_a_terminal_whose_line_is_cut_gets_a_tab(self):
        pid = self.start("sleep", "60", cwd=self.dir).pid
        view = K.read(str(self.view(ONE, pid, kitty=self.kitty)))
        line = f"new_tab\nlaunch --env={K.WAS}={K.was(view)}"
        for cut in range(len(line) + 1):
            self.save(line[:cut])
            self.close_claims()
            self.assertEqual(R.session(str(self.dir)).split().count(f"--env={K.WAS}={K.was(view)}"), 1, line[:cut])

    def test_nothing_runs_again_by_itself(self):
        note = lambda **more: "kitty-unserialize-data=" + json.dumps({"id": 4, **more})
        mark = f"--env={K.WAS}={ONE}:1:1"
        evil = "--info '" + json.dumps({"agent": "claude", "mode": "exact", "sid": "x1", "orig": ["claude"], "resume": ["claude", "--resume", "x1"]}) + "'"
        for line, opened in (
                ([note(cmd_at_shell_startup=["git", "push"]), mark, "--cwd=/a"], [note(), mark, "--cwd=/a"]),
                (["--cwd=/a", "make", "deploy"], ["--cwd=/a"]),
                (["--cwd=/a", "sh", "-c", "touch /x", "resume-prompt"], ["--cwd=/a"]),              # the reviewer's way in
                (["--cwd=/a", "/x/bin/kittymux", "resume-prompt", *shlex.split(evil)], ["--cwd=/a"]),       # right in shape, and nobody knows the conversation
                (["--watcher=/x.py", "--hold", "--allow-remote-control", "--remote-control-password=p x", "--env=A=b", "--env=LANG=C", "--type=background", "--cwd=/a", "--title=t"],
                 ["--cwd=/a", "--title=t"])):
            with self.subTest(line=line):
                self.assertEqual(R.inert(shlex.join(["launch", *line]) + "\ninclude /x\nlayout tall\n"), shlex.join(["launch", *opened]) + "\nlayout tall\n")
        self.assertEqual(R.inert("launch 'half a quote\n"), "launch\n")

    def test_an_agent_asks_with_the_commands_of_the_journal(self):
        agents = R.resume.load_agents(str(ROOT / "assets/resume-agents.json"))
        ask = lambda orig, again, sid="x1", mode="exact": ["/old/bin/kittymux", "resume-prompt", "--info", R.resume.prompt_info("claude", mode, sid, orig, again)]
        records = {"claude:x1": {"agent": "claude", "sid": "x1", "cwd": "/a", "argv": ["claude", "--model", "m"], "last": 1}}
        good = [K.CLI, "resume-prompt", "--info", R.resume.prompt_info("claude", "exact", "x1", ["claude", "--model", "m"], ["claude", "--model", "m", "--resume", "x1"])]
        for command, known, opened in (
                (ask(["claude"], ["claude", "--resume", "x1"]), records, good),
                (ask(["claude", "--hacked"], ["claude", "-p", "rm"]), records, good),               # what the file says to run does not matter
                (ask(["claude"], ["claude", "--resume", "x1"]), {}, []),
                (ask(["claude"], ["claude", "--resume", "x2"], sid="x2"), records, []),
                (ask(["claude"], ["claude", "--resume", "x1"]), {"claude:x1": {**records["claude:x1"], "argv": ["claude", "-p", "deploy"]}}, []),
                (ask(["claude"], ["claude", "--resume", "x1"]), {"claude:x1": {**records["claude:x1"], "argv": ["sh", "-c", "x"]}}, []),
                (ask(["claude"], ["claude", "--continue"], sid="", mode="latest"), {"claude:w1.2": {"agent": "claude", "cwd": "/b", "argv": ["claude"]}}, [])):
            with self.subTest(command=command, known=known):
                self.assertEqual(R.question(command, "/a", agents, known), opened)

    def test_the_folder_of_a_pane_may_be_the_one_of_its_tab(self):
        """kitty writes the folder most panes of a tab have once, as `cd`."""
        agents = R.resume.load_agents(str(ROOT / "assets/resume-agents.json"))
        ask = shlex.join([K.CLI, "resume-prompt", "--info", R.resume.prompt_info("claude", "latest", "", ["claude"], ["claude", "--continue"])])
        records = {"claude:w1.2": {"agent": "claude", "cwd": "/my code", "argv": ["claude"]}}
        for text, asks in (("new_tab\ncd /my code\nlaunch ASK", 1), ("new_tab\nlaunch '--cwd=/my code' ASK", 1), ("new_tab\ncd /my code\nlaunch --cwd=/b ASK", 0),
                           ("new_tab\ncd /my code\nlaunch\nnew_tab\nlaunch ASK", 0), ("new_os_window\ncd /my code\nlaunch\nlaunch ASK", 1),
                           ("new_tab\ncd /my code\nlaunch\n\nnew_os_window\nlaunch ASK", 0), ("new_tab\ncd my code\nlaunch ASK", 0)):
            with self.subTest(text=text):
                self.assertEqual(R.inert(text.replace("ASK", ask), agents, records).count("resume-prompt"), asks)

    def test_a_command_that_held_a_secret_is_asked_about_without_it_or_not_started(self):
        """The journal keeps the command with `<redacted>` in it, and that word is never run."""
        agents = R.resume.load_agents(str(ROOT / "assets/resume-agents.json"))
        secret, journal = "x" * 24, {"agent": "claude", "sid": "x1", "cwd": "/a", "last": 1}
        ask = [K.CLI, "resume-prompt", "--info", R.resume.prompt_info("claude", "exact", "x1", ["claude"], ["claude", "--resume", "x1"])]
        known = lambda *argv: {"claude:x1": {**journal, "argv": mask.command(["claude", *argv])}}
        left = R.question(ask, "/a", agents, known("--api-key", secret, "--model", "m"))
        info = R.resume.parse_info(left[3])
        self.assertEqual((info["orig"], info["resume"]), (["claude", "--model", "m"], ["claude", "--model", "m", "--resume", "x1"]))
        limit = known("--settings", json.dumps({"apiKey": secret}), "--model", "m")
        note = R.question(ask, "/a", agents, limit)
        self.assertEqual(note[:3], [K.CLI, "resume-prompt", "--note"])
        self.assertIn("--settings held a secret", note[3])
        # The layout says so from then on, and its pane is still one of ours: what runs in Rex is shown in it.
        self.assertTrue(K.asks(note) and not K.asks([*note, "x"]) and not K.asks(["/x/evil", *note[1:]]))
        line = shlex.join(["launch", "--cwd=/a", "--var=kittymux_agent=claude", "--var=kittymux_sid=x1", K.CLI, "resume-prompt", "--note", "rm -rf: what the file says"])
        self.assertEqual(shlex.split(R.inert(line, agents, limit))[-4:], note)
        self.assertEqual(shlex.split(R.inert(line, agents, {})), ["launch", "--cwd=/a"])
        for text in (left[3], note[3]):
            self.assertFalse(secret in text or mask.HIDDEN in text, text)

    def test_a_kitty_closed_before_its_first_save_comes_back_the_same(self):
        two = [self.start("sleep", "60").pid for _ in range(2)]
        for block, pid in zip((ONE, TWO), two):
            self.view(block, pid, kitty=self.kitty)
        with mock.patch.object(R, "plain_start", return_value=True):         # and Rex is not there: the layout comes back all the same
            line = R.conf(str(self.dir), {"REX_SERVER": "unix:///nowhere", "XDG_RUNTIME_DIR": str(self.dir), "KITTY_CONFIG_DIRECTORY": str(self.dir), "KITTYMUX_REX_PERSIST": "1"})
        opened = Path(line.split()[1]).read_text()
        self.assertIn(TWO, opened)
        own = self.dir / f"sessions/autosave-{os.getpid()}.kitty-session"
        for _ in range(200):
            if own.exists():
                break
            time.sleep(.01)
        saved = own.read_text().split("\n", 1)[1]
        self.assertEqual((saved, "new_tab plain" in opened), (opened.partition("new_tab plain")[0], True))

    def test_a_full_runtime_folder_does_not_hide_what_runs(self):
        self.view(ONE, self.start("sleep", "60").pid, kitty=self.kitty)
        (self.dir / "kirx").chmod(0o500)                                       # nothing new can be made there
        self.addCleanup((self.dir / "kirx").chmod, 0o700)
        with mock.patch.object(R, "plain_start", return_value=True), mock.patch("kittymux_sessionfile.publish"):
            line = R.conf(str(self.dir), {"REX_SERVER": "unix:///nowhere", "XDG_RUNTIME_DIR": str(self.dir), "KITTY_CONFIG_DIRECTORY": str(self.dir), "KITTYMUX_REX_PERSIST": "1"})
        self.assertIn(ONE, Path(line.split()[1]).read_text())

    def test_a_damaged_line_costs_only_its_pane(self):
        """Whatever kitty's own note holds, the rest of the layout comes back, and so does what runs in that very pane."""
        two = [self.start("sleep", "60").pid for _ in range(2)]
        for block, pid in zip((ONE, TWO), two):
            self.view(block, pid, kitty=self.kitty)
        name = lambda block, pid: f"{K.WAS}={block}:{pid}:{P.read(pid).start}"
        good = f"new_tab\nlaunch --env={name(TWO, two[1])} --cwd=/two\n"
        for note in ("null", "[]", "3", '"x"', "{", "[" * 100000, '{"id": {}}'):
            for bad in (f"launch {shlex.quote('kitty-unserialize-data=' + note)} --env={name(ONE, two[0])} --cwd=/one", f"launch 'kitty-unserialize-data={note}"):
                with self.subTest(note=note[:20], bad=bad[:10]):
                    self.close_claims()
                    self.save(f"new_tab\n{bad}\n{good}")
                    got = R.session(str(self.dir))
                    self.assertEqual([got.count(name(b, pid)) for b, pid in zip((ONE, TWO), two)], [1, 1], got)
        with mock.patch.object(R, "question", side_effect=KeyError("a record of the journal")):
            self.assertEqual(R.inert("launch --cwd=/one\nlayout tall\n"), "launch\nlayout tall\n")

    def test_who_starts_kitty_for_something_gets_that(self):
        for argv, plain in ((["kitty"], True), (["kitty", "-o", "a=b", "--start-as=maximized"], True), (["kitty", "nvim"], False), (["kitty", "-d", "/x"], False),
                            (["kitty", "--class=float"], False), (["kitty", "--session", "x"], False), (["kitty", "--config", "c", "htop"], False)):
            with self.subTest(argv=argv):
                self.assertEqual(R.plain_start(argv), plain)

    def test_a_startup_session_of_their_own_wins(self):
        conf, more = self.dir / "kitty.conf", self.dir / "more.conf"
        conf.write_text("include more.conf\n")
        for line, own in (("", False), ("startup_session none", False), ("startup_session ~/mine", True)):
            more.write_text(line + "\n")
            self.assertEqual(R.users_own(str(conf)), own)

    def test_it_looks_in_the_config_that_kitty_reads(self):
        for argv, env, want in (([], {"KITTY_CONFIG_DIRECTORY": "/a", "XDG_CONFIG_HOME": "/b"}, ["/a/kitty.conf"]), ([], {"XDG_CONFIG_HOME": "/b"}, ["/b/kitty/kitty.conf"]),
                                (["-c", "/x.conf", "--config=/y.conf"], {"XDG_CONFIG_HOME": "/b"}, ["/x.conf", "/y.conf"])):
            self.assertEqual(R.configs(["kitty", *argv], env), want)

    def test_their_startup_session_is_found_wherever_kitty_reads_it(self):
        """Also in files matched by a pattern, a continued line, the environment or what a program of theirs prints. What cannot be read may name one."""
        conf, mine = self.dir / "kitty.conf", self.dir / "sessions-mine.conf"
        none, own = (mine.write_text, "font_size 12\n"), (mine.write_text, "startup_session ~/mine\n")
        gen = self.dir / "gen.py"
        for line, (write, text), want in (
                ("globinclude sessions*.conf", none, False), ("globinclude sessions*.conf", own, True), ("globinclude sessions*.conf", (mine.write_text, "startup_session\n\\ ~/mine\n"), True),
                ("globinclude sessions*.conf", (lambda _t: mine.chmod(0), ""), True), ("include gone.conf", none, False), ("include kitty.conf", none, False),
                (f"geninclude {ROOT}/python/kittymux_layout.py", none, False), ("geninclude gen.py", (gen.write_text, "print('font_size 12')"), False),
                ("geninclude gen.py", (gen.write_text, "print('startup_session ~/mine')"), True), ("geninclude gone.py", none, True),
                ("envinclude MINE_*", none, True), ("envinclude OTHER_*", none, False), ("font_size 12\n" * 90000, none, True)):
            mine.unlink(missing_ok=True)
            mine.write_text("")
            write(text)
            conf.write_text(line + "\n")
            with self.subTest(line=line[:60], text=text), mock.patch.dict(os.environ, {"MINE_KITTY": "startup_session ~/mine", "OTHER_KITTY": "font_size 12"}):
                self.assertEqual(R.users_own(str(conf)), want)


if __name__ == "__main__":
    unittest.main()
