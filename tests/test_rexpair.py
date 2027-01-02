"""A machine that Rex is paired with, without a network: a stand-in for `rex` writes down how it was called. tests/probe_rexconnect.py has
a real one."""
import json
import os
import unittest
from unittest import mock

from test_rexssh import HOST, K, R, S, STUDIO, Case, link
import kittymux_rexattach as RA
import kittymux_rexhost as H
import kittymux_rexpair as pair
import kittymux_ports as ports

OTHER = "host:0a1b2c3d-0000-4000-8000-000000000003"
SESSION = "session:0a1b2c3d-0000-4000-8000-000000000001"
PAIRING = R.PAIR + "f0" * 16
PAIRED = "paired://0a1b2c3d-0000-4000-8000-000000000002/The%20Studio"


class Paired(Case):
    def rex(self, *hosts, answers=None, error=""):
        """`hosts`: (id, label, endpoints). `answers`: {method: what the server there says}."""
        listed = {"hosts": [{"host": {"id": i, "label": label, "endpoints": list(ends)}} for i, label, ends in hosts]}
        (self.top / "answers").write_text(json.dumps({"hosts": listed, "error": error, **(answers or {})}))
        fake = self.top / "bin/rex"
        fake.write_text(f"""#!/usr/bin/env python3
import json, os, sys, shutil, subprocess
args, says = sys.argv[1:], json.load(open({str(self.top / "answers")!r}))
open({str(self.top / "calls")!r}, "a").write(json.dumps([args, subprocess.run(["ssh"]).returncode]) + "\\n")
if "hosts" in args:
    print(json.dumps(says["hosts"]))
elif says["error"]:
    sys.exit("Error: " + says["error"])
else:
    print(json.dumps(says[args[args.index("call") + 1]]))
""")
        fake.chmod(0o755)
        self.ssh("", 0)

    def calls(self):
        path = self.top / "calls"
        return [json.loads(line) for line in path.read_text().splitlines()] if path.exists() else []

    def test_a_paired_machine_is_listed_first_by_its_id_and_name_and_never_by_its_pairing(self):
        self.rex((STUDIO, "The Studio", [HOST, PAIRING]), (OTHER, "box", [PAIRING]))
        hosts = R.Client.discover().hosts()
        self.assertEqual(hosts, [(STUDIO, "The Studio", (PAIRED, HOST)), (OTHER, "box", (S.paired_address(OTHER, "box"),))])
        self.assertNotIn(PAIRING[7:], repr(hosts))
        with mock.patch.object(R, "_local_available", return_value=True):
            self.assertEqual(H.address(STUDIO), PAIRED)
            with mock.patch.object(S, "linked", lambda host: host == HOST):
                self.assertEqual(H.address(STUDIO), HOST)        # panes are there already: one link
        self.assertEqual(self.args(), [""] * len(self.calls()))  # only the stand-in's own try

    def test_the_list_of_another_server_gives_no_names_to_rex(self):
        self.rex((STUDIO, "The Studio", [PAIRING]), answers={"hosts.list": {"hosts": [{"id": STUDIO, "label": "The Studio", "endpoints": [PAIRING]}]}})
        self.assertEqual(R.Client("rex", "unix:///another/server.sock").hosts(), [])

    def test_its_address(self):
        self.assertTrue(S.is_address(PAIRED))
        self.assertEqual((S.paired(PAIRED), S.paired(HOST)), (STUDIO, ""))
        self.assertEqual(S.name(PAIRED), "The Studio")
        self.assertEqual(S.name(S.paired_address(STUDIO, "Büro 🐙")), "Buro")
        self.assertEqual(S.name(S.paired_address(STUDIO, "工作室")), "That machine")
        self.assertEqual(S.socket_path(PAIRED), S.socket_path(S.paired_address(STUDIO, "renamed")))
        self.assertEqual(S.reach(PAIRED), "unix://" + S.socket_path(PAIRED))
        self.assertEqual(ports.machine(RA.Endpoint.parse(PAIRED)), "The Studio")
        for bad in (PAIRING, "paired://x/y", PAIRED + "\n", PAIRED.replace("%20", " "), "paired://0a1b2c3d-0000-4000-8000-000000000002/"):
            self.assertFalse(S.is_address(bad), bad)

    def test_rex_gets_the_name_and_cannot_fall_back_to_ssh(self):
        self.rex((STUDIO, "The Studio", [PAIRING, HOST]), answers={"server.status": {"listeners": [{"endpoint": "unix:///run/there.sock"}]}})
        self.assertEqual(pair.server_socket(PAIRED, pair.label(PAIRED)), "/run/there.sock")
        args, ssh = self.calls()[-1]
        self.assertIn("--server=The Studio", args)
        self.assertEqual(ssh, 1)                                 # its `ssh` failed. The person's was not reached
        self.assertNotIn(PAIRING[7:], json.dumps(self.calls()))

    def test_a_name_that_means_something_else_to_rex_is_refused(self):
        for hosts, says in (([(STUDIO, "box:22", [PAIRING])], "Rename it in Rex."),
                            ([(STUDIO, "/run/x", [PAIRING])], "Rename it in Rex."),
                            ([(STUDIO, "Box", [PAIRING]), (OTHER, "box", [HOST])], "Two machines are called The Studio."),
                            ([(OTHER, "box", [PAIRING])], "is not in your Rex hosts any more.")):
            self.rex(*hosts)
            with self.assertRaises(S.Unlinked) as err:
                pair.label(PAIRED)
            self.assertIn(says, str(err.exception))

    def test_what_rex_says_is_not_repeated(self):
        for error, says in ((f'host "x" could not be reached:\n  {PAIRING}: this device hasn\'t paired with this server', "is not paired with The Studio any more"),
                            (f"  {PAIRING}: no route", "Cannot reach The Studio.")):
            self.rex((STUDIO, "The Studio", [PAIRING]), error=error)
            with self.assertRaises(S.Unlinked) as err:
                pair.connect(PAIRED)
            self.assertIn(says, str(err.exception))
            self.assertNotIn(PAIRING[7:], repr(err.exception) + repr(err.exception.found))

    def test_ssh_is_the_second_way_and_only_where_there_is_one(self):
        self.rex((STUDIO, "The Studio", [PAIRING, HOST]), error="no route")
        with mock.patch.object(K, "behind_ssh", return_value="ssh") as ssh:
            self.assertEqual(K.connect(PAIRED), "ssh")
            self.assertEqual(S.master(PAIRED)[-1], HOST)
            self.assertNotIn(HOST, S.inside(PAIRED, "-O", "exit"))
            ssh.side_effect = S.Unlinked(S.Link(link.REFUSED, None, "the login", "Answer"))
            self.assertRaisesRegex(S.Unlinked, "the login", K.connect, PAIRED)
            ssh.side_effect = S.Unlinked(S.Link(link.LOST, None, "no ssh"))
            self.assertRaisesRegex(S.Unlinked, "Cannot reach", K.connect, PAIRED)
            self.rex((STUDIO, "The Studio", [PAIRING]), error="no route")
            ssh.reset_mock()
            self.assertRaisesRegex(S.Unlinked, "Cannot reach", K.connect, PAIRED)
            ssh.assert_not_called()

    def test_while_the_pairing_answers_ssh_is_never_tried(self):
        with mock.patch.object(pair, "connect", return_value="control"), mock.patch.object(K, "behind_ssh") as ssh:
            self.assertEqual(K.connect(PAIRED), "control")
            ssh.assert_not_called()

    def test_opening_lists_and_the_sidebar_dial_nothing(self):
        self.rex((STUDIO, "The Studio", [PAIRING, HOST]))
        with mock.patch.object(R, "_local_available", lambda at: not at), mock.patch.object(R.Client, "status") as status:
            follower = R.Follower(R.Client.discover(), STUDIO, "The Studio", lambda: None, (PAIRED, HOST))
            self.addCleanup(follower.close)
            import time
            time.sleep(.3)
            self.assertTrue(follower.host.offline)
            self.assertIsNone(R.Client.discover().for_host(STUDIO))
            status.assert_not_called()
        self.assertEqual({a[0][-2] for a in self.calls()}, {"hosts"})


if __name__ == "__main__":
    unittest.main()
