"""Small cards drawn by kitty itself: the close question and the tab menu. No program starts, so they are on screen in the next frame.

The card is a kitty overlay like every other one (kittymux_above.Layer), so kitty still owns its focus and its removal. Its program is a
`sleep` that says nothing: kitty draws the picture into the overlay's screen and reads the keys and the pointer before any program would.
Only with kitty 0.51.1 and the drawn look on. Everywhere else the caller keeps its slower way."""
from __future__ import annotations

from base64 import standard_b64encode
import shutil
import sys
import time

from kittymux_above import Layer, usable, viewport

STAND_IN = ("sleep", "86400")       # holds the overlay open; nobody leaves a question for a day
OUTSIDE = "outside"
HOVER_S = 0                         # drain this burst of pointer events before painting the trailing row
BURST_S = .016                      # another hover within one frame of the last draw is part of the same burst
MOVES = ("up", "down", "left", "right", "tab", "back", "ctrl+n", "ctrl+p")      # the keys that may repeat


def picture(png: bytes, cols: int, rows: int, placement: int, image: int = 1) -> bytes:
    """The card over the whole overlay, and the one before it gone, in one piece."""
    data = standard_b64encode(png)
    out = [b"\x1b[?25l\x1b[H"]
    for at in range(0, len(data), 4096):
        head = f"a=T,N=1,f=100,q=2,C=1,i={image},p={placement},z=1,c={cols},r={rows}," if at == 0 else "q=2,"
        out.append(b"\x1b_G%sm=%d;%s\x1b\\" % (head.encode(), at + 4096 < len(data), data[at:at + 4096]))
    out.append(b"\x1b_Ga=d,d=i,i=%d,p=%d,q=2;\x1b\\" % (image, 3 - placement))
    return b"".join(out)


GAP = 4                             # between a card and the row or button it belongs to


def beside(kind: str, box, w: int, h: int, height: int, gap: int, width: int = 0) -> tuple[int, int]:
    """Where a card of w x h goes: under the "row" from its left end, under the "button" from its right end (above either when there is
    no room below), or a little over the middle of the "pane". kittymux_above.position keeps it inside the window."""
    from kittymux_above import OPTICAL_CENTER
    left, top, right, bottom = box
    if kind == "menu":
        if right + gap + w <= width - gap:
            return right + gap, bottom - h
        if left - gap - w >= gap:
            return left - gap - w, bottom - h
        kind = "row"
    if kind == "pane":
        return (left + right - w) // 2, top + round((bottom - top) * OPTICAL_CENTER - h / 2)
    return left if kind == "row" else right - w, bottom + gap if bottom + gap + h <= height - gap else top - gap - h


def chord(ev) -> frozenset:
    """A key event as the set {"ctrl", "shift", "q"}, to compare with a mapping's words."""
    from kitty import fast_data_types as F
    mods = (("ctrl", F.GLFW_MOD_CONTROL), ("shift", F.GLFW_MOD_SHIFT), ("alt", F.GLFW_MOD_ALT), ("super", F.GLFW_MOD_SUPER))
    code = ev.alternate_key if ev.key > 127 and ev.alternate_key else ev.key
    return frozenset([name for name, bit in mods if ev.mods & bit] + [chr(code).lower()])


def palette():
    """The theme's colours as every card draws them."""
    from kitty.fast_data_types import get_options
    from kitty.rgb import color_as_int
    import kittymux_theme as T
    opts = get_options()
    return T.from_colors(T.colors_from_options(opts, color_as_int(opts.background), color_as_int))


def scale_of(view, cell_height: int) -> float:
    from kitty.fast_data_types import get_options
    import kittymux_cardpx as CP
    return CP.scale_for(cell_height, font_pt=getattr(get_options(), "font_size", None), display_scale=view[2])


def resources():
    """The sidebar's fonts and marks. Never a set of our own: kitty aborts when it quits with fonts still held, and the sidebar's are
    let go in time (kittymux_pxbar.hook_exit)."""
    import kittymux_pxbar
    return kittymux_pxbar._resources()


def key_name(ev) -> str:
    """The key as one lower-case word: "y", "ctrl+n", "enter", "left"... "" when it is none of these or alt or super is held."""
    from kitty import fast_data_types as F
    if ev.mods & (F.GLFW_MOD_ALT | F.GLFW_MOD_SUPER):
        return ""
    ctrl = "ctrl+" if ev.mods & F.GLFW_MOD_CONTROL else ""
    names = {F.GLFW_FKEY_ENTER: "enter", F.GLFW_FKEY_KP_ENTER: "enter", F.GLFW_FKEY_ESCAPE: "escape", F.GLFW_FKEY_LEFT: "left",
             F.GLFW_FKEY_RIGHT: "right", F.GLFW_FKEY_UP: "up", F.GLFW_FKEY_DOWN: "down",
             F.GLFW_FKEY_TAB: "back" if ev.mods & F.GLFW_MOD_SHIFT else "tab"}
    if ev.key in names:
        return ctrl + names[ev.key]
    code = ev.alternate_key if ev.key > 127 and ev.alternate_key else ev.key       # y and n stay on their keys on a Cyrillic layout
    return ctrl + chr(code).lower() if 32 <= code < 127 else ""


