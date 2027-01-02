"""The link to a machine behind ssh, without a network: a stand-in for ssh writes down how it was called. tests/probe_rexssh.py has the
real thing."""
import json
import os
import socket
import sys
import tempfile
import time
import unittest
from pathlib import Path
from unittest import mock

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "python"))

import kittymux_groups as G                            # noqa: E402
import kittymux_inbox as inbox                         # noqa: E402
import kittymux_palette as P                           # noqa: E402
import kittymux_rex as R                               # noqa: E402
import kittymux_rexattach as RA                        # noqa: E402
import kittymux_rexlink as link                        # noqa: E402
import kittymux_rexssh as S                            # noqa: E402

HOST = "ssh://studio"
STUDIO = "host:0a1b2c3d-0000-4000-8000-000000000002"


class Case(unittest.TestCase):
    def setUp(self):
        top = tempfile.TemporaryDirectory()
        self.addCleanup(top.cleanup)
        self.top = Path(top.name)
        for name in ("run", "config", "bin"):
            (self.top / name).mkdir(mode=0o700)
        env = mock.patch.dict(os.environ, XDG_RUNTIME_DIR=str(self.top / "run"), XDG_CONFIG_HOME=str(self.top / "config"),
                              PATH=f"{self.top / 'bin'}:{os.environ['PATH']}")
        env.start()
        self.addCleanup(env.stop)

    def ssh(self, says="", rc=255):
        """Instead of the real one. Its words and its arguments, one line each."""
        fake = self.top / "bin/ssh"
        fake.write_text(f'#!/bin/sh\nprintf "%s\\n" "$@" >>"{self.top}/args"\necho "{says}" >&2\nexit {rc}\n')
        fake.chmod(0o755)

    def args(self):
        path = self.top / "args"
        return path.read_text().splitlines() if path.exists() else []

    def note(self, *found):
        S._private_folder(HOST)
        S._write(S._file(HOST, "json"), S.Link(*found))


class AddressTests(Case):
    def test_only_a_plain_ssh_address(self):
        for good in (HOST, "ssh://me@studio", "ssh://studio:2222", "ssh://studio.example.net/"):
            self.assertTrue(S.is_address(good), good)
        for bad in ("studio", "ssh://", "ssh://-oProxyCommand=x", "ssh://a b", "ssh://studio/$(x)", "ssh://studio\n", "https://studio", None):
            self.assertFalse(S.is_address(bad), bad)
        with self.assertRaises(ValueError):
            S.socket_path("ssh://-oProxyCommand=x")

    def test_commands_go_through_the_link_and_other_addresses_stay(self):
        self.assertEqual(S.reach(HOST), "unix://" + S.socket_path(HOST))
        self.assertEqual(S.reach("/run/demo.sock"), "/run/demo.sock")
        self.assertNotIn("studio", S.socket_path(HOST))
        self.assertEqual(RA.Endpoint.parse(HOST), RA.Endpoint(path=S.socket_path(HOST), link=HOST))
        self.assertFalse(RA.Endpoint.parse(HOST).near)


class SshTests(Case):
    def test_ssh_is_called_with_the_persons_own_rules(self):
        self.ssh(rc=0)
        for ask in (False, True):
            self.assertTrue(S.sign_on(HOST, ask))
            said = self.args()
            (self.top / "args").unlink()
            self.assertEqual("-oBatchMode=yes" in said, not ask)
            self.assertEqual(said[-2:], ["--", HOST])
            self.assertIn("-oControlPath=" + S._file(HOST, "ssh"), said)
            self.assertFalse([a for a in said if "hostkey" in a.lower() or "knownhosts" in a.lower() or a == "-F"])

    def test_what_ssh_said_becomes_one_state(self):
        for said, state, act in (("Host key verification failed.", link.REFUSED, "Answer"),
                                 ("WARNING: REMOTE HOST IDENTIFICATION HAS CHANGED!\nHost key verification failed.", link.REFUSED, "Answer"),
                                 ("me@studio: Permission denied (publickey).", link.REFUSED, "Answer"),
                                 ("machine studio is suspended; a background token does not wake it", link.ASLEEP, "Wake"),
                                 ("connect to host studio port 22: Connection refused", link.REFUSED, ""),
                                 ("connect to host studio port 22: No route to host", link.LOST, ""), ("", link.LOST, "")):
            found = S.explain(said, HOST)
            self.assertEqual((found.state, found.act), (state, act), said)
            self.assertTrue(found.why.isascii() and found.why.startswith(("studio", "Cannot reach studio")), found.why)
        self.assertEqual(S.unanswered("sh: rex: command not found", HOST).why, "Rex is not installed on studio.")
        self.assertEqual(S.unanswered("", HOST).why, "Rex is not running on studio.")

    def test_a_refused_login_is_not_tried_again_without_the_person(self):
        self.ssh("me@studio: Permission denied (publickey).")
        for _ in range(3):
            with self.assertRaises(S.Unlinked) as caught:
                S.open_link(HOST)
            self.assertEqual(caught.exception.found.act, "Answer")
        self.assertEqual(self.args().count("-oControlMaster=yes"), 1)

    def test_a_machine_that_rests_is_not_woken_by_a_look(self):
        self.ssh(rc=0)
        self.note(link.RESTING, 5.0, "studio rests.")
        with self.assertRaises(S.Unlinked) as caught:
            S.open_link(HOST)
        self.assertEqual((caught.exception.found.state, self.args()), (link.RESTING, []))

    def test_the_first_command_comes_first_and_stops_everything(self):
        self.ssh(rc=0)
        S.configure(HOST, before=["false"])
        with self.assertRaises(S.Unlinked):
            S.sign_on(HOST)
        self.assertEqual(self.args(), [])


