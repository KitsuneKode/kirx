"""Stay awake: when the hold is wanted, that it is let go, and that the sidebar says only what logind granted.
Every process here is a stand-in called systemd-inhibit on a private PATH: no test asks the real logind for anything."""
import os
from pathlib import Path
import signal
import subprocess
import sys
import tempfile
import time
from types import SimpleNamespace as NS
import unittest
from unittest import mock

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_awake as A  # noqa: E402
import kittymux_hold as H  # noqa: E402
import kittymux_lid as L  # noqa: E402
import kittymux_pxbar as PX  # noqa: E402
import kittymux_rexclient as RC  # noqa: E402
import kittymux_scan as S  # noqa: E402
import kittymux_switches  # noqa: E402
import kittymux_working as W  # noqa: E402

GRANTS = '#!/bin/sh\necho "$$ $*" >> "$FAKE_LOG"\nwhile [ "${1#--}" != "$1" ]; do shift; done\n"$@"\nend=$?\necho "$$ gone" >> "$FAKE_LOG"\nexit $end\n'
REFUSES = '#!/bin/sh\necho "$$ $*" >> "$FAKE_LOG"\nexit 1\n'


class Fake(unittest.TestCase):
    """A private PATH with a stand-in systemd-inhibit, a state folder and a power supply."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        (self.dir / "bin").mkdir()
        self.log, self.let_go = self.dir / "log", self.dir / "state/awake-let-go"
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": f"{self.dir}/bin:/usr/bin:/bin", "FAKE_LOG": str(self.log), "KITTYMUX_STATE": str(self.dir / "state"),
            "KITTYMUX_POWER_SUPPLY": str(self.dir / "power"), "KITTYMUX_AWAKE": "1",
            "KITTYMUX_INPUT": str(self.dir / "no-lid"), "KITTYMUX_REX": "0"}))       # never this computer's own Rex
        self.install(GRANTS)
        self.power("1")
        self.forget()
        self.addCleanup(self.forget)

    def forget(self):
        H.release()
        H._RT.failed = 0.0
        L._RT.lid = None
        vars(A._RT).update(since=None, seen=None, quiet=False, n=0, enrolled={}, at_work={}, power=(0.0, False), rex=(0.0, False), lines=())
        W._RT.file = None, ()
        vars(PX._S).pop("rex_feed", None)
        self.let_go.unlink(missing_ok=True)

    def install(self, script):
        p = self.dir / "bin/systemd-inhibit"
        p.write_text(script)
        p.chmod(0o755)

    def power(self, online, **battery):
        for name, kind, rest in (("AC", "Mains", {"online": online}), ("BAT0", "Battery", {"status": "Discharging"} | battery)):
            d = self.dir / "power" / name
            d.mkdir(parents=True, exist_ok=True)
            for k, v in ({"type": kind} | rest).items():
                (d / k).write_text(v + "\n")

    def asked(self):
        return [x for x in (self.log.read_text().splitlines() if self.log.exists() else []) if "--what" in x]

    def until(self, what, seconds=5.0):
        end = time.monotonic() + seconds
        while not what():
            self.assertLess(time.monotonic(), end, "never happened")
            time.sleep(0.01)

    def agent(self):
        """A process to be an agent: what is asked of one run must not go to the next, so it has to be a real one."""
        p = subprocess.Popen(["sleep", "300"])
        self.addCleanup(lambda: (p.kill(), p.wait()))
        return p

    def boss(self, n, **uv):
        return NS(all_windows=[self.window(i, **uv) for i in range(1, n + 1)], os_window_map={1: NS(os_window_id=1)})

    def window(self, i, **uv):
        return NS(id=i, user_vars=uv, _kirx_agent=self.agent().pid)

    def scan(self, boss, now, state="working"):
        return A.tick(boss, {str(w.id): {"state": state, "agent": "claude"} for w in boss.all_windows}, now)

    def awake(self, n=2, now=100.0):
        """Run until the line says the hold is there."""
        boss = self.boss(n)
        self.scan(boss, now)
        self.scan(boss, now + A.TAKE_AFTER_S)
        self.until(lambda: self.scan(boss, now + 6) or A.lines())
        return boss


class Hold(Fake):
    def test_nothing_is_claimed_before_logind_grants_it(self):
        self.install('#!/bin/sh\nsleep 0.3\n' + GRANTS.split("\n", 1)[1])
        H.take("idle", 1.0)
        self.assertFalse(H.held(1.0))
        self.until(lambda: H.held(1.0))

    def test_release_ends_the_process(self):
        H.take("idle", 1.0)
        self.until(lambda: H.held(1.0))
        proc = H._RT.proc
        H.release()
        self.assertFalse(H.held(1.0))
        self.until(lambda: proc.poll() is not None)

    def test_a_refusal_is_not_a_hold_and_is_not_asked_again_at_once(self):
        self.install(REFUSES)
        H.take("idle", 1.0)
        self.until(lambda: not H.held(1.0) and H._RT.proc is None)
        for now in (1.5, 2.0, 60.0):
            H.take("idle", now)
        self.assertEqual(len(self.asked()), 1)
        H.take("idle", 62.0)
        self.until(lambda: len(self.asked()) == 2)

    def test_no_systemd_is_a_refusal(self):
        with mock.patch.dict(os.environ, {"PATH": str(self.dir)}):
            H.take("idle", 1.0)
        self.assertFalse(H.held(1.0))
        self.assertTrue(H._RT.failed)

    def test_somebody_else_ending_it_is_seen(self):
        H.take("idle", 1.0)
        self.until(lambda: H.held(1.0))
        H._RT.proc.kill()
        self.until(lambda: not H.held(1.0))

    def test_it_dies_with_a_kitty_that_is_killed(self):
        """The holder's only tie to kitty is the pipe. `control` keeps a second copy of it open, and then the hold must stay."""
        code = ("import sys, time, os; sys.path.insert(0, sys.argv[1]); import kittymux_hold as H\nH.take('idle', 1.0)\n"
                "while not H.held(1.0): time.sleep(.01)\n"
                "if sys.argv[2] == 'control':\n import subprocess; subprocess.Popen(['sleep', '3'], pass_fds=[H._RT.proc.stdin.fileno()], stdout=subprocess.DEVNULL)\n"
                "print('held', flush=True); time.sleep(60)")
        for mode in ("plain", "control"):
            self.log.unlink(missing_ok=True)
            p = subprocess.Popen([sys.executable, "-c", code, str(Path(A.__file__).parent), mode], stdout=subprocess.PIPE, text=True)
            self.assertEqual(p.stdout.readline(), "held\n")
            p.send_signal(signal.SIGKILL)
            p.wait()
            p.stdout.close()
            gone = lambda: "gone" in self.log.read_text()  # noqa: E731
            if mode == "plain":
                self.until(gone)
            else:
                time.sleep(0.5)
                self.assertFalse(gone(), "the control cannot see a hold that stays")


