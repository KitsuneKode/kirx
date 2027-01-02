"""Who may say Allow: kittymux_requests.nobody."""
import os
import shutil
import sys
import tempfile
import unittest
from unittest import mock

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "python"))


class NobodyTests(unittest.TestCase):
    """Who runs this program (kittymux_requests.nobody), from a made-up /proc."""

    def setUp(self):
        self.proc = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.proc, True)

    def tree(self, *rows, front=None, kitty=None):
        """From kirx up: (command line, its terminal, its program). `kitty`: the row a card was told it belongs to."""
        import kittymux_requests as Q
        pids = [os.getpid(), *range(10 ** 7, 10 ** 7 + len(rows) - 1), 1]
        for (cmd, tty, exe), pid, parent in zip(rows, pids, pids[1:]):
            os.makedirs(f"{self.proc}/{pid}", exist_ok=True)
            with open(f"{self.proc}/{pid}/cmdline", "w") as f:
                f.write(cmd.replace(" ", "\0") + "\0")
            with open(f"{self.proc}/{pid}/stat", "w") as f:
                f.write(f"{pid} (a) b) S {parent} 5 5 {tty} {os.getpgrp() if front is None else front} 0")
            if os.path.lexists(f"{self.proc}/{pid}/exe"):
                os.unlink(f"{self.proc}/{pid}/exe")
            os.symlink(exe, f"{self.proc}/{pid}/exe")
        with mock.patch.object(Q, "PROC", self.proc), mock.patch.object(Q.os, "getppid", lambda: pids[1] if kitty is None else pids[kitty]):
            return Q.nobody()

    def test_only_a_person_at_a_panes_own_terminal(self):
        ME, SH, KITTY = ("python3 kittymux answer w1.2 allow", 5, "/usr/bin/python3"), ("zsh", 5, "/usr/bin/zsh"), ("kitty", 0, "/usr/bin/kitty")
        for rows in ((ME, SH, KITTY), (ME, KITTY), (ME, SH, ("bash", 5, "/bin/bash"), KITTY), (ME, ("kitty +kitten palette-kit.py", 5, "/usr/bin/kitty"), KITTY),
                     (ME, SH, KITTY, ("claude", 9, "/usr/bin/claude")), (ME, SH, ("kitty", 7, "/usr/bin/kitty (deleted)"))):
            self.assertEqual(self.tree(*rows), "", rows)
        for agent in ("claude", "node /usr/bin/codex", "devin", "mux-pty -- claude"):
            for rows in ((ME, SH, (agent, 5, "/usr/bin/node"), SH, KITTY), (ME, ("sh", 0, "/bin/sh"), (agent, 5, "/x"), KITTY)):
                self.assertIn("an agent started this", self.tree(*rows), rows)
        none = (ME[0], 0, ME[2])
        for rows in ((none, SH, KITTY), (ME, ("sh", 5, "/bin/sh")), (ME, ("sh", 5, "/bin/sh"), ("script", 6, "/usr/bin/script"), ("sh", 6, "/bin/sh"), KITTY),
                     (ME, ("sshd", 0, "/usr/bin/sshd")), (ME, ("kitty +runpy x", 5, "/usr/bin/kitty"), ("sh", 0, "/bin/sh"))):
            self.assertIn("only you can allow", self.tree(*rows), rows)
        self.assertIn("only you can allow", self.tree(ME, SH, KITTY, front=4))                 # in the background

    def test_a_shell_kept_in_rex_is_a_panes_while_one_shows_it(self):
        import kittymux_kept as K
        ME, SH, REX = ("python3 kittymux answer w1.2 allow", 5, "/usr/bin/python3"), ("zsh", 5, "/usr/bin/zsh"), ("rex serve", 0, "/usr/bin/rex")
        shell, viewer, kitty = 10 ** 7, 10 ** 7 + 50, 10 ** 7 + 51
        for pid, parent, exe in ((viewer, kitty, "/x/kirx-rex-attach"), (kitty, 1, "/usr/bin/kitty")):
            os.makedirs(f"{self.proc}/{pid}")
            os.symlink(exe, f"{self.proc}/{pid}/exe")
            with open(f"{self.proc}/{pid}/stat", "w") as f:
                f.write(f"{pid} (a) S {parent} 5 5 7 5 0")
        view = {"pid": shell, "viewer": viewer, "alive": True, "shown": True}
        for more, rows, why in (({}, (ME, SH, REX), ""), ({"pid": shell + 1}, (ME, ("sh", 5, "/bin/sh"), SH, REX), ""),
                                ({"shown": False}, (ME, SH, REX), "only you can allow"), ({"alive": False}, (ME, SH, REX), "only you can allow"),
                                ({"viewer": kitty}, (ME, SH, REX), "only you can allow"), ({}, (ME, ("zsh", 6, "/usr/bin/zsh"), REX), "only you can allow"),
                                ({}, (ME, ("claude", 5, "/usr/bin/claude"), REX), "an agent started this"),
                                ({"pid": shell + 1}, (ME, ("codex", 5, "/usr/bin/node"), SH, REX), "an agent started this")):
            with self.subTest(more=more, rows=rows), mock.patch.object(K, "views", return_value=[{**view, **more}]):
                said = self.tree(*rows)
                self.assertTrue(why in said if why else said == "", said)

    def test_a_card_whose_waiting_program_ended_still_belongs_to_its_kitty(self):
        card, login = ("kitty +runpy serve", 5, "/usr/bin/kitty"), ("systemd --user", 0, "/usr/lib/systemd/systemd")
        self.assertIn("only you can allow", self.tree(card, login, ("kitty", 0, "/usr/bin/kitty"), kitty=1))      # the control: what /proc says
        self.assertEqual(self.tree(card, login, ("kitty", 0, "/usr/bin/kitty"), kitty=2), "")


if __name__ == "__main__":
    unittest.main()
