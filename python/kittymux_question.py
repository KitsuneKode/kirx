"""One private question from a script or an approval, on the card: a command to approve, a line to type, or a choice.

The command that asks waits at the other end of a socket (kittymux_channel). When it leaves, the card closes; when the card closes without
an answer, it hears that at once. Every kind is drawn as a picture (kittymux_askpx, and the palette's list for a choice), or in text cells when
there is no painter or it refuses the picture."""
import sys
import time

from kittens.tui.handler import Handler
from kittens.tui.loop import Loop, MouseButton
from kittens.tui.operations import set_cursor_position, set_cursor_visible
from kitty.key_encoding import EventType

import kittymux_channel
import kittymux_modal as M
import kittymux_pages as PG
import kittymux_palette as P
import kittymux_ui as U

ARM_S = 0.4                       # what was typed or clicked before you could see the card does not answer it
MAX_ANSWER = 4096
WHEEL = {MouseButton.WHEEL_UP: -3, MouseButton.WHEEL_DOWN: 3}


class Line:
    """The text being typed and where the next character goes."""

    def __init__(self):
        self.text, self.at = "", 0

    def insert(self, text: str) -> None:
        """Pasted lines become one: nothing that can be shown is lost, and a line break is never an answer."""
        text = "".join(c for c in text.replace("\r", "").replace("\n", " ").replace("\t", " ") if c.isprintable())
        text = text[:MAX_ANSWER - len(self.text)]
        self.text = self.text[:self.at] + text + self.text[self.at:]
        self.at += len(text)

    def key(self, name: str, ctrl: bool) -> bool:
        """An editing key. False when it is not one."""
        word = len(self.text[:self.at].rstrip().rpartition(" ")[0])
        word += word > 0
        cut = None
        if name == "HOME" or ctrl and name == "A":
            self.at = 0
        elif name == "END" or ctrl and name == "E":
            self.at = len(self.text)
        elif name == "LEFT":
            self.at = word if ctrl else max(0, self.at - 1)
        elif name == "RIGHT":
            self.at = min(len(self.text), self.at + 1)
        elif name == "BACKSPACE":
            cut = word if ctrl else max(0, self.at - 1)
        elif ctrl and name in ("W", "U"):
            cut = word if name == "W" else 0
        elif name == "DELETE":
            self.text = self.text[:self.at] + self.text[self.at + 1:]
        else:
            return False
        if cut is not None:
            self.text, self.at = self.text[:cut] + self.text[self.at:], cut
        return True


def run(base, state, name) -> None:
    ui = dialog(base, state, name)
    if ui.viewport:
        sys.stdout.write(set_cursor_visible(False))      # as palette-kit.main: no block cursor through the card's corner when it goes
        sys.stdout.flush()
    Loop().loop(ui)
    ui.finish()


def dialog(base, state, name):
    link = kittymux_channel.connect(state, name)
    request = link.recv(time.monotonic() + 10)
    kind = request["kind"]
    card = {"pick": _pick, "ask": _ask, "approve": _approve}[kind]
    return card(_question(base, link, request), request)(kind)


def _question(base, link, request):
    """What the three share: when they close, and that no page and no early key gets in."""
    class Question(base):
        answer, armed = None, 0.0

        def _open(self, page, arg=None, **kwargs):
            self.data[page] = request
            self.write(M.marker("ask"))
            self.asyncio_loop.add_reader(link.fileno(), self.quit_loop)          # it says nothing more: this is its end
            self._rebuild()

        def on_kitty_cmd_response(self, response):
            if "viewport" in response:
                super().on_kitty_cmd_response(response)

        def on_key_event(self, key_event, in_bracketed_paste=False):
            k = (key_event.key or "").upper()
            leaving = k == "ESCAPE" or bool((key_event.mods or 0) & 4) and k == "C"
            held = key_event.type == EventType.REPEAT and k in ("ENTER", " ", "SPACE")       # the Enter that ran the command
            if leaving or self.ready() and not held:
                super().on_key_event(key_event, in_bracketed_paste)

        def ready(self) -> bool:
            return bool(self.armed) and time.monotonic() >= self.armed

        def drawn(self) -> None:
            self.flush()
            self.armed = self.armed or time.monotonic() + ARM_S

        def say(self, value) -> None:
            self.answer = value
            self.quit_loop()

        def finish(self) -> None:
            try:
                link.send(self.answer)
            except OSError:
                pass                                 # the caller timed out or left
            link.close()

    return Question