def _hover_tick(timer_id):
    from kitty.fast_data_types import get_boss
    card = getattr(get_boss().mouse_handler, "__self__", None)
    if getattr(card, "hover_timer", None) == timer_id:
        card.hover_timer = None
        try:
            card.draw()
            card.hover_at = time.monotonic()
        except Exception:
            _log()
            card.close()


class Small(Layer):
    """What the two cards share. A subclass draws (`render` -> png, width, height, hits) and says what a key does."""

    hover_timer = None
    hover_at = 0.0
    kind = "ask"
    where = None                    # (kind, box()) for `beside`; None: the middle of the window, or the pointer

    def __init__(self, boss, origin, overlay, view, pointer=None):
        self.hot = self.pressed = None
        self.hits, self.grid, self.placement, self.over = (), None, 2, False
        self.keys = None
        super().__init__(boss, origin, overlay, view, pointer)
        self.draw()

    # subclasses
    def render(self, room, scale):
        raise NotImplementedError

    def key(self, name: str) -> None:
        raise NotImplementedError

    def choose(self, name) -> None:
        raise NotImplementedError

    def leave(self) -> None:
        """It went away without an answer."""

    # drawing
    def show(self, room, scale):
        card = self.render(room, scale)
        self.placement = 3 - self.placement
        self.overlay.screen.restore_scrollback(picture(card.png, *self.grid, self.placement))
        return card

    def _cancel_hover(self) -> None:
        if self.hover_timer is not None:
            timer, self.hover_timer = self.hover_timer, None
            try:
                from kitty.fast_data_types import remove_timer
                remove_timer(timer)
            except Exception:
                pass

    def draw(self) -> None:
        self._cancel_hover()
        from kitty.fast_data_types import viewport_for_window
        from kittymux_above import position, room
        import kittymux_cardpx as CP
        a = self.overlay
        if self.over or a.destroyed:
            return
        scale = scale_of(self.view, viewport_for_window(a.os_window_id)[5])
        self.menu_scale = scale
        self.grid = a.screen.columns, a.screen.lines
        card = self.show(room(self.view, self.kind == "tab" or self.where, scale), scale)
        self.hits = card.hits
        if self.size is None or list(self.size[:2]) != [card.width, card.height]:
            self.size = [card.width, card.height, position(*self.view[:2], card.width, card.height, margin=round(scale * CP.MARGIN))[1]]
        if self.where:
            # Scrolling the row out of view during layout must not interrupt kitty's next set_geometry.
            kind, box = self.where
            rect = box()
            self.pointer = beside(kind, rect, card.width, card.height, self.view[1], round(scale * GAP), self.view[0]) if rect else None
        super().paint()

    def moved(self) -> None:
        self.size = None
        self.draw()

    def paint(self) -> None:
        a = self.overlay
        if self.over:
            return
        if self.size and self.grid != (a.screen.columns, a.screen.lines):
            self.draw()                       # the picture is stretched over the grid, so a new grid needs a new one
        else:
            super().paint()

    def frame(self, overlay, data):
        """Nothing is read from the stand-in program."""

    # keys and pointer
    def focus(self, overlay, focused):
        if not focused:
            self._cancel_hover()
        super().focus(overlay, focused)
        keys = self.boss.mappings.__dict__
        mine = self.keys is not None and keys.get("dispatch_possible_special_key") is self.keys
        if focused and not self.over and not mine:
            self.keys = self.press
            keys["dispatch_possible_special_key"] = self.keys          # before any shortcut: the card is the only thing to answer
        elif not focused and mine:
            del keys["dispatch_possible_special_key"]

    def press(self, ev) -> bool:
        from kitty.fast_data_types import GLFW_REPEAT, is_modifier_key
        if not is_modifier_key(ev.key):
            try:
                name = key_name(ev)
                if ev.action != GLFW_REPEAT or name in MOVES:      # a held key answers nothing: it may be the Enter that opened this card
                    self.key(name)
            except Exception:
                _log()
                self.close()                  # never keep the keyboard behind a bug
        return True

    def at(self, x: int, y: int):
        """The target under a window pixel: a name from `hits`, "outside", or None for the card's own surface."""
        left, top = self.place
        x, y = x - left, y - top
        if not (0 <= x < self.size[0] and 0 <= y < self.size[1]):
            return OUTSIDE
        return next((name for x0, y0, x1, y1, name in self.hits if x0 <= x < x1 and y0 <= y < y1), None)

    def hover(self, target) -> bool:
        """The pointer rests on `target` now. True when the picture changes."""
        old, self.hot = self.hot, target
        return old != target

    def mouse(self, ev):
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT, GLFW_MOUSE_BUTTON_RIGHT, GLFW_PRESS, GLFW_RELEASE
        if not self.place or not self.size or self.over:
            return
        try:
            target = self.at(int(ev.x), int(ev.y))
            if ev.button == -1:
                if self.hover(target) and self.pressed != OUTSIDE:
                    if self.kind == "tab" and self.pressed is None:
                        if self.hover_timer is not None:
                            return
                        if time.monotonic() - self.hover_at < BURST_S:
                            import kittymux_timers
                            self.hover_timer = kittymux_timers.add(__name__, "_hover_tick", HOVER_S, False)
                            if self.hover_timer is not None:
                                return
                    self.draw()
                    if self.kind == "tab" and self.pressed is None:
                        self.hover_at = time.monotonic()
            elif ev.button == GLFW_MOUSE_BUTTON_LEFT and ev.action == GLFW_PRESS:
                self._cancel_hover()
                self.pressed = target
                self.hover(target)
                if target not in (None, OUTSIDE) or self.kind == "tab":
                    self.draw()
            elif ev.button == GLFW_MOUSE_BUTTON_LEFT and ev.action == GLFW_RELEASE:
                was, self.pressed = self.pressed, None
                if was is not None and was == target:
                    self.close() if target == OUTSIDE else self.choose(target)
                elif was is not None:
                    self.draw()
            elif ev.button == GLFW_MOUSE_BUTTON_RIGHT and ev.action == GLFW_PRESS and target == OUTSIDE and self.kind == "tab":
                self.close()                  # a menu is about one row: the next row's press puts it away. A question takes no right click
                if ev.in_tab_bar:             # and goes on to the sidebar, which opens that row's menu on the release
                    self.boss.handle_tab_bar_mouse(self.overlay.os_window_id, ev.x, ev.y, ev.button, ev.modifiers, ev.action)
        except Exception:
            _log()
            self.close()

    # leaving
    def close(self, then=None) -> None:
        """Let kitty remove the overlay, then run `then` (or `leave`). Never hide it first: for the frame in between the shader still
        takes its place as covered, and shows the header pixels the sidebar keeps there."""
        if self.over:
            return
        a = self.overlay
        self.focus(a, False)
        self.over = True
        if not a.destroyed:
            self.boss.mark_window_for_close(a)
        (then or self.leave)()

    def finish(self, *args):
        """kitty removed the overlay: its tab was closed, or the answer was given."""
        self.focus(self.overlay, False)
        if not self.over:
            self.over = True
            self.leave()


