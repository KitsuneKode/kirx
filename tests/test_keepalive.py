"""Keep this tab alive, with real processes: tests/fake_claude.py notes every start, end and second copy."""
import os
import pathlib
import subprocess
import sys
import tempfile
import threading
import time
import types
import unittest
import uuid
from concurrent.futures import ThreadPoolExecutor
from unittest.mock import MagicMock, patch

HERE = pathlib.Path(__file__).resolve().parent
sys.path.insert(0, str(HERE.parent / "python"))
import kittymux_ask as Ask  # noqa: E402
import kittymux_askpx  # noqa: E402
import kittymux_keepalive as K  # noqa: E402
import kittymux_pages  # noqa: E402
import kittymux_rexattach as RA  # noqa: E402
import kittymux_theme as T  # noqa: E402

FAST = dict(stop_s=20, start_s=20, gone_s=5)      # none of these is waited out, except where a test shortens it


@unittest.skipUnless(hasattr(os, "pidfd_open"), "Linux only")
class Case(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.dir = pathlib.Path(tmp.name)
        self.log, self.home, self.work = self.dir / "log", self.dir / "home", self.dir / "a folder"
        self.work.mkdir(), self.home.mkdir()
        self.sid = str(uuid.uuid4())      # its own: another run of these tests on this computer is another conversation
        self.exe = self.dir / "claude"
        self.exe.write_text((HERE / "fake_claude.py").read_text())
        self.env = dict(PATH=os.environ["PATH"], HOME=str(self.home), KEEP_LOG=str(self.log), KITTY_WINDOW_ID="5", PROBE="x" * 9, KEEP_SID=self.sid)
        self.alive = []
        self.addCleanup(self.end_all)
        self.enterContext(patch.dict(os.environ, KITTYMUX_STATE=str(self.dir / "state")))
        os.environ.pop("KITTYMUX_CLAUDE_HOME", None)

    def end_all(self):
        for pid, _ in K.copies("claude", self.sid):
            os.kill(pid, 9)
        for p in self.alive:
            p.kill()
            p.wait()

    def run_it(self, *args, env=None, shell=False, exe=None):
        cmd = [sys.executable, str(exe or self.exe), *args]
        if shell:                                         # as in a real pane: the agent is the shell's child
            cmd = ["bash", "-c", '"$@"; while :; do read -r -t 9 <> <(:); done', "bash", *cmd]
        before = len(self.said("start"))
        p = subprocess.Popen(cmd, cwd=self.work, env=env or self.env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        self.alive.append(p)
        self.until(lambda: len(self.said("start")) > before)
        return p

    def until(self, good):
        end = time.monotonic() + 20
        while not good():
            self.assertLess(time.monotonic(), end)
            time.sleep(.02)

    def said(self, what):
        return [row for row in (self.log.read_text().splitlines() if self.log.exists() else ()) if row.split()[0] == what]

    def order(self):
        return [" ".join(row.split()[:2]) for row in self.log.read_text().splitlines()]

    def row(self, pid, shell=0):
        return dict(id=5, pid=shell or pid, cwd=str(self.work), fg=[dict(pid=pid, cmdline=K._argv(pid))])

    def seen(self, pid, sid=""):
        return pid, K.R.proc_start(pid), sid or self.sid

    def read(self, pid, seen=None, shell=0):
        return K.read(self.row(pid, shell), str(self.home), seen or self.seen(pid))

    def agent(self, *args, env=None):
        p = self.run_it(*args, env=env)
        return self.read(p.pid), p

    def refused(self, why, *args):
        with self.assertRaises(K.Cannot) as got:
            K.read(*args)
        self.assertEqual(str(got.exception), why)


class Server:
    """A Rex server without Rex (tests/smoke_keep.sh has the real one), with faults.
    lost: it does what it is asked and the answer never comes. deaf: it never hears it. late: what it starts comes up a moment later.
    no: it declines. other: it opens another conversation. down: nobody there."""
    def __init__(self, env, *faults):
        self.env, self.faults, self.blocks, self.made, self.asked = env, set(faults), {}, [], 0

    def connect(self, _where=None):
        if "down" in self.faults:
            raise OSError("no server")
        seen = set()                                      # a connection hears about a terminal only after it attached to its session

        def call(method, body):
            if method == "session.attach":
                seen.add(body["session_id"])
            elif "block_id" in body and body["session_id"] not in seen:
                raise RA.Declined("not attached")
            return self.call(method, body)
        return types.SimpleNamespace(call=call, ws=MagicMock()), "here"

    def spawn(self, command, cwd):
        env = {k: v for k, v in self.env.items() if k != "KITTY_WINDOW_ID"}
        if "other" in self.faults:
            command = command[:-1] + [str(uuid.uuid4())]
            env["KEEP_NEW"] = "1"
        if "late" in self.faults:
            command = ["sh", "-c", 'sleep 1; exec "$@"', "sh", *command]
        return subprocess.Popen(command, cwd=cwd, env=env, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)

    def call(self, method, body):
        if method == "session.list":
            return dict(sessions=[dict(session_id="s")] if self.blocks or "first" not in self.faults else [])
        if method == "session.new_window":
            return self.create(body["layout"])
        if method == "session.create":
            first, = body["initial_windows"]
            return dict(session_id="s", initial_windows=[self.create(first["layout"])])
        if method == "session.attach":
            return dict(view=dict(blocks=list(self.blocks)))
        p = self.blocks[body["block_id"]]
        if method == "block.close":
            del self.blocks[body["block_id"]]
            p.terminate()
            return {}
        return dict(last_exit=None, child=dict(pid=p.pid)) if p.poll() is None else dict(last_exit=dict(code=1), child=None)

    def create(self, layout):
        self.asked += 1
        if "no" in self.faults:
            raise RA.Declined("no")
        if "deaf" in self.faults:
            raise OSError("no answer")
        options, name = layout["block"]["options"], f"b{len(self.made)}"
        self.blocks[name] = p = self.spawn(list(options["command"]), options["cwd"])
        self.made.append(p)
        if "lost" in self.faults:
            raise OSError("no answer")
        return dict(window_id="w", block_ids=[name])


class Reading(Case):
    def test_the_exact_conversation_its_folder_and_its_flags(self):
        agent, p = self.agent("--model", "one")
        self.assertEqual((agent.name, agent.sid, agent.cwd), ("claude", self.sid, str(self.work)))
        self.assertEqual(list(agent.argv), [sys.executable, str(self.exe), "--model", "one", "--resume", self.sid])
        self.assertEqual([pid for pid, _ in agent.procs], [p.pid])

    def test_another_account_is_found_and_goes_along(self):
        account = self.dir / "second"
        agent, _ = self.agent(env=dict(self.env, CLAUDE_CONFIG_DIR=str(account)))
        self.assertEqual(agent.home, str(account))
        self.assertEqual(K.command(agent)[:2], ["env", f"CLAUDE_CONFIG_DIR={account}"])

    def test_nothing_else_of_its_environment_goes_along(self):
        agent, _ = self.agent()
        self.assertIn("PROBE", agent.env)
        self.assertNotIn(self.env["PROBE"], " ".join(K.command(agent)))

    def test_only_what_the_process_says(self):
        """Not the latest one in its folder, and not the one it was started on: that may be another by now."""
        words = self.home / f".claude/projects/-work/{self.sid}.jsonl"
        words.parent.mkdir(parents=True)
        words.touch()
        p = self.run_it("--resume", self.sid)
        for f in (self.home / ".claude" / "sessions").iterdir():
            f.unlink()
        self.refused(K.UNKNOWN, self.row(p.pid), str(self.home), self.seen(p.pid))

    def test_only_a_start_kirx_can_repeat(self):
        """A word it does not know may be a first task, which would run a second time, or open another conversation."""
        can = lambda name, *args: (got := K.again(name, (name, *args), 0, "ID")) and list(got[1:])      # noqa: E731
        opens = ["--resume", "ID"]
        for args, want in (((), opens), (("--model", "one", "--verbose"), ["--model", "one", "--verbose", *opens]), (("--model=one",), ["--model=one", *opens]),
                           (("--dangerously-skip-permissions",), ["--dangerously-skip-permissions", *opens]),
                           (("--resume", "ID"), opens), (("--resume", "OLD", "--model", "one"), ["--model", "one", *opens]), (("--continue",), opens),
                           (("-r",), opens), (("--session-id", "OLD"), opens),
                           (("do this",), None), (("--model", "one", "do this"), None), (("--verbose", "do this"), None), (("--resume", "OLD", "do this"), None),
                           (("--resume", "ID", "do this"), None), (("--continue", "do this"), None), (("--fork-session",), None),
                           (("--resume", "OLD", "--fork-session"), None), (("--model",), None), (("--model", "--fork-session"), None),
                           (("--verbose=1",), None), (("--", "do this"), None), (("--settings", "{}"), None), (("-p", "do this"), None), (("--new-option",), None)):
            with self.subTest(args=args):
                self.assertEqual(can("claude", *args), want)
        for args, want in (((), ["resume", "ID"]), (("-m", "one", "resume", "ID"), ["-m", "one", "resume", "ID"]), (("resume", "ID", "do this"), None),
                           (("do this",), None), (("fork", "OLD"), None), (("exec", "do this"), None)):
            with self.subTest(codex=args):
                self.assertEqual(can("codex", *args), want)

    def test_one_it_cannot_repeat_is_left_running(self):
        for args in (("do this",), ("--fork-session",), ("--new-option", "x")):
            with self.subTest(args):
                p = self.run_it(*args)
                self.refused(K.UNMOVED, self.row(p.pid), str(self.home), self.seen(p.pid))
                self.assertIsNone(p.poll())
                self.end_all()

    def test_codex_is_known_by_the_one_file_it_holds_open(self):
        def hold(*ids):
            files = [str(self.dir / f"rollout-2027-01-02T03-04-05-{i}.jsonl") for i in ids]
            p = subprocess.Popen([sys.executable, "-c", "import sys,time\nf=[open(x,'w') for x in sys.argv[1:]]\nprint(1,flush=True)\ntime.sleep(60)", *files],
                                 stdout=subprocess.PIPE)
            self.addCleanup(p.stdout.close)
            self.alive.append(p)
            p.stdout.readline()
            return p.pid
        one, two = str(uuid.uuid4()), str(uuid.uuid4())
        self.assertEqual(K.conversation("codex", [hold(one)], ""), one)
        self.assertEqual(K.conversation("codex", [hold(one, two)], ""), "")
        self.assertEqual(K.conversation("codex", [hold()], ""), "")

    def test_a_conversation_without_a_word(self):
        (self.dir / "empty").touch()
        p = self.run_it()
        self.refused(K.EMPTY, self.row(p.pid), str(self.home), self.seen(p.pid))

    def test_open_twice_already(self):
        p = self.run_it()
        self.run_it("--resume", self.sid)
        self.refused(K.TWICE, self.row(p.pid), str(self.home), self.seen(p.pid))

    def test_an_agent_that_left(self):
        self.refused(K.GONE, dict(id=5, pid=1, cwd="/", fg=[dict(pid=1, cmdline=["zsh"])]), str(self.home))
        self.refused(K.GONE, None, str(self.home))

    def test_the_question_was_about_one_process_in_one_conversation(self):
        p = self.run_it()
        pid, start, sid = self.seen(p.pid)
        for seen in ((), (pid + 1, start, sid), (pid, str(int(start) - 1), sid), (pid, start, str(uuid.uuid4()))):
            with self.subTest(seen=seen):
                self.refused(K.CHANGED, self.row(p.pid), str(self.home), seen)
        agent = self.read(p.pid)
        self.assertTrue(K.same(agent))
        mine, = (self.home / ".claude" / "sessions").iterdir()
        mine.write_text(mine.read_text().replace(sid, str(uuid.uuid4())))               # /clear: the same process, another conversation
        self.assertFalse(K.same(agent))

    def test_one_move_at_a_time(self):
        with K.alone():
            with self.assertRaises(K.Cannot) as got, K.alone():
                pass
        self.assertEqual(str(got.exception), K.MOVING)
        with K.alone():
            pass


class Moving(Case):
    """Whatever Rex does, there is never a second copy, and "Carry on here" is offered only where there is none."""
    def rex(self, *faults):
        import kittymux_rexclient as C
        self.server, self.shown = Server(self.env, *faults), 0
        self.enterContext(patch.object(C, "connect_client", self.server.connect))
        self.addCleanup(lambda made=self.server.made: self.alive.extend(made))
        return K.Rex

    def view(self, rex):
        self.shown += 1
        return True

    def move(self, agent, connect, view=None, **more):
        K.move(agent, connect, view or self.view, **{**FAST, **more})

    def fails(self, why, carry, *args, **more):
        with self.assertRaises(K.Cannot) as got:
            self.move(*args, **more)
        self.assertEqual((str(got.exception), got.exception.carry), (why, carry))
        self.assertEqual(self.said("TWICE"), [])
        if carry:
            self.assertEqual(K.copies("claude", self.sid), ())
        self.assertLessEqual(self.server.asked, 1)
        return got.exception

    def nobody_knows(self, *args, **more):
        no = self.fails(K.LOST, False, *args, **more)
        self.assertEqual((no.title, no.sent, self.server.asked, self.shown), (K.MAYBE, "s", 1, 0))

    def test_one_ends_before_the_other_starts(self):
        agent, old = self.agent()
        self.move(agent, self.rex())
        self.assertEqual(self.order(), ["start kitty", "end kitty", "start rex"])
        self.assertEqual((old.wait(1), self.shown, self.server.asked), (0, 1, 1))
        self.assertIn(f"{self.sid} {self.work}", self.said("start")[1])

    def test_the_first_session_there_is(self):
        agent, _ = self.agent()
        self.move(agent, self.rex("first"))
        self.assertEqual((self.order(), self.server.asked, len(self.server.blocks)), (["start kitty", "end kitty", "start rex"], 1, 1))

    def test_only_a_no_to_the_request_itself_is_a_clear_no(self):
        """It was made: a no to anything asked after that says nothing about the program."""
        for asked in (".process", "session.list", "session.attach"):
            with self.subTest(asked):
                agent, _ = self.agent()
                rex, answer = self.rex("late"), self.server.call

                def call(method, body, asked=asked, server=self.server, answer=answer):
                    if server.made and method.endswith(asked):
                        raise RA.Declined("busy")
                    return answer(method, body)
                self.server.call = call
                self.nobody_knows(agent, rex)
                self.until(lambda: len(K.copies("claude", self.sid)) == 1)
                self.end_all()

    def test_under_a_shell(self):
        shell = self.run_it(shell=True)
        pid = int(self.said("start")[0].split()[2])
        self.move(self.read(pid, shell=shell.pid), self.rex())
        self.assertEqual(self.order(), ["start kitty", "end kitty", "start rex"])
        self.assertIsNone(shell.poll())                   # the shell is not ours to end

    def test_no_server_touches_nothing(self):
        agent, old = self.agent()
        self.fails(K.NO_REX, False, agent, self.rex("down"))
        self.assertEqual((old.poll(), self.order()), (None, ["start kitty"]))

    def test_a_change_at_the_last_moment_touches_nothing(self):
        agent, old = self.agent()
        self.fails(K.CHANGED, False, agent, self.rex(), sure=lambda: False)
        self.assertEqual((old.poll(), self.server.asked), (None, 0))

    def test_one_that_does_not_stop_is_never_killed(self):
        (self.dir / "stubborn").touch()
        agent, old = self.agent()
        self.fails(K.STAYS, False, agent, self.rex(), stop_s=.6)
        self.assertEqual((old.poll(), self.server.asked), (None, 0))

    def test_a_number_used_again_is_not_ours(self):
        p = self.run_it()
        self.assertTrue(K.stop([(p.pid, "1")], .5))
        self.assertIsNone(p.poll())

    def test_a_clear_no_or_an_end_that_was_seen_lets_it_carry_on(self):
        for fault in ("no", "refuse"):
            with self.subTest(fault):
                (self.dir / "refuse").touch()
                agent, _ = self.agent()
                self.fails(K.FAILED, True, agent, self.rex(fault))
                self.assertEqual(self.server.blocks, {})              # a saved terminal would start again with the server

    def test_without_an_answer_it_is_asked_once_and_nothing_is_offered(self):
        """The copy may come up after every wait here is over, and until then nothing shows it."""
        for faults in (("lost",), ("lost", "late"), ("deaf",)):
            with self.subTest(faults):
                agent, _ = self.agent()
                self.nobody_knows(agent, self.rex(*faults))
                time.sleep(1.5)
                self.assertEqual((len(K.copies("claude", self.sid)), self.server.asked), (int("deaf" not in faults), 1))
                self.end_all()

    def test_the_first_session_without_an_answer(self):
        agent, _ = self.agent()
        self.assertEqual(self.fails(K.LOST, False, agent, self.rex("first", "deaf")).sent, "")

    def test_it_was_lost_on_the_way_and_opened_elsewhere_since(self):
        """Nothing is left here that could ask a second time."""
        agent, _ = self.agent()
        with self.assertRaises(K.Cannot) as got:
            self.move(agent, self.rex("deaf"))
        self.run_it("--resume", self.sid, env={k: v for k, v in self.env.items() if k != "KITTY_WINDOW_ID"})
        self.server.faults.clear()
        self.assertEqual({k for k, v in vars(got.exception).items() if callable(v)}, set())
        self.assertEqual((len(K.copies("claude", self.sid)), self.server.asked, self.said("TWICE")), (1, 1, []))

    def test_rex_is_not_asked_while_another_process_has_it(self):
        """Opened somewhere else between the last look and the request, in Rex or not."""
        agent, _ = self.agent()
        rex = self.rex()
        ready = rex.ready

        def opened(me):
            ready(me)
            if not K._alive(agent.procs):
                self.run_it("--resume", self.sid)
        with patch.object(rex, "ready", opened):
            self.fails(K.TWICE, False, agent, rex, gone_s=.5)
        self.assertEqual((self.server.asked, len(K.copies("claude", self.sid))), (0, 1))

    def test_rex_that_went_before_it_was_asked_started_nothing(self):
        agent, _ = self.agent()
        rex, answer = self.rex(), self.server.call

        def call(method, body):
            if not K._alive(agent.procs):
                raise OSError("gone")
            return answer(method, body)
        self.server.call = call
        self.fails(K.NO_REX, True, agent, rex)
        self.assertEqual(self.server.asked, 0)

    def test_alive_is_not_done(self):
        """Another conversation that runs for as long as you like, and the right one that nobody can see."""
        agent, _ = self.agent()
        self.nobody_knows(agent, self.rex("other"), start_s=1)
        agent, _ = self.agent()
        self.assertEqual(self.fails(K.UNSEEN, False, agent, self.rex(), lambda rex: None).sent, "s")
        self.assertEqual(len(K.copies("claude", self.sid)), 1)

    def test_an_end_whose_terminal_stays_is_no_end(self):
        """Rex would start a saved terminal again."""
        (self.dir / "refuse").touch()
        agent, _ = self.agent()
        rex = self.rex()
        with patch("kittymux_rexclient.close_block", side_effect=OSError):
            self.nobody_knows(agent, rex)

    def test_killed_at_any_step(self):
        """kirX itself dies before and after each thing it does, and the copy comes up late. Whatever is left then, it is one at most."""
        def die(at):
            folder, sid = self.dir / str(at), str(uuid.uuid4())
            folder.mkdir()
            code = subprocess.run([sys.executable, HERE / "test_keepalive.py", "die", str(at), folder, sid], stdout=subprocess.DEVNULL).returncode
            time.sleep(1.5)                               # a late one is up by now
            left, log = K.copies("claude", sid), (folder / "log").read_text()
            for pid, _ in left:
                os.kill(pid, 9)
            return code, len(left), log.count("TWICE"), log.count("start")
        with ThreadPoolExecutor(7) as pool:
            got = list(pool.map(die, range(1, 15)))
        ends = [code for code, *_ in got]
        self.assertEqual(set(ends), {-9, 0}, got)         # every step was reached: the last ones had nothing left to die at
        self.assertGreaterEqual(ends.count(-9), 12)
        self.assertEqual([row for row in got if row[1] > 1 or row[2] or row[3] > 2], [])
        self.assertEqual({row[1:] for row in got if row[0] == 0}, {(1, 0, 2)})
        self.assertIn((-9, 0, 0, 1), got)                 # stopped, and Rex not asked yet


class Menu(unittest.TestCase):
    def test_which_tabs_have_it(self):
        claude, shell, rex = (["claude"],), (["zsh"],), {"kittymux_rex_block": "b"}
        for panes, said in (([(claude, {})], "Keep this tab alive"), ([(claude, {}), (shell, {})], "Keep Claude Code alive"),
                            ([(claude, {}), ((["codex"],), {})], ""), ([(shell, {})], ""), ([(claude, rex)], ""),
                            ([((["opencode"],), {})], ""), ([], "")):
            with self.subTest(panes=panes):
                self.assertEqual(K.label(panes), said)

    def test_the_row(self):
        got = dict(id=7, title="Tab", muted=False, folder="/srv", keep="Keep this tab alive")
        rows = {r["title"]: r["action"] for r in kittymux_pages.tab(got)}
        self.assertEqual(rows["Keep this tab alive"], {"op": "tab", "do": "keep", "tab": 7})
        self.assertNotIn("Keep this tab alive", [r["title"] for r in kittymux_pages.tab(dict(got, keep=""))])


class Asking(unittest.TestCase):
    def ask(self, ready=True, installed=True, state="", args=()):
        pane = types.SimpleNamespace(id=5, user_vars={})
        self.boss, self.started = MagicMock(window_id_map={5: pane}), []
        import kittymux_rexclient as C
        with patch.object(K, "_panes", return_value=[(pane, [["claude", *args]], {})]), patch.object(C, "is_local_rex_ready", return_value=ready), \
                patch.object(K.shutil, "which", return_value="/usr/bin/rex" if installed else None), \
                patch("kittymux_closerule.check", return_value=({"5": (state, "Claude Code")}, [5]) if state else ({}, [])), \
                patch.object(K, "_seen", return_value=(9, "1", "conv")), \
                patch.object(K, "start", side_effect=lambda b, p, seen=(): self.started.append((p.id, *seen))):
            self.assertTrue(K.ask(self.boss, 7))
            said, answer = self.boss.confirm.call_args.args
            self.assertFalse(self.boss.confirm.call_args.kwargs["confirm_on_accept"])        # every question starts on Cancel
            answer(False)
            self.assertEqual(self.started, [])
            answer(True)
        return said

    def test_it_says_what_it_is_and_what_it_is_not(self):
        said = self.ask()
        self.assertEqual((said.title, said.yes), ("Keep Claude Code alive?", "Keep alive"))
        self.assertIn("restarts in the same conversation", said.line)
        self.assertIn("Sleep pauses it", said.line)
        self.assertEqual(self.started, [(5, 9, "1", "conv")])          # it goes along: one process, one conversation, and what was said

    def test_a_working_agent_is_named_first(self):
        said = self.ask(state="working")
        self.assertTrue(said.line.startswith("Claude Code is working.\n"))
        for quiet in ("finished", ""):          # nothing would be interrupted, so nothing is said
            self.assertTrue(self.ask(state=quiet).line.startswith("It restarts"))

    def test_a_permission_bypass_is_named(self):
        self.assertNotIn(K.BYPASS, self.ask().line)
        said = self.ask(state="working", args=["--dangerously-skip-permissions"])
        self.assertIn(K.BYPASS, said.line.split("\n"))
        self.assertEqual(self.started, [(5, 9, "1", "conv", "busy")])

    def test_nothing_is_promised_for_one_that_cannot_be_moved(self):
        """The overlay says why, and nothing was stopped."""
        for argv, seen in ((["claude"], ()), (["claude", "do this"], (9, "1", "conv")), (["claude", "--fork-session"], (9, "1", "conv"))):
            import kittymux_rexclient as C
            pane, boss, started = types.SimpleNamespace(id=5, user_vars={}), MagicMock(), []
            with self.subTest(argv), patch.object(K, "_panes", return_value=[(pane, [argv], {})]), patch.object(C, "is_local_rex_ready", return_value=True), \
                    patch.object(K, "_seen", return_value=seen), patch.object(K, "start", side_effect=lambda *a: started.append(a) or True):
                self.assertTrue(K.ask(boss, 7))
                self.assertEqual((started, boss.confirm.called), ([(boss, pane)], False))

    def test_rex_first(self):
        self.assertEqual(self.ask(ready=False).yes, "Start Rex")
        cmd = self.boss.run_background_process.call_args.args[0]
        self.assertEqual(cmd[1:], ["rex", "setup", "--start"])
        self.assertEqual(self.started, [])
        self.assertEqual(self.ask(ready=False, installed=False).yes, "Open its page")
        self.boss.open_url.assert_called_once()

    def test_every_line_fits_the_card(self):
        import cairo
        import kittymux_barpx as B
        import kittymux_paint as dp
        pal = T.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        pt = dp.Painter(cairo.Context(cairo.ImageSurface(cairo.FORMAT_ARGB32, 9, 9)), 1, pal, None)
        room = kittymux_askpx.WIDTH - 2 * kittymux_askpx.PAD
        for said in (self.ask(), self.ask(state="working", args=["--dangerously-skip-permissions"]), self.ask(ready=False), self.ask(ready=False, installed=False)):
            for line in said.line.split("\n"):
                with self.subTest(line=line):
                    self.assertLessEqual(pt.text_w(line, B.T_META, family=B.UI), room)

    def test_more_lines_make_the_card_taller_and_the_buttons_follow(self):
        pal = T.from_colors({"background": 0x0D1116, "foreground": 0xDCE0E5})
        one, three = (kittymux_askpx.render("T", line, "Yes", "No", pal, 500, 1) for line in ("a", "a\nb\nc"))
        step = 2 * kittymux_askpx.LINE_STEP
        self.assertEqual((one.height, three.height), (kittymux_askpx.HEIGHT, kittymux_askpx.HEIGHT + step))
        self.assertEqual(three.hits[0][1] - one.hits[0][1], step)


def die(at, folder, sid):
    """One whole move in a process of its own, which kills itself at step `at`."""
    import kittymux_rexclient as C
    folder, steps = pathlib.Path(folder), []
    exe, home, work = folder / "claude", folder / "home", folder / "work"
    home.mkdir(), work.mkdir()
    exe.write_text((HERE / "fake_claude.py").read_text())
    env = dict(PATH=os.environ["PATH"], HOME=str(home), KEEP_LOG=str(folder / "log"), KITTY_WINDOW_ID="5", KEEP_SID=sid)

    def step(name):
        if name not in steps:                             # what is asked over and over while it waits counts once
            steps.append(name)
            if len(steps) == int(at):
                os.kill(os.getpid(), 9)

    def watched(call):
        def inner(*args, **more):
            name = call.__name__, str(args[0]) if call.__name__ == "call" else ""
            step((*name, "before"))
            got = call(*args, **more)
            step((*name, "after"))
            return got
        return inner
    old = subprocess.Popen([sys.executable, str(exe)], cwd=work, env=env, stdout=subprocess.PIPE)
    old.stdout.readline()
    threading.Thread(target=old.wait, daemon=True).start()
    row = dict(id=5, pid=old.pid, cwd=str(work), fg=[dict(pid=old.pid, cmdline=K._argv(old.pid))])
    agent = K.read(row, str(home), (old.pid, K.R.proc_start(old.pid), sid))
    server = Server(env, "late")
    C.connect_client, server.call = server.connect, watched(server.call)
    K.stop = watched(K.stop)
    K.move(agent, K.Rex, watched(lambda rex: True), **FAST)
    os._exit(0)


if __name__ == "__main__":
    if sys.argv[1:2] == ["die"]:
        die(*sys.argv[2:])
    unittest.main()