class Deciding(Fake):
    def test_held_while_agents_work_and_the_line_counts_them(self):
        boss = self.awake(2)
        self.assertEqual(A.lines()[0].text, "Awake until 2 finish")
        self.assertIn("--what=idle --mode=block --who=kirX", self.asked()[0])
        A.tick(boss, {"1": {"state": "working", "agent": "claude"}, "2": {"state": "done", "agent": "claude"}}, 107.0)
        self.assertEqual(A.lines()[0].text, "Awake until 1 finishes")

    def test_any_other_state_lets_go_after_a_moment(self):
        for state in ("waiting", "limited", "done", "error", "idle"):
            with self.subTest(state):
                self.forget()
                boss = self.awake(1)
                proc = H._RT.proc
                self.assertTrue(self.scan(boss, 106.5 + A.LINGER_S, state), "the line has to be redrawn away")
                self.assertEqual((H._RT.proc, A.lines()), (None, ()))
                self.until(lambda: proc.poll() is not None)

    def test_between_two_turns_it_holds_on_without_a_gap(self):
        boss = self.awake(1)
        proc, line = H._RT.proc, A.lines()
        for now, state in ((107, "done"), (115, "done"), (116, "working"), (117, "idle"), (125, "idle"), (126, "working")):
            self.assertEqual(self.scan(boss, now, state), {})
            self.assertEqual((H._RT.proc, A.lines()), (proc, line), (now, state))
        self.scan(boss, 137, "done")
        self.assertIsNone(H._RT.proc)

    def test_a_config_reload_keeps_the_hold_and_a_scan_that_cannot_start_does_not(self):
        self.awake(1)
        proc = H._RT.proc
        for works in (True, False):
            with mock.patch.object(S, "ensure_started", return_value=works), mock.patch.object(S, "_install_quit_capture"):
                S.restart()
            self.assertIs(H._RT.proc, proc if works else None)

    def test_a_scan_that_loses_its_timer_lets_go(self):
        """At any change of pace, not only after a reload: kitty refuses, kitty raises, or the scan itself breaks."""
        fast = NS(remove_timer=lambda _id: None)
        for name, add in (("refused", mock.Mock(return_value=None)), ("raised", mock.Mock(side_effect=RuntimeError)), ("works", mock.Mock(return_value=9))):
            with self.subTest(name), mock.patch.dict(sys.modules, {"kitty.fast_data_types": fast}), mock.patch.object(S, "_timers", return_value=NS(add=add)), \
                    mock.patch.object(S._RT, "scan_timer", 4), mock.patch.object(S._RT, "interval", 0.5):
                self.forget()
                self.awake(1)
                S._retime(S.SCAN_REST)
                self.assertEqual(H._RT.proc is None, name != "works")
        self.forget()
        self.awake(1)
        with mock.patch.dict(sys.modules, {"kitty.fast_data_types": NS(get_boss=mock.Mock(side_effect=RuntimeError))}):
            S.scan_all()
        self.assertIsNone(H._RT.proc)

    def test_the_state_of_an_older_version_is_filled_in(self):
        """A reload finds the names of the version before: with the hold, without the fields that came later."""
        import importlib
        import types
        for module, name, old in ((A, "_kittymux_awake_rt", {"since": 1.0, "seen": 1.0, "off": False, "power": (0.0, False), "lines": ()}),
                                  (H, "_kittymux_hold_rt", {"proc": None, "what": ""}), (L, "_kittymux_lid_rt", {"lid": None}), (W, "_kittymux_working_rt", {})):
            with self.subTest(name):
                fields = set(vars(module._RT))
                with mock.patch.dict(sys.modules, {name: types.SimpleNamespace(**old)}):
                    spec = importlib.util.spec_from_file_location("fresh", module.__file__)
                    fresh = importlib.util.module_from_spec(spec)
                    spec.loader.exec_module(fresh)
                self.assertLessEqual(fields, set(vars(fresh._RT)))
                self.assertEqual({k: getattr(fresh._RT, k) for k in old}, old)

    def test_off_by_default_and_then_nothing_is_started_or_counted(self):
        del os.environ["KITTYMUX_AWAKE"]
        for now in (1.0, 50.0):
            self.assertEqual(self.scan(self.boss(2), now), {})
        self.assertEqual((A.lines(), self.asked()), ((), []))

    def test_turning_the_switch_off_lets_go(self):
        boss = self.awake()
        os.environ["KITTYMUX_AWAKE"] = "0"
        self.scan(boss, 107.0)
        self.assertIsNone(H._RT.proc)
        self.assertEqual(A.lines(), ())

    def test_a_quick_reply_starts_no_process(self):
        boss = self.boss(1)
        self.scan(boss, 100.0)
        self.scan(boss, 104.0)
        self.scan(boss, 104.5, "done")
        self.scan(boss, 105.0)
        self.scan(boss, 109.0)
        self.assertEqual(self.asked(), [])

    def test_pulling_the_plug_lets_go_and_says_so(self):
        boss = self.awake()
        self.power("0")
        self.scan(boss, 106.0 + A.POWER_EVERY_S)
        self.assertIsNone(H._RT.proc)
        self.assertEqual(A.lines(), (A.Line("battery", "On battery, may sleep"),))

    def test_a_computer_that_refuses_never_reads_awake(self):
        self.install(REFUSES)
        boss = self.awake(1)
        self.assertEqual(A.lines()[0].text, "Cannot stay awake here")
        self.scan(boss, 300.0, "done")
        self.assertEqual(A.lines(), ())

    def test_one_click_lets_go_until_every_agent_has_stopped_once(self):
        boss = self.awake()
        with mock.patch.object(S, "refresh_bar") as redraw:
            A.press(boss, A.LET_GO)
        redraw.assert_called_once()
        self.assertEqual((H._RT.proc, A.lines()), (None, ()))
        A.tick(boss, {"1": {"state": "working", "agent": "claude"}, "2": {"state": "done", "agent": "claude"}}, 120.0)
        self.scan(boss, 125.0, "done")                     # between two turns, not stopped
        self.scan(boss, 126.0)
        self.scan(boss, 133.0)
        self.assertEqual(len(self.asked()), 1)
        self.scan(boss, 133.0 + A.LINGER_S, "done")
        self.scan(boss, 150.0)
        self.scan(boss, 156.0)
        self.until(lambda: len(self.asked()) == 2)

    def test_a_bug_lets_go_and_never_reaches_the_scan(self):
        boss = self.awake()
        with mock.patch.object(W, "everyone", side_effect=RuntimeError):
            self.assertTrue(self.scan(boss, 110.0))
        self.assertEqual((H._RT.proc, A.lines()), (None, ()))

    def test_the_same_line_redraws_nothing(self):
        boss = self.awake()
        self.assertEqual(self.scan(boss, 107.0), {})


