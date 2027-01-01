"""The lid check: when closing the lid would put this computer to sleep, who stops then, and that a computer without a lid never
hears about it. logind is a stand-in `busctl` on a private PATH; no test asks the real one or touches a real hold."""
import json
import os
from types import SimpleNamespace as NS
import unittest
from unittest import mock

from tests.test_awake import A, Fake, H, PX, S

import kittymux_lid as L


def answers(docked=False, lid="suspend", when_docked="ignore", on_mains="", blocked="sleep:idle"):
    return "".join(json.dumps({"type": "s", "data": x}) + "\n" for x in (docked, lid, when_docked, on_mains, blocked))


class Laptop(Fake):
    def setUp(self):
        super().setUp()
        os.environ["KITTYMUX_INPUT"] = str(self.dir / "input")
        del os.environ["KITTYMUX_AWAKE"]
        self.switch("1")
        self.logind(answers())

    def forget(self):
        super().forget()
        A._RT.lid = False
        if L._RT.proc is not None:
            L._RT.proc.kill()
            L._RT.proc.wait()
            L._RT.proc.stdout.close()
        vars(L._RT).update(lid=None, proc=None, asked=0.0, plugged=None, answer="")

    def switch(self, bits):
        for name, sw in (("input0", bits), ("input9", "140"), ("event3", "1")):       # 140: a headphone socket
            d = self.dir / "input" / name / "capabilities"
            d.mkdir(parents=True, exist_ok=True)
            (d / "sw").write_text(sw + "\n")

    def logind(self, text, code=0):
        (self.dir / "answer").write_text(text)
        p = self.dir / "bin/busctl"
        p.write_text(f'#!/bin/sh\necho "busctl $*" >> "$FAKE_LOG"\ncat "{self.dir}/answer"\nexit {code}\n')
        p.chmod(0o755)

    def asks(self):
        return [x for x in (self.log.read_text().splitlines() if self.log.exists() else []) if x.startswith("busctl")]

    def said(self, boss, now):
        """The lines once logind has answered."""
        for _ in range(2):
            if L._RT.proc is not None:
                self.until(lambda: L._RT.proc.poll() is not None)
            self.scan(boss, now)
        if L._RT.proc is not None:
            self.until(lambda: L._RT.proc.poll() is not None)
        self.scan(boss, now + 0.5)
        return [x.text for x in A.lines()]


