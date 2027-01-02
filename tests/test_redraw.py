"""The card's own terminal, in a real pty."""
import os
import pty
import subprocess
import sys
import unittest
from pathlib import Path
from unittest.mock import MagicMock, patch

from tests.test_modal import _load_palette

PYTHON = str(Path(__file__).resolve().parents[1] / "python")
# What kitty's loop does around a card: save the mode, go raw, put the mode back.
# The input comes after that, while the window is still on screen.
READER = """
import os, select, sys, termios, tty
fd = os.open(sys.argv[1], os.O_RDWR)          # a new session: this becomes its terminal
if sys.argv[2] == "card":
    sys.path.insert(0, sys.argv[3])
    import kittymux_redraw
    kittymux_redraw.mute_echo()
saved = termios.tcgetattr(fd)
tty.setraw(fd)
termios.tcsetattr(fd, termios.TCSANOW, saved)
print("closing", flush=True)
sys.stdin.readline()
select.select([fd], [], [], 9)              # the kernel hands input over a moment later: a whole line means its echo is out too
os.write(fd, b"|end|")
"""


class EchoTests(unittest.TestCase):
    def shown_after_close(self, kind):
        master, slave = pty.openpty()
        try:
            p = subprocess.Popen([sys.executable, "-c", READER, os.ttyname(slave), kind, PYTHON], stdin=subprocess.PIPE,
                                 stdout=subprocess.PIPE, start_new_session=True)
            self.assertEqual(p.stdout.readline(), b"closing\n")
            os.write(master, b"\x1b[27;1:3u\x1b[<35;10;20M\n")   # Escape going up, then the pointer moving
            p.communicate(b"\n", timeout=10)
            out = b""
            while b"|end|" not in out:
                out += os.read(master, 1000)
            return out.partition(b"|end|")[0]
        finally:
            os.close(master)
            os.close(slave)

    def test_a_closing_card_prints_nothing_it_is_sent(self):
        self.assertIn(b"^[[27", self.shown_after_close("plain"))        # the control: an ordinary terminal echoes it
        self.assertEqual(self.shown_after_close("card"), b"")

    def test_a_card_is_muted_before_its_loop_saves_the_mode(self):
        mod, order = _load_palette(), MagicMock()
        with patch.object(mod.atexit, "register"), patch.object(mod.sys, "path", list(sys.path)), patch.object(mod.sys, "stdout"), \
                patch.object(mod.kittymux_redraw, "mute_echo", order.mute), patch.object(mod, "Loop", order.loop):
            mod.main(["palette-kit.py", "--page", "palette", "--above", "[1240, 800, 1, 0, 0]"])
        mod._RT.left = False
        self.assertEqual([c[0] for c in order.mock_calls][:2], ["mute", "loop"])

    def test_what_was_printed_before_the_reader_ran_is_erased(self):
        mod = _load_palette()
        ui = mod.Palette("usage")
        ui.screen_size, ui.write, ui._open = MagicMock(), MagicMock(), MagicMock()
        with patch.object(mod, "_rc", return_value=""), patch.object(mod, "_pixels", return_value=True):
            ui.initialize()
        ui.write.assert_called_once_with("\x1b[H\x1b[J")


if __name__ == "__main__":
    unittest.main()