def _log() -> None:
    import traceback
    sys.stderr.write("kirx card: " + traceback.format_exc())


def under(window):
    """The pane below a card of ours, which may still be leaving."""
    while getattr(window, "_kirx_above", False) and window.overlay_parent is not None:
        window = window.overlay_parent
    return window


def open_over(boss, origin, kind: str, make):
    """An overlay over `origin` for `make(boss, origin, overlay, view)`, a Small. The overlay window, or None when this kitty cannot."""
    sleep = shutil.which(STAND_IN[0])
    if origin is None or not sleep or not usable(boss):
        return None
    while getattr(origin, "_kirx_above", False) and origin.overlay_parent is not None:      # another card: this one takes its place
        other, origin = origin, origin.overlay_parent
        small = getattr(other, "_kirx_small", None)
        small.close() if small else boss.mark_window_for_close(other)
    tab = origin.tabref()
    if tab is None:
        return None
    import kittymux_modal as M
    from kitty.tabs import SpecialWindow
    view = viewport(origin)
    overlay = tab.new_special_window(SpecialWindow([sleep, *STAND_IN[1:]], overlay_for=origin.id, cwd="/"), copy_colors_from=origin)
    try:
        overlay.set_user_var(M.MODAL_VAR, "1")
        overlay.set_user_var(M.MODAL_KIND_VAR, kind)
        overlay._kirx_small = make(boss, origin, overlay, view)
    except Exception:
        _log()
        if layer := getattr(overlay, "_kirx_layer", None):
            layer.over = True                  # the caller asks another way
            layer.finish()
        boss.mark_window_for_close(overlay)
        return None
    return overlay
