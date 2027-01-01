"""What a card owes an impatient hand: one drawing per picture kitty has taken, and no lost Escape. No kitty imports."""
import os
import termios


def mute_echo() -> None:
    """Stop the card's own terminal from printing what it is sent. Call it before the loop, which puts back the mode it found. Until
    kitty takes the window away, a key going up or a pointer move would otherwise show as "^[[" in the card's clear corner."""
    try:
        fd = os.open(os.ctermid(), os.O_RDWR | os.O_NOCTTY | os.O_CLOEXEC)
    except OSError:
        return
    try:
        mode = termios.tcgetattr(fd)
        mode[3] &= ~termios.ECHO
        termios.tcsetattr(fd, termios.TCSANOW, mode)
    except termios.error:
        pass
    finally:
        os.close(fd)


class Redraws:
    """Pointer moves and held arrow keys arrive faster than a card can be drawn. Each one only marks the card; one drawing then
    shows the newest pick. It waits for the input already read, and for the last picture to leave, so nothing queues and Escape
    never waits behind old pictures."""

    _marked, _due = False, None

    def __enter__(self):
        """Escape pressed while the card was still starting is a bare ESC. The loop holds it, as the start of a longer key, and
        drops it when a pointer move follows. Kitty's own events never put two ESC in a row."""
        loop = self._tui_loop
        parse = loop.parse_input_from_terminal

        def read(data, in_bracketed_paste):
            if "\x1b\x1b" in data.partition("\x1b[200~")[0] and not in_bracketed_paste:    # a paste may hold any bytes
                self.quit_loop()
            held = parse(data, in_bracketed_paste)
            if held == "\x1b":                                     # or half of an event that is still on its way: look again
                self.asyncio_loop.call_later(.02, lambda: loop.read_buf == held and self.quit_loop())
            return held

        loop.parse_input_from_terminal = read
        super().__enter__()

    def redraw(self) -> None:
        self._marked = True
        if self._due is None:
            self._due = self.asyncio_loop.call_soon(self._paint)

    def _paint(self) -> None:
        self._due = None
        if self._marked and self.alive and not self._tui_loop.total_pending_bytes_to_write:
            self._marked = False
            self.draw_screen()

    def on_writing_finished(self) -> None:
        if self._marked:
            self.redraw()