def _pick(base, request):
    class Pick(base):
        def _list(self):
            return [P._item("", label, action={"choice": i}) for i, label in enumerate(request["choices"])]

        def _choose(self, index=None):
            i = self.cur.index if index is None else index
            if self.ready() and 0 <= i < len(self.shown):
                self.say(self.shown[i]["action"]["choice"])

        def on_text(self, text, in_bracketed_paste=False):
            super().on_text(" ".join(text.split()) if in_bracketed_paste else text, in_bracketed_paste)

        @Handler.atomic_update
        def draw_screen(self):
            self._measure()
            self.heading = request["title"]
            keys = "Enter Choose    Esc Cancel", "No matches"
            if self.px and self._draw_px(PG.Page("", "Search"), *keys) is False:
                self.px = False
            if not self.px:
                if self.viewport:
                    self._stop_floating()
                self._draw_cells(PG.Page(request["title"], "Search"), *keys)
            self.drawn()

    return Pick


def _small(base):
    """A card with parts of its own instead of rows: `parts` is [(x0, y0, x1, y1, name)], inside the card."""
    class Small(base):
        parts = ()

        def _list(self):
            return []

        def _target(self, ev):
            at, _row = self._at(ev)
            if at is None:
                return "outside"
            return next((name for x0, y0, x1, y1, name in self.parts if x0 <= at[0] < x1 and y0 <= at[1] < y1), None)

        def on_mouse_move(self, ev):
            # The pointer only lights up what it is on. What Enter does never changes under it.
            old, self.hot = self.hot, self._target(ev)
            if old != self.hot:
                self.redraw()

        @Handler.atomic_update
        def draw_screen(self):
            self._measure()
            if self.px:
                import kittymux_cardpx as CP
                self.res = self.res or CP.dp.Resources()
                scale = self._scale()
                try:
                    card = self.picture(self._pixel_room(scale), scale)
                except CP.dp.Error:
                    self.px = False                  # the same question in text, from here on
                else:
                    self._place(card, scale)
            if not self.px:
                if self.viewport:
                    self._stop_floating()
                self._cells()
            self.drawn()

        def _place(self, card, scale):
            self.parts, self.rect = card.hits, (0, 0, card.width, card.height)
            if self.viewport:
                self._image(card.png, 0, 0, 0, 0)
                self._bounds(card, scale)
                return
            from kittymux_above import position
            size = self.screen_size
            x, y = position(size.cols * size.cell_width, size.rows * size.cell_height, card.width, card.height)
            self.rect = (x, y, card.width, card.height)
            self._image(card.png, x // size.cell_width, y // size.cell_height, x % size.cell_width, y % size.cell_height)

        def _cells(self):
            """The same card in text: `text(width, room)` gives its lines, each a list of spans, and its parts."""
            self._text_kit()
            cols, rows, kit, bar = self.screen_size.cols, self.screen_size.rows, self.kit, self.pal.bar
            width = cols if cols < M.CARD_FULL_BELOW else min(M.PALETTE_MAX_COLS, cols - 4)
            lines, self.parts = self.text(width, rows - 2)
            x, y = (cols - width) // 2, max(0, round(rows * .45 - len(lines) / 2 - 1))
            lines = [[]] + lines + [[]]
            self.write("\x1b[2J\x1b[H" + self.behind)
            for n, line in enumerate(lines[:rows]):
                self.write(set_cursor_position(x, y + n) + self._ansi(kit.fit_line([U.S("  ", None, bar)] + line, width, bar)))
            self.parts = [(x0 + 2, y0 + 1, x1 + 2, y1 + 1, name) for x0, y0, x1, y1, name in self.parts]
            self.rect = (x, y, width, len(lines))

        def ink(self, color, low=4.5):
            return self.kit.ink(color, self.pal.bar, low)

        def span(self, text, color=None, bold=False, low=4.5):
            return U.S(text, self.ink(color if color is not None else self.pal.text, low), self.pal.bar, bold=bold)

    return Small


def _ask(base, request):
    class Ask(_small(base)):
        def __init__(self, page):
            super().__init__(page)
            self.line = Line()

        def picture(self, room, scale):
            import kittymux_askpx as AP
            return AP.field(request["title"], self.line.text, self.line.at, self.pal, room, scale, self.res)

        def text(self, width, room):
            before, after = self.line.text[:self.line.at], self.line.text[self.line.at:]
            wide = max(8, width - 5)
            if len(before) > wide * 3 // 4:
                before = before[len(before) - wide * 3 // 4:]
            return [[self.span(t.rstrip(), bold=True)] for t in P.fold(request["title"], width - 4)] + [[], [self.span(before + "▏" + after)]], ()

        def on_text(self, text, in_bracketed_paste=False):
            if self.ready():
                self.line.insert(text)
                self.redraw()

        def on_key_event(self, key_event, in_bracketed_paste=False):
            mods = key_event.mods or 0
            if key_event.type != EventType.RELEASE and self.ready() and self.line.key((key_event.key or "").upper(), bool(mods & 4)):
                self.redraw()
            else:
                super().on_key_event(key_event, in_bracketed_paste)

        def _choose(self, index=None):
            self.say(self.line.text.strip())

        def _move(self, delta):
            pass

        def _typed(self):
            pass

        def on_click(self, ev):
            if self._target(ev) == "outside":
                self.quit_loop()

    return Ask


def _approve(base, request):
    """Cancel is chosen when it opens. Approve takes a click on it, or moving to it with the keyboard and then Enter. Either way the end of
    the command has been on screen: the first try of someone who has not seen it only shows it."""
    class Approve(_small(base)):
        chosen, top, last, page_lines, seen = "no", 0, 0, 1, False

        def picture(self, room, scale):
            import kittymux_askpx as AP
            card = AP.review(request["title"], request["line"], request["command"], request["facts"], request["yes"], "Cancel", self.pal, room, scale,
                             chosen=self.chosen, hot=self.hot, pressed=self.pressed if self.pressed == self.hot else None, scroll=self.top, resources=self.res)
            self._shown(card.scroll, card.last, card.page)
            return card

        def text(self, width, room):
            from kittymux_requests import visible
            inner, p = width - 4, self.pal
            head = [[self.span(t.rstrip(), bold=True)] for t in P.fold(request["title"], inner)]
            head += [[self.span(t.rstrip(), p.muted)] for t in P.fold(request["line"], inner)] + [[]]
            code = [[self.span(t)] for t in P.fold(visible(request["command"]), inner)]
            facts = [[self.span(t.rstrip(), p.muted)] for fact in request["facts"] for t in P.fold(fact, inner)]
            shown = min(len(code), room - len(head) - len(facts) - 4)
            if shown < min(len(code), 3):
                code, facts = code + [[]] + facts, []
                shown = max(1, min(len(code), room - len(head) - 4))
            self._shown(min(self.top, len(code) - shown), len(code) - shown, shown)
            lines = head + code[self.top:self.top + shown]
            lines.append([self.span(P.span(self.top, shown, len(code)), p.faint, low=3.0)] if self.last else [])
            if facts:
                lines += facts + [[]]
            buttons, parts, x = [], [], 0
            for name, words in (("no", "Cancel"), ("yes", request["yes"])):
                words = f" {words} "
                picked = self.chosen == name
                buttons += [U.S(words, p.bar if picked else self.ink(p.text), p.text if picked else p.bar, bold=picked), U.S("  ", None, p.bar)]
                parts.append((x, len(lines), x + len(words), len(lines) + 1, name))
                x += len(words) + 2
            return lines + [buttons], parts

        def _shown(self, top, last, page):
            self.top, self.last, self.page_lines = top, last, page
            self.seen = self.seen or top >= last

        def _scroll(self, delta):
            self.top = max(0, min(self.top + delta, self.last))
            self.redraw()

        def on_text(self, text, in_bracketed_paste=False):
            pass

        def on_key_event(self, key_event, in_bracketed_paste=False):
            k, mods = (key_event.key or "").upper(), key_event.mods or 0
            if k == "ESCAPE" or mods & 4 and k == "C" or key_event.type == EventType.RELEASE:
                super().on_key_event(key_event, in_bracketed_paste)
            elif not self.ready() or in_bracketed_paste or mods & ~1:
                return
            elif k in ("LEFT", "RIGHT", "TAB"):
                self.chosen = {"LEFT": "no", "RIGHT": "yes"}.get(k) or ("no" if self.chosen == "yes" else "yes")
                if self.chosen == "yes" and not self.seen:
                    self.top = self.last
                self.redraw()
            elif k in ("UP", "DOWN", "PAGE_UP", "PAGE_DOWN", "HOME", "END"):
                page = max(1, self.page_lines - 1)
                self._scroll({"UP": -1, "DOWN": 1, "PAGE_UP": -page, "PAGE_DOWN": page, "HOME": -self.last, "END": self.last}[k])
            elif k in ("ENTER", " ", "SPACE") and key_event.type == EventType.PRESS:
                self._answer_with(self.chosen)
            elif k == "N" and not mods:
                self.say(0)

        def _answer_with(self, name):
            if name == "no":
                self.say(0)
            elif self.seen:
                self.say(1)
            else:
                self.top, self.chosen = self.last, "yes"
                self.redraw()

        def on_mouse_event(self, ev):
            turn = WHEEL.get(ev.buttons)
            if turn:
                self._scroll(turn)
            else:
                super().on_mouse_event(ev)

        def on_click(self, ev):
            target = self._target(ev) if ev.buttons == MouseButton.LEFT else None
            if target == "outside":
                self.quit_loop()
            elif target == "more":
                self._scroll(self.page_lines if self.top < self.last else -self.last)
            elif target and self.ready():
                self._answer_with(target)

    return Approve