def block(name, *states, machine="", title="Task", pid=0):
    return NS(id=f"block:{name}", window="w-" + name[0], title=title, folder="api", records=tuple((s, "claude", pid) for s in states), machine=machine)


def host(ident, *blocks, machine="", endpoint="", offline=False):
    return NS(id=ident, label=ident, endpoint=endpoint, offline=offline, machine=machine, sessions=(NS(terminals=blocks),))


class Here(Fake):
    """One list: what runs on this computer stops when it sleeps, wherever it shows, and counts once."""

    def count(self, *windows, hosts=(), state="working"):
        wins = [NS(id=i, user_vars=uv) for i, uv in enumerate(windows, 1)]
        found = W.everyone(NS(all_windows=wins), {str(w.id): {"state": state, "agent": "claude"} for w in wins}, hosts, str(self.dir / "state"))
        return len(W.here(found))

    def pane(self, server, name="x"):
        return {RC.VAR_SERVER: server, RC.VAR_WINDOW: "w1", RC.VAR_BLOCK: f"block:{name}"}

    def publish(self, *rows, pid=None, age=0.0):
        """What another kitty writes: a real process called kitty, so that it counts as alive."""
        import kittymux_agentsnap as snap
        specs = [{"window_id": w, "agent": "claude", "state": state, "cwd": "/code/web", "tab_title": f"Task {w}"} | more for w, state, more in rows]
        with mock.patch.object(snap, "_alive", return_value=True):
            snap.publish(str(self.dir / "state"), pid or self.kitty(), specs, time.time() - age)

    def kitty(self):
        if not hasattr(self, "other"):
            exe = self.dir / "bin/kitty"
            exe.symlink_to("/usr/bin/sleep")
            self.other = subprocess.Popen([str(exe), "60"])
            self.addCleanup(lambda: (self.other.kill(), self.other.wait()))
            self.until(lambda: Path(f"/proc/{self.other.pid}/comm").read_text().strip() == "kitty")
        return self.other.pid

    def test_names_match_the_rex_client(self):
        self.assertEqual((W.REX_WINDOW, W.REX_SERVER, W.REX_BLOCK), (RC.VAR_WINDOW, RC.VAR_SERVER, RC.VAR_BLOCK))

    def test_an_agent_on_another_computer_does_not_count(self):
        self.assertEqual(self.count({}, self.pane("ssh://studio", "a"), self.pane("unix:///run/user/1/rex.sock", "b")), 2)

    def test_a_forwarded_socket_is_the_computer_rex_says_it_is(self):
        self.assertEqual(self.count(self.pane("/tmp/studio.sock"), hosts=(host("h1", endpoint="unix:///tmp/studio.sock"),)), 0)

    def test_a_waiting_neighbour_does_not_hide_one_that_works(self):
        """The picture shows the most urgent state of a window. Work is counted from its terminals."""
        self.assertEqual(self.count(hosts=(host("local", block("a1", "waiting"), block("a2", "working"), block("a3", "working", "waiting"), block("b", "done")),)), 2)

    def test_the_real_model_counts_terminals(self):
        import kittymux_rex as R
        from copy import deepcopy
        from tests.test_rex import BLOCK, SESSION as SID, VIEW
        model, other = R.Model("unix:///x"), BLOCK[:-1] + ("e" if BLOCK[-1] != "e" else "f")
        seen = deepcopy(VIEW)
        seen["windows"] = seen["windows"][:1]
        seen["windows"][0]["layers"][0]["blocks"] = [{"block_id": b, "creator_name": R._TERMINAL, "host_id": "me"} for b in (BLOCK, other)]
        model.set_view(SID, seen)
        for b, state in ((BLOCK, "blocked"), (other, "working")):
            model.set_records(SID, b, [{"id": "1", "state": state, "app": "claude"}])
        here = R.Host("local", "laptop", model.sessions(), machine="me")
        self.assertEqual(here.sessions[0].rows[0].state, "waiting")
        self.assertEqual(self.count(hosts=(here,)), 1)
        self.assertEqual(self.count(hosts=(R.Host("local", "laptop", model.sessions(), machine="another"),)), 0)

    def test_one_terminal_in_a_pane_in_two_kitties_and_in_rex_is_one_agent(self):
        self.publish((3, "working", {"block": "block:a"}), (4, "working", {"block": "block:z"}))
        self.assertEqual(self.count(self.pane("unix:///run/x", "a"), hosts=(host("local", block("a", "working")),)), 2)

    def test_where_a_terminal_runs_is_what_the_terminal_says(self):
        """A server can run one on any of its hosts, and another computer's server can run one here."""
        hosts = (host("local", block("a", "working", machine="far"), block("b", "working", machine="me"), machine="me"),
                 host("h1", block("c", "working", machine="far"), block("d", "working", machine="me"), machine="far"))
        self.assertEqual(self.count(hosts=hosts), 2)
        self.assertEqual(self.count(self.pane("unix:///run/x", "a"), self.pane("ssh://h1", "d"), hosts=hosts), 2)
        self.assertEqual(W.blocks_of(hosts)["block:a"][1], "h1")

    def test_agents_of_every_kitty_count_while_it_is_alive_and_scanning(self):
        self.publish((3, "working", {}), (4, "waiting", {}), (5, "working", {"machine": "studio"}))
        self.assertEqual(self.count({}), 2)
        self.publish((3, "working", {}), age=60.0)
        self.assertEqual(self.count({}), 1, "a kitty that says nothing any more")
        self.publish((3, "working", {}))
        self.assertEqual(self.count({}), 2)
        self.other.kill()
        self.other.wait()
        self.assertEqual(self.count({}), 1, "a kitty that is gone")

    def test_the_line_and_the_hold_are_for_the_whole_computer(self):
        boss = self.boss(0)
        for now in (100.0, 106.0):
            self.publish((3, "working", {}), (4, "working", {}))
            A.tick(boss, {}, now)
        self.until(lambda: A.tick(boss, {}, 106.5) or A.lines())
        self.assertEqual(A.lines()[0].text, "Awake until 2 finish")

    def test_a_click_in_one_kitty_lets_go_in_all_of_them(self):
        """The other kitty is this process with its memory of the hold put back: it must read what the first one wrote."""
        boss = self.awake(1)
        mine = dict(vars(A._RT))
        with mock.patch.object(S, "refresh_bar"):
            A.press(boss, A.LET_GO)
        vars(A._RT).update(mine)
        self.scan(boss, 107.0)
        self.assertEqual((H._RT.proc, A.lines()), (None, ()))
        vars(A._RT).update(since=None, seen=None)                        # a kitty that has only just started knows nothing yet
        A.tick(self.boss(0), {}, 108.0)
        self.assertTrue(self.let_go.exists())

    def test_it_stays_let_go_while_anything_works_also_what_started_since(self):
        """One agent hands over to the next, here and in another kitty, and its pane is gone. Only when none works is it over."""
        boss = self.awake(1)
        with mock.patch.object(S, "refresh_bar"):
            A.press(boss, A.LET_GO)
        both = self.boss(2)
        self.scan(both, 110.0)
        alone = NS(all_windows=both.all_windows[1:], os_window_map=both.os_window_map)
        for now in range(111, 160, 3):
            self.scan(alone, now)
        for now in range(160, 220, 3):
            self.publish((3, "working", {}))
            self.scan(self.boss(0), now)
        self.assertEqual((len(self.asked()), A.lines(), self.let_go.exists()), (1, (), True))
        self.publish((3, "done", {}))
        self.scan(self.boss(0), 221.0)
        self.scan(self.boss(0), 221.0 + A.LINGER_S)
        self.assertFalse(self.let_go.exists())
        self.awake(1, 300.0)
        self.assertEqual(len(self.asked()), 2)

    def test_letting_go_is_not_switching_the_setting_off(self):
        """The setting as people turn it on, a file in the state folder: what a click writes must not be one of its files."""
        kittymux_switches.set_switch(str(self.dir / "state"), "awake", True)
        with mock.patch.dict(os.environ):
            del os.environ["KITTYMUX_AWAKE"]
            boss = self.awake(1)
            with mock.patch.object(S, "refresh_bar"):
                A.press(boss, A.LET_GO)
            self.assertTrue(kittymux_switches.enabled("awake"))
            self.scan(self.boss(0), 200.0)                              # everyone stopped once
            self.scan(self.boss(0), 230.0)
            self.assertFalse(self.let_go.exists())
            self.awake(1, 300.0)
            self.assertEqual(A.lines()[0].text, "Awake until 1 finishes")

    def test_a_click_from_kitties_that_are_gone_means_nothing(self):
        (self.dir / "state").mkdir(exist_ok=True)
        self.let_go.touch()
        self.scan(self.boss(0), 50.0)
        self.scan(self.boss(0), 50.0 + A.LINGER_S)
        self.awake(1)
        self.assertEqual(A.lines()[0].text, "Awake until 1 finishes")

    def test_rex_is_read_without_the_picture_while_it_is_needed(self):
        closed = []
        pid = self.agent().pid
        feed = NS(block_rows=True, hosts=lambda: (host("local", block("a", "working", pid=pid)),), close=lambda: closed.append(1))
        (self.dir / "bin/rex").symlink_to("/bin/false")
        with mock.patch.dict(os.environ, {"KITTYMUX_REX": "1"}), mock.patch("kittymux_rex.Feed", return_value=feed), mock.patch.object(PX._S, "windows", {}):
            A.tick(self.boss(0), {}, 100.0)
            self.assertEqual(len(A._RT.at_work), 1)
            self.assertEqual((PX.changed_rex_windows(), closed), ((), []))
            os.environ["KITTYMUX_AWAKE"] = "0"
            A.tick(self.boss(0), {}, 101.0)
            PX.changed_rex_windows()
            self.assertEqual(closed, [1])

    def test_a_run_is_one_process(self):
        one, two = self.agent(), self.agent()
        run = W.run_of(one.pid)
        self.assertEqual(run, W.run_of(one.pid))
        self.assertNotEqual(run.partition(".")[2], "")
        self.assertNotEqual(run, W.run_of(two.pid))
        self.assertTrue(W.alive(run))
        self.assertFalse(W.alive(f"{one.pid}.1"), "its number, given to a later process")
        one.kill()
        os.waitid(os.P_PID, one.pid, os.WEXITED | os.WNOWAIT)              # ended, and nobody has asked about it yet
        self.assertFalse(W.alive(run))
        for nothing in (0, -1, None, "x", ""):
            self.assertEqual(W.run_of(nothing), "")
        self.assertFalse(W.alive(""))

    def test_the_scan_says_which_process_the_agent_is(self):
        """A pane's agent leads its terminal. A shell there, or a program that shows a Rex terminal, is not one."""
        import pty
        for argv, found in ((["claude", "300"], True), (["rex", "attach", "300"], False), (["sleep", "300"], False)):
            with self.subTest(argv):
                pid, fd = pty.fork()
                if not pid:
                    os.execv("/usr/bin/python3", [argv[0], "-c", "import time; time.sleep(300)", *argv[1:]])
                try:
                    w = NS(id=1, child=NS(child_fd=fd), user_vars={})
                    self.until(lambda: Path(f"/proc/{pid}/cmdline").read_bytes().startswith(argv[0].encode()))
                    S.agent_of(w)
                    self.assertEqual(W.pane_run(w), W.run_of(pid) if found else "")
                finally:
                    os.kill(pid, signal.SIGKILL)
                    os.waitpid(pid, 0)
                    os.close(fd)

    def test_a_report_of_a_program_that_has_ended_says_nothing(self):
        """Rex keeps the last word of each program. `records`: (state, program, process)."""
        old, new, gone = self.agent(), self.agent(), self.agent()
        gone.kill()
        gone.wait()
        for name, records, state, app, run in (
                ("ended while it worked", [("working", "claude", gone.pid)], "", "", ""),
                ("the next one works", [("done", "claude", gone.pid), ("working", "codex", new.pid)], "working", "codex", W.run_of(new.pid)),
                ("the next one waits", [("working", "claude", gone.pid), ("waiting", "codex", new.pid)], "waiting", "codex", W.run_of(new.pid)),
                ("one started by another", [("working", "codex", new.pid), ("working", "claude", old.pid)], "working", None, None),
                ("Rex does not say which", [("working", "claude", 0)], "working", "claude", ""),
                ("idle", [("", "claude", old.pid)], "", "", "")):
            with self.subTest(name):
                got = W.of_block(NS(id="block:a", title="", folder="", records=tuple(records), machine=""), "")
                self.assertEqual(got.state, state)
                if app is not None:
                    self.assertEqual((got.agent, got.run), (app, run))
        far = W.of_block(NS(id="block:a", title="", folder="", records=(("working", "claude", gone.pid),), machine=""), "studio")
        self.assertEqual((far.state, far.run), ("working", ""), "a number on another computer means nothing here")