class StateTests(Case):
    def test_states(self):
        self.assertEqual(S.state(HOST).state, link.LET_GO)
        self.note(link.ASLEEP, 7.0, "studio is asleep.", "Wake")
        self.assertEqual(S.state(HOST), S.Link(link.ASLEEP, 7.0, "studio is asleep.", "Wake"))
        self.note(link.LINKED, 9.0, "")                 # nobody holds the lock: whoever kept it was killed
        self.assertEqual((S.state(HOST).state, S.state(HOST).heard), (link.LOST, 9.0))

    def test_letting_go_of_nothing(self):
        self.ssh()
        S._private_folder(HOST)
        S.let_go(HOST, link.RESTING, "studio rests.")
        self.assertEqual(S.state(HOST), S.Link(link.RESTING, None, "studio rests."))
        self.assertEqual(self.args(), [])

    def test_a_folder_others_can_enter_is_refused(self):
        (self.top / "run/kirx-rex").mkdir(mode=0o755)
        os.chmod(self.top / "run/kirx-rex", 0o755)
        with self.assertRaises(S.Unlinked):
            S.open_link(HOST)


class SettingsTests(Case):
    def test_round_trip_and_forget(self):
        S.configure(HOST, options={"User": "me"}, wake=["true"])
        S.configure("ssh://other", before=["true"])
        self.assertEqual(S.settings(HOST), {"options": {"User": "me"}, "wake": ["true"]})
        self.assertEqual(os.stat(S.settings_file()).st_mode & 0o777, 0o600)
        S.configure(HOST)
        self.assertEqual((S.settings(HOST), S.settings("ssh://other")), ({}, {"before": ["true"]}))

    def test_the_host_key_check_cannot_be_switched_off(self):
        for key in ("StrictHostKeyChecking", "stricthostkeychecking", "UserKnownHostsFile", "GlobalKnownHostsFile", "KnownHostsCommand", "LocalCommand"):
            with self.assertRaises(ValueError):
                S.configure(HOST, options={key: "no"})
            path = Path(S.settings_file())
            path.parent.mkdir(exist_ok=True)
            path.write_text(json.dumps({HOST: {"options": {key: "no"}}}))
            with self.assertRaises(S.Unlinked):
                S.settings(HOST)
            path.unlink()
        with self.assertRaises(ValueError):             # a second option in the value of the first
            S.configure(HOST, options={"IdentityFile": 'x"\nStrictHostKeyChecking no'})

    def test_a_file_others_can_change_runs_nothing(self):
        S.configure(HOST, before=["true"])
        os.chmod(S.settings_file(), 0o666)
        with self.assertRaises(S.Unlinked):
            S.settings(HOST)


class SharedLineTests(Case):
    def test_requests_go_out_together_and_need_no_attach(self):
        ours, theirs = socket.socketpair()
        with ours, theirs:
            control = RA.RexControl.__new__(RA.RexControl)
            control.ws = S.Line.__new__(S.Line)
            control.ws.sock, control.ws.data = ours, b""
            control.shared, control.request_id, control.sent, control.answers, control.on_event = True, 0, {}, {}, None
            RA.attach_to(control, "session:a", ("one", {}), ("two", {}))
            asked = [json.loads(line) for line in theirs.recv(4096).splitlines()]
            self.assertEqual([a["method"] for a in asked], ["one", "two"])
            for a in reversed(asked):                   # answers come in any order
                theirs.sendall(json.dumps({"type": "response", "id": a["id"], "payload": {"is": a["method"]}}).encode() + b"\n")
            self.assertEqual([control.call(m, {})["is"] for m in ("one", "two")], ["one", "two"])
            theirs.setblocking(False)
            with self.assertRaises(BlockingIOError):
                theirs.recv(1)


class LookTests(Case):
    def test_a_machine_that_is_not_linked_offers_to_connect(self):
        host = R.Host(STUDIO, "studio", offline=True, far="studio is asleep.")
        row, = P.from_rex((host,))
        self.assertEqual((row["title"], row["detail"]), ("Connect", "is asleep."))
        self.assertEqual(P.validate_action(row["action"]), {"op": "rex-connect", "host": STUDIO})
        self.assertIsNone(P.validate_action({"op": "rex-connect", "host": "local"}))

    def test_far_away_is_said_once(self):
        rows = (R.Window("w", "Editor", "", (), ""),)
        host = R.Host(STUDIO, "studio", tuple(R.Session(f"s{i}", f"otter {i}", 1, 1, rows=rows) for i in range(2)), lag=.44)
        self.assertEqual([g.heading for g in G.rex_groups((host,))], ["otter 0 · studio · far away, 0.4 s", "otter 1 · studio"])
        self.assertIn("far away, 0.4 s", P.from_rex((host,))[0]["section"])

    def test_an_event_from_there_opens_its_session(self):
        event = inbox.make_event("question", "claude", "block:a", "agent", time.time(), tab="lab · studio")
        self.assertEqual(inbox.action(dict(event, rex={"server": HOST, "session": "session:a"}))["op"], "rex-event")
        self.assertEqual(inbox.action(dict(event, pid=1, w=2))["op"], "jump")


if __name__ == "__main__":
    unittest.main()
