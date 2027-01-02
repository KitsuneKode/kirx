"""`kirx keep-pane ID`: what runs in the overlay while kittymux_keepalive moves the agent of pane ID into Rex. It says what it does, and
when that did not work it offers what is still safe. Any other program in the pane is left alone."""
import base64
import json
import os
import select
import shlex
import signal
import sys
import termios
import textwrap
import tty

import kittymux_agents
import kittymux_keepalive as keep

from . import sessions
from .sockets import _own_kitty_socket, _run

KEYS_OUT = (b"\x1b", b"q", b"\x03")


class Screen:
    """A few centred lines, drawn again when the pane changes size."""
    def __init__(self, fd: int):
        self.fd, self.lines = fd, ()
        signal.signal(signal.SIGWINCH, lambda *_: self.draw())

    def show(self, *lines) -> None:
        self.lines = lines
        self.draw()

    def draw(self) -> None:
        width, height = os.get_terminal_size(self.fd)
        rows = [(style, part) for style, text in self.lines for part in textwrap.wrap(text, max(1, width - 2), break_on_hyphens=False) or [""]]
        out = ["\x1b[2J\x1b[?25l"]
        for i, (style, text) in enumerate(rows):
            out.append(f"\x1b[{max(1, (height - len(rows)) // 2 + 1 + i)};{(width - len(text)) // 2 + 1}H\x1b[{style}m{text}\x1b[m")
        os.write(self.fd, "".join(out).encode())


def _key(fd: int) -> bytes:
    """One key, whole. A lone Escape comes at once."""
    while not select.select([fd], [], [], None)[0]:
        pass
    data = os.read(fd, 64)
    if data == b"\x1b" and select.select([fd], [], [], .05)[0]:
        data += os.read(fd, 64)
    return data


class Pane:
    """What the overlay asks kitty about the pane below it, and what it has kitty do."""
    def __init__(self, sock: str, pane: int, overlay: str):
        self.sock, self.id, self.overlay = sock, pane, overlay

    def _kitty(self, *cmd, seconds: float = 4) -> tuple:
        return _run(["kitty", "@", "--to", self.sock, *cmd], seconds)

    def row(self) -> dict | None:
        return next((w for w in sessions._live_windows(self.sock) if w["id"] == self.id), None)

    def now(self) -> dict:
        """{"busy": why, "prompt": bool}, or {} when kitty does not say."""
        code, out = self._kitty("kitten", str(keep.ROOT / "python" / "modal-kit.py"), "--keep", str(self.id))
        try:
            got = json.loads(out) if code == 0 else {}
        except ValueError:
            got = {}
        return got if isinstance(got, dict) else {}

    def view(self, rex, name: str) -> bool:
        return rex.view(self.sock, int(self.overlay), name) is not None

    def close(self) -> None:
        """The old pane, once its shell is at the prompt again. One that does something else stays, under the view."""
        if keep.until(lambda: self.now().get("prompt") is True, 2):
            self._kitty("close-window", "--match", f"id:{self.id}")

    def rex_list(self, session: str) -> None:
        """What runs in the session Rex was asked in, or everything when that would have been a new one."""
        self._kitty("kitten", str(keep.ROOT / "python" / "modal-kit.py"), *(("--rex-detail", "local", session) if session else ("running",)))


def carry_on(pane: Pane, agent, old) -> None:
    """The same conversation here, in place of this overlay. As the list of words it is: no shell reads it."""
    os.chdir(agent.cwd)
    env = {**agent.env, **{k: v for k, v in os.environ.items() if k.startswith("KITTY_")}}       # this window's own number
    pane._kitty("set-window-title", "--match", f"id:{pane.overlay}")
    os.write(1, b"\x1b[2J\x1b[H\x1b[?25h")
    termios.tcsetattr(0, termios.TCSADRAIN, old)           # nothing after exec would do it
    os.execvpe(agent.argv[0], list(agent.argv), env)