class Power(Fake):
    def test_mains_battery_and_desktop(self):
        root = str(self.dir / "power")
        self.assertTrue(A.plugged_in(root))
        self.power("0")
        self.assertFalse(A.plugged_in(root))
        self.power("0", scope="Device")                   # a mouse: this is a desktop
        self.assertTrue(A.plugged_in(root))
        self.assertTrue(A.plugged_in(str(self.dir / "none")))

    def test_a_battery_without_a_charger_entry_is_read_from_its_state(self):
        root = self.dir / "power"
        for f in (root / "AC").iterdir():
            f.unlink()
        (root / "AC").rmdir()
        self.assertFalse(A.plugged_in(str(root)))
        (root / "BAT0/status").write_text("Charging\n")
        self.assertTrue(A.plugged_in(str(root)))


class Click(unittest.TestCase):
    def test_a_line_is_pressed_only_when_the_release_is_on_it_too(self):
        import kittymux_barsize as BS
        from kittymux_groups import Row  # noqa: F401  (the bar's own modules load without kitty)
        foot = NS(kind="foot", y0=100, y1=130, project=A.LET_GO, tab_id=0, x0=0, x1=0)
        tab = NS(kind="tab", y0=0, y1=100, project="", tab_id=4, x0=0, x1=0)
        fast = NS(GLFW_PRESS=1, GLFW_RELEASE=0, get_boss=lambda: "boss", get_options=lambda: NS(custom_shaders=""))
        with (mock.patch.dict(sys.modules, {"kitty.fast_data_types": fast}), mock.patch.object(BS, "_in_divider", return_value=False),
              mock.patch.object(PX._S, "windows", {1: dict(right=200, hits=(tab, foot), sig=((), None, 200, 130, 1))}),
              mock.patch.object(A, "press") as press):
            tm = NS(os_window_id=1)
            self.assertTrue(BS._pxbar_click(tm, 20, 110, 1))
            self.assertTrue(BS._pxbar_click(tm, 20, 50, 0))
            press.assert_not_called()
            BS._pxbar_click(tm, 20, 110, 1)
            BS._pxbar_click(tm, 20, 120, 0)
            press.assert_called_once_with("boss", A.LET_GO)


if __name__ == "__main__":
    unittest.main()