class Line(Laptop):
    def test_it_is_there_only_when_this_laptop_would_sleep(self):
        for name, text, want in (
                ("on mains", answers(), True), ("hibernate", answers(lid="hibernate"), True), ("turned off", answers(lid="ignore"), False),
                ("lock only", answers(lid="lock"), False), ("outside display", answers(docked=True), False),
                ("sleeps when docked too", answers(docked=True, when_docked="suspend"), True), ("mains rule", answers(on_mains="ignore"), False),
                ("the desktop took it over", answers(blocked="handle-lid-switch:idle"), False), ("nonsense", "hello\n", False), ("no answer", "", False)):
            with self.subTest(name):
                self.forget()
                self.logind(text)
                self.assertEqual(self.said(self.boss(2), 100.0), ["2 stop if the lid closes"] if want else [])

    def test_the_mains_rule_does_not_count_on_battery(self):
        self.power("0")
        self.logind(answers(on_mains="ignore"))
        self.assertEqual(self.said(self.boss(1), 100.0), ["1 stops if the lid closes"])

    def test_a_desktop_never_hears_of_it(self):
        for name, change in (("no lid switch", lambda: self.switch("0")), ("a board that claims a lid", lambda: (self.dir / "power/BAT0/type").write_text("UPS\n"))):
            with self.subTest(name):
                self.forget()
                change()
                self.assertEqual(self.said(self.boss(2), 100.0), [])
                self.assertEqual(self.asks(), [])
                import kittymux_palette
                self.assertNotIn("Lid check", [x["title"] for x in kittymux_palette.actions()])
                self.assertEqual(L.ask_now(True), L.NO_LID)
                self.switch("1")

    def test_it_goes_with_the_last_agent_and_nobody_is_asked_while_none_works(self):
        boss = self.boss(1)
        self.assertEqual(self.said(boss, 100.0), ["1 stops if the lid closes"])
        self.assertTrue(self.scan(boss, 101.0, "waiting"))
        self.assertEqual(A.lines(), ())
        for now in range(110, 200, 10):
            self.scan(boss, now, "idle")
        self.assertEqual(len(self.asks()), 1)
        self.assertEqual(H._RT.proc, None, "a warning holds nothing")

    def test_a_display_that_is_unplugged_is_noticed_and_the_plug_at_once(self):
        boss = self.boss(1)
        self.logind(answers(docked=True))
        self.assertEqual(self.said(boss, 100.0), [])
        self.logind(answers())
        self.assertEqual(self.said(boss, 101.0), [])
        self.assertEqual(self.said(boss, 100.0 + L.EVERY_S), ["1 stops if the lid closes"])
        self.power("0")
        self.said(boss, 121.0)
        self.assertEqual(len(self.asks()), 3)

    def test_a_logind_that_hangs_is_given_up(self):
        p = self.dir / "bin/busctl"
        p.write_text("#!/bin/sh\nexec sleep 60\n")
        boss = self.boss(1)
        self.scan(boss, 100.0)
        proc = L._RT.proc
        self.scan(boss, 106.0)
        self.until(lambda: proc.poll() is not None)
        self.scan(boss, 107.0)
        self.assertEqual((L._RT.answer, A.lines()), (L.UNKNOWN, ()))

    def test_it_stands_beside_the_awake_line_and_a_click_opens_the_check(self):
        os.environ["KITTYMUX_AWAKE"] = "1"
        boss = self.boss(2)
        self.said(boss, 100.0)
        self.scan(boss, 106.0)
        self.until(lambda: self.scan(boss, 106.5) or len(A.lines()) == 2)
        self.assertEqual([(x.icon, x.text, x.action) for x in A.lines()],
                         [("cup", "Awake until 2 finish", A.LET_GO), ("laptop", "2 stop if the lid closes", A.LID)])
        boss.active_window, boss.run_kitten_with_metadata = object(), mock.Mock()
        A.press(boss, A.LID)
        self.assertEqual(boss.run_kitten_with_metadata.call_args.kwargs, {"args": ("lid",), "window": boss.active_window})


class StayOn(Laptop):
    def test_asked_for_it_holds_the_lid_for_these_agents_only(self):
        boss = self.boss(1)
        self.said(boss, 100.0)
        A.press(boss, A.LID_ON)
        self.until(lambda: self.scan(boss, 101.0) or [x.text for x in A.lines()] == ["On with the lid closed"])
        self.assertIn("--what=idle:handle-lid-switch", self.asked()[0])
        self.scan(boss, 102.0 + A.LINGER_S, "done")
        self.assertEqual((H._RT.proc, A.lines(), A._RT.lid), (None, (), False))
        self.said(boss, 120.0)
        self.scan(boss, 130.0)
        self.assertEqual(len(self.asked()), 1, "the next run was not asked about")

    def test_not_on_battery_and_a_click_ends_it(self):
        boss = self.boss(1)
        self.power("0")
        A.press(boss, A.LID_ON)
        self.assertEqual(self.said(boss, 100.0), ["On battery, may sleep", "1 stops if the lid closes"])
        self.assertEqual(self.asked(), [])
        self.power("1")
        self.until(lambda: self.scan(boss, 110.0) or "On with the lid closed" in [x.text for x in A.lines()])
        with mock.patch.object(S, "refresh_bar"):
            A.press(boss, A.LET_GO)
        self.assertEqual((H._RT.proc, A._RT.lid), (None, False))
        self.assertEqual(self.said(boss, 130.0), ["1 stops if the lid closes"])


def agent(w, state="working", pid=7, **more):
    return {"pid": pid, "w": w, "agent": "claude", "state": state, "tab": f"Task {w}", "cwd": "/code/web"} | more


