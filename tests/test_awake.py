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

GRANTS = '#!/bin/sh\necho "$$ $*" >> "$FAKE_LOG"\nwhile [ "${1#--}" != "$1" ]; do shift; done\n"$@"\nend=$?\necho "$$ gone" >> "$FAKE_LOG"\nexit $end\n'
REFUSES = '#!/bin/sh\necho "$$ $*" >> "$FAKE_LOG"\nexit 1\n'


class Fake(unittest.TestCase):
    """A private PATH with a stand-in systemd-inhibit, a state folder and a power supply."""

    def setUp(self):
        t = tempfile.TemporaryDirectory()
        self.addCleanup(t.cleanup)
        self.dir = Path(t.name)
        (self.dir / "bin").mkdir()
        self.log = self.dir / "log"
        self.enterContext(mock.patch.dict(os.environ, {
            "PATH": f"{self.dir}/bin:/usr/bin:/bin", "FAKE_LOG": str(self.log), "KITTYMUX_STATE": str(self.dir / "state"),
            "KITTYMUX_POWER_SUPPLY": str(self.dir / "power"), "KITTYMUX_AWAKE": "1",
            "KITTYMUX_INPUT": str(self.dir / "no-lid")}))
        self.install(GRANTS)
        self.power("1")
        self.forget()
        self.addCleanup(self.forget)

    def forget(self):
        H.release()
        H._RT.failed = 0.0
        L._RT.lid = None
        vars(A._RT).update(since=None, off=False, power=(0.0, False), lines=())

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

    def boss(self, n, **uv):
        return NS(all_windows=[NS(id=i, user_vars=uv) for i in range(1, n + 1)], os_window_map={1: NS(os_window_id=1)})

    def scan(self, boss, now, state="working"):
        return A.tick(boss, {str(w.id): {"state": state} for w in boss.all_windows}, now)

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
        A.tick(boss, {"1": {"state": "working"}, "2": {"state": "done"}}, 107.0)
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
        A.tick(boss, {"1": {"state": "working"}, "2": {"state": "done"}}, 120.0)
        self.assertEqual(len(self.asked()), 1)
        self.scan(boss, 130.0, "done")
        self.scan(boss, 131.0)
        self.scan(boss, 137.0)
        self.until(lambda: len(self.asked()) == 2)

    def test_a_bug_lets_go_and_never_reaches_the_scan(self):
        boss = self.awake()
        with mock.patch.object(A, "working_here", side_effect=RuntimeError):
            self.assertTrue(self.scan(boss, 110.0))
        self.assertEqual((H._RT.proc, A.lines()), (None, ()))

    def test_the_same_line_redraws_nothing(self):
        boss = self.awake()
        self.assertEqual(self.scan(boss, 107.0), {})


class Here(unittest.TestCase):
    """Only what runs on this computer stops when it sleeps."""

    def count(self, *windows, hosts=()):
        wins = [NS(id=i, user_vars=uv) for i, uv in enumerate(windows)]
        return A.working_here(NS(all_windows=wins), {str(w.id): {"state": "working"} for w in wins}, hosts)

    def test_names_match_the_rex_client(self):
        self.assertEqual((A.REX_WINDOW, A.REX_SERVER), (RC.VAR_WINDOW, RC.VAR_SERVER))

    def test_an_agent_on_another_computer_does_not_count(self):
        far = {RC.VAR_SERVER: "ssh://studio", RC.VAR_WINDOW: "w1"}
        near = {RC.VAR_SERVER: "unix:///run/user/1/rex.sock", RC.VAR_WINDOW: "w2"}
        self.assertEqual(self.count({}, far, near), 2)

    def test_a_forwarded_socket_is_the_computer_rex_says_it_is(self):
        hosts = (NS(id="h1", endpoint="unix:///tmp/studio.sock", offline=False, sessions=()),)
        self.assertEqual(self.count({RC.VAR_SERVER: "/tmp/studio.sock"}, hosts=hosts), 0)

    def test_a_local_rex_tab_nobody_has_open_counts_once(self):
        rows = [NS(id="w1", state="working"), NS(id="w2", state="working"), NS(id="w3", state="waiting")]
        here, far = (NS(id=i, endpoint="", offline=False, sessions=(NS(rows=rows),)) for i in ("local", "h1"))
        self.assertEqual(self.count({RC.VAR_WINDOW: "w1"}, hosts=(here, far)), 2)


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
