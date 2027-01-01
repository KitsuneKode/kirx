"""What a card owes an impatient hand: one drawing per picture kitty has taken, and no lost Escape. No kitty imports."""


from base64 import standard_b64encode


def image_chunks(png, header, continuation="q=2"):
    data = standard_b64encode(png).decode()
    for offset in range(0, len(data), 4096):
        part = data[offset:offset+4096]
        yield f"\x1b_G{header if offset == 0 else continuation},m={int(offset + len(part) < len(data))};{part}\x1b\\"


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

    def _image(self, png: bytes, col: int, row: int, x: int, y: int, set_cursor_position) -> None:
        previous = self.placement
        self.placement = 1 if previous != 1 else 2
        fit = ""
        if self.viewport:
            col = row = x = y = 0
            fit = f",c={self.screen_size.cols},r={self.screen_size.rows}"
        out = [set_cursor_position(col, row)]
        out.extend(image_chunks(png, f"a=T,N=1,f=100,q=2,C=1,i=1,p={self.placement},z=1,X={x},Y={y}{fit}"))
        if previous:
            out.append(f"\x1b_Ga=d,d=i,i=1,p={previous},q=2;\x1b\\")
        self.write("".join(out))
