"""What a card owes an impatient hand: one drawing per picture kitty has taken, and no lost Escape. No kitty imports."""


class Redraws:
    """Pointer moves and held arrow keys arrive faster than a card can be drawn. Each one only marks the card; one drawing then
    shows the newest pick. It waits for the input already read, and for the last picture to leave, so nothing queues and Escape
    never waits behind old pictures."""

    _marked, _due = False, None

    def __enter__(self):
        super().__enter__()
        self.asyncio_loop.call_later(.02, self._early_escape)

    def _early_escape(self) -> None:
        """Escape pressed while the card was still starting is a bare ESC: the loop keeps it, as the start of a longer key."""
        if (getattr(self._tui_loop, "read_buf", "") or "x").strip("\x1b") == "":
            self.quit_loop()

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
