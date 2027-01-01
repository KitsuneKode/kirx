"""Draw a card at most once per picture kitty has taken. No kitty imports."""


class Redraws:
    """Pointer moves and held arrow keys arrive faster than a card can be drawn. Each one only marks the card; one drawing then
    shows the newest pick. It waits for the input already read, and for the last picture to leave, so nothing queues and Escape
    never waits behind old pictures."""

    _marked, _due = False, None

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