class Check(Laptop):
    HERE = {"ours": False, "plugged": True, "away": {}, "programs": [], "rex": [], "lost": []}

    def rows(self, d):
        return [(x["group"], x["title"], x["detail"]) for x in L.items(d, str(self.dir)) if x["group"] != "This computer"]

    def test_who_stops_and_who_carries_on(self):
        here = self.HERE | {"away": {"3": "studio"}, "programs": ["vite", "vite", "postgres"], "lost": ["attic"],
                            "rex": [{"title": "Here", "folder": "api", "state": "working", "host": ""}, {"title": "There", "folder": "api", "state": "waiting", "host": "studio"}]}
        d = L.merge(here, [agent(1), agent(2, "waiting"), agent(3), agent(4, "idle"), agent(3, pid=8)], 7, L.SLEEPS)
        self.assertEqual(L.headline(d), "3 agents stop if you close the lid")
        self.assertEqual(self.rows(d), [
            ("Stop", "Task 1", "web"), ("Stop", "Task 3", "web"), ("Stop", "Here", "api"), ("Stop", "3 other programs", "vite, postgres"),
            ("On another computer", "Task 3", "web · studio"), ("On another computer", "There", "api · studio"), ("Cannot tell", "attic", "No link")])

    def test_the_title_is_the_whole_answer(self):
        one = [agent(1)]
        for lid, windows, programs, want in (
                (L.SLEEPS, one, [], "1 agent stops if you close the lid"), (L.SLEEPS, [], ["vite"], "1 program stops if you close the lid"),
                (L.SLEEPS, [], [], "Nothing here stops if you close the lid"), (L.STAYS, one, ["vite"], "Closing the lid stops nothing"),
                (L.NO_LID, one, [], "1 agent stops if this computer sleeps"), (L.UNKNOWN, one, [], "1 agent stops if this computer sleeps")):
            self.assertEqual(L.headline(L.merge(self.HERE | {"programs": programs}, windows, 7, lid)), want)

    def test_staying_on_is_offered_only_where_it_helps(self):
        offered = lambda here, lid, w=(agent(1),): [(x["title"], x["action"].get("do")) for x in L.items(L.merge(self.HERE | here, list(w), 7, lid), str(self.dir))  # noqa: E731
                                                    if x["group"] == "This computer"][1:]
        self.assertEqual(offered({}, L.SLEEPS), [("Stay on with the lid closed", "lid-on")])
        self.assertEqual(offered({"plugged": False}, L.SLEEPS), [("Stay on with the lid closed", None)])
        self.assertEqual(offered({"ours": True}, L.UNKNOWN), [("Sleep again when the lid closes", "let-go")])
        for lid, windows in ((L.STAYS, [agent(1)]), (L.NO_LID, [agent(1)]), (L.UNKNOWN, [agent(1)]), (L.SLEEPS, [])):
            self.assertEqual(offered({}, lid, windows), [])

    def test_what_this_kitty_runs(self):
        panes = {1: (["/usr/bin/zsh"], {}), 2: (["node", "/x/vite"], {}), 3: (["nvim", "secret.txt"], {}), 4: (["claude"], {}),
                 5: (["kirx"], {A.REX_SERVER: "ssh://studio", A.REX_WINDOW: "w5"}), 6: (["-bash"], {})}
        boss = NS(all_windows=[NS(id=i, user_vars=uv, child=cmd) for i, (cmd, uv) in panes.items()])
        rows = lambda *r: (NS(rows=[NS(id=i, title=i, folder="api", state=s) for i, s in r]),)          # noqa: E731
        feed = NS(hosts=lambda: (NS(id="local", label="", offline=False, endpoint="", sessions=rows(("a", "working"), ("b", "idle"))),
                                 NS(id="h1", label="studio", offline=False, endpoint="ssh://studio", sessions=rows(("w5", "working"), ("c", "waiting"))),
                                 NS(id="h2", label="attic", offline=True, endpoint="", sessions=())))
        with mock.patch("kittymux_cards.foreground", side_effect=lambda cmd: (cmd, "/")), mock.patch("kittymux_modal.modal_kind_of", return_value=None), \
                mock.patch.object(PX._S, "rex_feed", feed, create=True), mock.patch.dict(S._RT.verdicts, {"4": {"agent": "claude", "state": "working"}}, clear=True):
            got = L.look(boss, 1.0)
        self.assertEqual((got["programs"], got["away"], got["lost"]), (["node", "nvim"], {"5": "studio"}, ["attic"]))
        self.assertEqual([(r["title"], r["host"]) for r in got["rex"]], [("a", ""), ("c", "studio")])
        self.assertNotIn("secret", json.dumps(got))


if __name__ == "__main__":
    unittest.main()