def keep_pane(argv: list) -> int:
    sock, overlay = _own_kitty_socket(), os.environ.get("KITTY_WINDOW_ID", "")
    if len(argv) not in (1, 4, 5) or not argv[0].isdecimal() or not sock or not overlay.isdecimal() or not os.isatty(0):
        print("usage: kirx keep-pane ID [PID START CONVERSATION [busy]] (the tab menu runs it in an overlay)", file=sys.stderr)
        return 2
    seen = (int(argv[1]), argv[2], argv[3]) if argv[1:] and argv[1].isdecimal() else ()
    old = termios.tcgetattr(0)
    tty.setraw(0)
    try:
        return _keep(Screen(1), Pane(sock, int(argv[0]), overlay), seen, argv[4:] == ["busy"], old)
    finally:
        termios.tcsetattr(0, termios.TCSADRAIN, old)


def _keep(screen, pane, seen, told, old) -> int:
    agent, who = None, "the agent"

    def sure() -> bool:
        """Right before it is stopped: if it got busy since the question, that is asked now."""
        busy = not told and pane.now().get("busy", keep.NOT_ASKED)
        if busy and not confirmed(screen, who, busy):
            raise Left
        return keep.same(agent)

    screen.show(("1", "Keep alive"), ("", "Finding its conversation"))
    try:
        with keep.alone():
            row = pane.row()
            name = next((hit[0] for p in (row or {}).get("fg", []) if (hit := keep.R.agent_of(keep.agents(), p["cmdline"]))), "")
            who = kittymux_agents.product_label(name) if name else who
            agent = keep.read(row, os.path.expanduser("~"), seen)
            try:
                keep.move(agent, keep.Rex, lambda rex: pane.view(rex, agent.name), sure, lambda words: screen.show(("1", f"Keeping {who} alive"), ("", words)))
            except keep.Cannot as no:
                if not no.carry:
                    raise
                if not failed(screen, who, no):
                    return 1
                if keep.copies(agent.name, agent.sid):    # opened somewhere else while this stood here
                    raise keep.Cannot(keep.TWICE) from None
                carry_on(pane, agent, old)
            pane.close()
            return 0
    except Left:
        return 1
    except keep.Cannot as no:
        why = no
    except OSError as error:                               # its folder or its program is gone
        why = keep.Cannot(error.strerror or keep.FAILED)
    if failed(screen, who, why, shlex.join(keep.command(agent)) if why.sent is not None else ""):       # no longer in the way of another move
        pane.rex_list(why.sent)
    return 1


class Left(Exception):
    """The person said no. Nothing was touched."""


def confirmed(screen, who, busy) -> bool:
    screen.show(("1", f"Move {who} now?"), ("", busy), ("", ""), ("", "y  Move it     Enter  Leave it"))
    termios.tcflush(0, termios.TCIFLUSH)
    while True:
        key = _key(0)
        if key in (b"y", b"Y"):
            return True
        if key in KEYS_OUT or key in (b"\r", b"\n", b"n"):
            return False


def failed(screen, who, no, command: str = "") -> bool:
    """Say why, and whether the person took the offer. `command`: Rex may have it, so this is theirs to run once they have looked."""
    offer = "Carry on here" if no.carry else "Open Rex's list" if command else ""
    keys = f"Enter  {offer}{'     c  Copy the command' * bool(command)}     Esc  Leave it" if offer else "Enter  Close"
    lines = [("1", no.title or f"{who[0].upper() + who[1:]} was not moved"), ("", str(no)), ("", ""), *([("2", command), ("", "")] if command else []), ("", keys)]
    screen.show(*lines)
    termios.tcflush(0, termios.TCIFLUSH)                  # what was typed while it worked was not an answer to this
    while True:
        key = _key(0)
        if key in KEYS_OUT:
            return False
        if key in (b"\r", b"\n"):
            return bool(offer)
        if key == b"c" and command:
            os.write(1, b"\x1b]52;c;" + base64.b64encode(command.encode()) + b"\x1b\\")
            screen.show(*lines[:-1], ("", "Copied     Enter  Open Rex's list     Esc  Leave it"))
