"""A transient kitty overlay with an independent render rectangle.

Kitty still owns the overlay group, keyboard focus and removal. Only the
reader's C render rectangle changes. Its PTY and every pane keep their grids.
"""
import json
import os
import sys


OPTICAL_CENTER = 0.45
MENU_MARGIN = 8


def _central(view):
    """Horizontal span of the central area beside the sidebar, or the full window for older callers."""
    width = view[0]
    if len(view) >= 7 and 0 <= view[5] < view[6] <= width:
        return view[5], view[6]
    return 0, width


def position(width, height, w, h, pointer=None, *, top=None, margin=MENU_MARGIN, area=None):
    """Device pixels. Only the first complete picture decides the card's top."""
    def clamp(p, room):
        inset = min(margin, max(0, room // 2))
        return max(inset, min(p, room - inset))

    if pointer is not None:
        return clamp(pointer[0], width - w), clamp(pointer[1], height - h)
    if top is None:
        top = round(height * OPTICAL_CENTER - h / 2)
    left, right = area if area is not None else (0, width)
    x = left + (right - left - w) // 2
    return max(0, min(x, width - w)), clamp(top, height - h)


def menu_place(width, height, w, h, pointer, top, atlas, inset, *, scale=1, area=None):
    """A menu may cover one of the two copies in the right margin.
    Leave the left margin and the metadata clear."""
    margin = round(MENU_MARGIN * scale)
    if pointer is None or pointer[0] >= atlas:
        return (*position(width, height, w, h, pointer, top=top, margin=margin, area=area), h)
    from kittymux_atlas import META
    limit = (height - META) // 2
    if h > limit and width - w - margin >= atlas:
        return (*position(width, height, w, h, (atlas, pointer[1]), margin=margin), h)
    h = min(h, limit)
    return (*position(width, height, w, h, pointer, margin=max(margin, inset)), h)


def room(view, menu, scale):
    """How much of the window the reader may draw in, clear of the sidebar and its header-ink margins."""
    width, height, _, atlas, inset = view[:5]
    if menu:
        if atlas:
            # Both sides, or a narrow window's menu covers the left margin.
            width = max(1, width - 2 * max(round(MENU_MARGIN * scale), inset))
        return width, height
    left, right = _central(view)
    if atlas:
        left = max(left, atlas)
    return max(1, right - left), height


def mouse_code(left, button, action, point, last, origin=(0, 0)):
    """Forward device pixels unchanged to kittens.tui.loop's SGR decoder."""
    if button == -1 and point != last:
        code, suffix = 35, "M"
    elif button == left and action in (0, 1):
        code, suffix = 0, "M" if action else "m"
    else:
        return None
    x, y = point[0] - origin[0], point[1] - origin[1]
    if x < 0 or y < 0:
        x = y = 65535  # SGR coordinates are unsigned. Keep outside events outside.
    return f"\x1b[<{code};{x};{y}{suffix}"


def viewport(window):
    from kittymux_atlas import pixel_scale
    from kitty.fast_data_types import pt_to_px, viewport_for_window
    osw = window.os_window_id
    import kittymux_pxbar as px
    state = px._S.windows.get(osw, {})
    # Pane headers sample the margins of the bar *after* kitty paints our
    # image. Covering those source pixels echoes card text in every header.
    atlas, inset = (state["right"], state.get("atlas_inset", 0)) if state.get("cards") else (0, 0)
    central, _, vw, vh, _, _ = viewport_for_window(osw)
    c_left, c_right = (central.left, central.right) if central.right > central.left else (0, vw)
    return (vw, vh, pixel_scale(pt_to_px(72, osw) / 96), atlas, inset, c_left, c_right)


def usable(boss) -> bool:
    """Whether a picture may float over the panes now: cards are drawn here, and nobody else holds the pointer."""
    try:
        card = getattr(boss.mouse_handler, "__self__", None)
        if isinstance(card, Layer) and card.overlay.id not in boss.window_id_map:
            card.finish()                        # its program is over, and what it chose asks now: kitty removes it a moment later
        return drawn() and not boss.current_visual_select and boss.mouse_handler in (None, boss.visual_window_select_mouse_handler)
    except AttributeError:
        return False


def drawn() -> bool:
    """Whether this kitty draws its cards as pictures at all."""
    try:
        import kittymux_kitty
        import kittymux_switches as switches
        if not kittymux_kitty.supported() or os.environ.get("KITTYMUX_NO_PIXELS") == "1" or not switches.enabled("pxbar"):
            return False
        import kittymux_cardpx  # noqa: F401
    except (ImportError, ValueError, AttributeError):
        return False
    return True


def launch(boss, origin, kit, words, pointer, question=False):
    """`question`: a card that waits for an answer about this pane. It opens over it and no page replaces it."""
    if not usable(boss):
        return False
    try:
        view = viewport(origin)
    except (ImportError, ValueError, AttributeError):
        return False
    import kittymux_warm
    # Bypass the screen-ansi input of the old overlay entirely.
    overlay = kittymux_warm.run(boss, origin, kit, (*words, "--above", json.dumps(view)))
    if overlay:
        overlay._kirx_question = question
        Layer(boss, origin, overlay, view, pointer)
    return True


class Layer:
    floats = True  # False once the card is text in its overlay

    def __init__(self, boss, origin, overlay, view, pointer):
        from kittymux_barsize import _hook
        self.boss, self.origin, self.overlay = boss, origin, overlay
        self.view, self.pointer, self.last = view, pointer, pointer
        self.size = self.place = self.previous = None
        overlay._kirx_above = True
        overlay._kirx_layer = self
        overlay.set_title(origin.title)
        overlay.add_kitten_result_processor(self.frame)
        overlay.actions_on_focus_change.append(self.focus)
        overlay.actions_on_removal.append(self.finish)
        overlay.watchers.on_set_user_var.append(self.page_open)

        def geometry(original):
            def apply(g):
                if self.overlay is not None and self.floats:
                    overlay.show_title_bar = False
                original(g)
                self.paint()
            return apply

        def visibility(original):
            def apply(visible):
                original(visible)
                if visible:
                    self.paint()
            return apply

        _hook(overlay, "set_geometry", geometry)
        _hook(overlay, "set_visible_in_layout", visibility)
        overlay.set_geometry(overlay.geometry)
        self.focus(overlay, overlay.is_focused)
        if getattr(overlay, "_kirx_warm", False) and getattr(overlay, "_kirx_page", None) in (None, "palette", "settings"):
            letter = sys.modules.get("kittymux_letter")
            if letter is not None and hasattr(letter, "wait_card"):
                letter.wait_card(overlay)
        rest = sys.modules.get("kittymux_rest")
        if rest is not None and hasattr(rest, "card_opened"):
            rest.card_opened()

    def focus(self, overlay, focused):
        from kitty.fast_data_types import redirect_mouse_handling
        boss = self.boss
        if boss is None:
            return
        if focused and self.overlay is not None and self.floats and not boss.current_visual_select \
                and boss.mouse_handler in (None, boss.visual_window_select_mouse_handler):
            self.previous = boss.mouse_handler
            boss.mouse_handler = self.mouse
            redirect_mouse_handling(True)
        elif not focused and boss.mouse_handler == self.mouse:
            redirect_mouse_handling(False)
            boss.mouse_handler = self.previous
            self.previous = None

    def finish(self, *args):
        overlay = self.overlay
        if overlay is None:
            return
        self.focus(overlay, False)
        for seq, cb in ((getattr(overlay, "actions_on_focus_change", None), self.focus),
                        (getattr(overlay, "kitten_result_processors", None), self.frame),
                        (getattr(getattr(overlay, "watchers", None), "on_set_user_var", None), self.page_open)):
            if seq is not None and cb in seq:
                seq.remove(cb)
        for attr in ("set_geometry", "set_visible_in_layout", "_kirx_layer"):
            vars(overlay).pop(attr, None)
        self.overlay = self.origin = self.boss = self.previous = None
        rest = sys.modules.get("kittymux_rest")
        if rest is not None and hasattr(rest, "card_closed"):
            rest.card_closed()

    def page_open(self, boss, overlay, data):
        """The reader shows the page a shortcut asked for: from here on its own marker says where it is."""
        if self.overlay is None or overlay is None:
            return
        from kittymux_modal import MODAL_KIND_VAR
        if data.get("key") == MODAL_KIND_VAR and data.get("value") == getattr(overlay, "_kirx_page", None):
            overlay._kirx_page = None

    def mouse(self, ev):
        from kitty.fast_data_types import GLFW_MOUSE_BUTTON_LEFT
        overlay = self.overlay
        if overlay is None or not self.place:
            return
        point = int(ev.x), int(ev.y)
        data = mouse_code(GLFW_MOUSE_BUTTON_LEFT, ev.button, ev.action, point, self.last, self.place)
        self.last = point
        if data and not overlay.destroyed:
            overlay.write_to_child(data)

    def frame(self, overlay, data):
        if self.overlay is None:
            return
        if isinstance(data, list) and len(data) == 3 and all(type(i) is int and i >= 0 for i in data) and min(data[:2]) > 0:
            overlay.kitten_result = None  # geometry is never an action
            self.size = data
            self.paint()
        elif data == "text":
            overlay.kitten_result = None
            self.text()

    def text(self):
        """The card has no picture, so it goes on in text, as an ordinary overlay on its own pane."""
        from kitty.fast_data_types import update_window_visibility
        a, w = self.overlay, self.origin
        if a is None or w is None:
            return
        self.focus(a, False)
        self.floats, self.size, self.place, a._kirx_above = False, None, None, False
        if not w.destroyed:
            update_window_visibility(w.os_window_id, w.tab_id, w.id, w.is_visible_in_layout)
        update_window_visibility(a.os_window_id, a.tab_id, a.id, a.is_visible_in_layout)
        a.update_effective_padding()
        if tab := a.tabref():
            tab.relayout()

    def moved(self):
        """The window around the card changed: its reader draws for the new one."""
        a = self.overlay
        if a is not None and not a.destroyed:
            a.write_to_child("\x1bP@kitty-cmd" + json.dumps({"viewport": self.view}) + "\x1b\\")

    def paint(self):
        from kitty.fast_data_types import (set_window_padding, set_window_render_data,
                                          set_window_title_bar_render_data, update_window_visibility)
        a, w = self.overlay, self.origin
        if not self.floats or a is None or w is None or a.destroyed or w.destroyed or not a.is_visible_in_layout:
            return
        ids = a.os_window_id, a.tab_id, a.id
        if getattr(a, "_kirx_title", None):
            set_window_title_bar_render_data(*ids, a._kirx_title.screen, 0, 0, 0, 0)
            a._kirx_title = None
        update_window_visibility(w.os_window_id, w.tab_id, w.id, True)
        view = viewport(a)
        if self.view != view:
            self.view = view
            self.moved()
        update_window_visibility(*ids, bool(self.size))
        if self.size:
            width, height, _, atlas, inset = view[:5]
            area = _central(view)
            if atlas:
                area = max(area[0], atlas), area[1]
            # A bottom-strip Activity anchor is its inside edge. Keep the
            # entire card above the button, including the hints at its foot.
            if self.pointer:
                tm = self.boss.os_window_map.get(a.os_window_id)
                strip = getattr(getattr(tm, "tab_bar", None), "_kirx_strip", None)
                if strip and strip.y and self.pointer[1] == strip.y:
                    height = strip.y
            cw, ch = min(width, self.size[0]), min(height, self.size[1])
            if getattr(a, "_kirx_question", False):
                from kittymux_cards import outer_box
                from kittymux_small import beside
                x, y = beside("pane", outer_box(w.geometry), cw, ch, height, 0)
                # Both copies of the header ink stay clear, as for a page.
                self.pointer = (max(atlas, min(x, width - atlas - cw)), y)
            left, top, ch = menu_place(width, height, cw, ch, self.pointer, self.size[2], atlas, inset,
                                       scale=getattr(self, "menu_scale", view[2]), area=area)
            self.place = (left, top)
            # These spaces only reach the shaders. Pane cards already have
            # the active pane in the atlas. The ordinary outline needs its
            # outer box (bottom-up), tagged with an extra viewport of width.
            spaces = (1, 2, 3, 4)
            if not atlas:
                from kittymux_cards import outer_box
                l, t, r, b = outer_box(w.geometry)
                spaces = width + 1 + l, height - t, r, height - b
            set_window_render_data(*ids, a.screen, left, top, left + cw, top + ch, *spaces, 0, 0, 0, 0)
            set_window_padding(*ids, 0, 0, 0, 0)


class Preview:
    """A render-only layer. No child, focus change, key redirect or PTY resize."""

    def __init__(self, origin, png, rect, cell, viewport_width):
        from base64 import standard_b64encode
        from kitty.fast_data_types import Screen, add_window, mark_os_window_dirty, set_window_render_data, wakeup_main_loop
        left, top, width, height = rect
        osw, tab = origin.os_window_id, origin.tab_id
        wid = add_window(osw, tab, "")
        if not wid:
            raise RuntimeError("missing preview tab")
        self.ids = osw, tab, wid
        self.origin = None
        try:
            self.screen = screen = Screen(None, 1, 1, 0, *cell, wid)
            data = standard_b64encode(png)
            head = b"a=T,N=1,f=100,q=2,C=1,i=1,z=1,c=1,r=1"
            for i in range(0, len(data), 4096):
                more = b"1" if i + 4096 < len(data) else b"0"
                screen.restore_scrollback(b"\x1b_G" + head + b",m=" + more + b";" + data[i:i+4096] + b"\x1b\\")
                head = b"q=2"
            set_window_render_data(*self.ids, screen, left, top, left + width, top + height, *([0] * 8))
            # The cards shader draws headers and gutters over the backbuffer.
            # As in Layer.paint, carry a rectangle in render spaces only. Two
            # viewport widths distinguish a passive preview from a modal.
            header = getattr(origin, "_kirx_header", None)
            if header and not origin.show_title_bar:
                self.origin, self.geometry = origin, origin.geometry
                extra = max(0, self.geometry.top - header[1])  # kitty adds the native header
                self.spaces((2 * viewport_width + left, max(0, top + height - extra), left + width, top))
            mark_os_window_dirty(osw)
            wakeup_main_loop()
        except Exception:
            self.finish()
            raise

    def spaces(self, values):
        from kitty.fast_data_types import set_window_render_data
        w, g = self.origin, getattr(self, "geometry", None)
        if w is not None and g is not None and not w.destroyed and w.geometry is g:
            set_window_render_data(w.os_window_id, w.tab_id, w.id, w.screen, *g[:4], *values, *g.compensatory)

    def finish(self):
        if not self.ids:
            return
        ids, self.ids = self.ids, None
        origin, self.origin = self.origin, None
        self.screen = None
        from kitty.fast_data_types import mark_os_window_dirty, remove_window, wakeup_main_loop
        try:
            remove_window(*ids)
        except Exception:
            pass
        if origin:
            self.origin = origin
            try:
                self.spaces(self.geometry.spaces)
            except Exception:
                pass
            self.origin = None
        try:
            mark_os_window_dirty(ids[0])
            wakeup_main_loop()
        except Exception:
            pass
