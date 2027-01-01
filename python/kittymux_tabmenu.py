"""The right-click menu of a tab, drawn by kitty itself (kittymux_small). Its rows are kittymux_pages.tab, its picture kittymux_cardpx's
menu, and what a row does kittymux_tabactions: the same three the slower card (palette-kit.py --page tab) uses."""
from __future__ import annotations

import os
from typing import NamedTuple

import kittymux_small as S

STEPS = {"down": 1, "ctrl+n": 1, "ctrl+j": 1, "up": -1, "ctrl+p": -1, "ctrl+k": -1}


class Drawn(NamedTuple):
    png: bytes
    width: int
    height: int
    hits: tuple


def rows(boss, tab) -> list:
    import kittymux_custom
    import kittymux_layout
    import kittymux_pages
    import kittymux_quiet
    muted = kittymux_quiet.load_mutes(kittymux_layout.state_dir(), os.getpid())
    panes = [str(w.id) for w in tab if getattr(w, "overlay_parent", None) is None]
    return kittymux_pages.tab({"id": tab.id, "title": "Tab", "muted": bool(panes) and all(w in muted for w in panes)},
                              kittymux_custom.items(kittymux_layout.state_dir(), tab.id))


def open_menu(boss, origin, tab_id: int, pointer):
    """The overlay window, or None when this kitty cannot draw it and the card's own program has to."""
    tab = boss.tab_for_id(tab_id)
    if tab is None or not pointer:
        return None
    items = rows(boss, tab)

    class Menu(S.Small):
        kind = "tab"
        colors, index = S.palette(), 0

        def __init__(self, boss, origin, overlay, view):
            super().__init__(boss, origin, overlay, view, pointer)

        def render(self, room, scale):
            import kittymux_cardpx as CP
            card = CP.render(items, "", self.index, 0, self.colors, *room, scale, menu=True, resources=S.resources(),
                             hot=self.hot, pressed=self.pressed if self.hot == self.pressed else None)
            return Drawn(card.png, card.width, card.height, tuple((0, y0, card.width, y1, i) for y0, y1, i in card.hits))

        def key(self, name):
            if name in ("escape", "ctrl+c"):
                self.close()
            elif name == "enter":
                self.choose(self.index)
            elif name in STEPS:
                self.hot = self.pressed = None
                self.index = (self.index + STEPS[name]) % len(items)
                self.draw()

        def choose(self, target):
            action = items[target]["action"]
            if not action:
                self.draw()                     # one of yours that cannot run: its row is dim
                return
            # Once the overlay is gone, so that closing it cannot undo a change of focus.
            self.overlay.actions_on_removal.append(lambda *_: act(boss, action, origin.id))
            self.close()

    return S.open_over(boss, origin, "tab", Menu)


def act(boss, action: dict, origin_id: int) -> None:
    if action.get("op") == "custom":
        import json
        cli = os.path.join(os.path.dirname(os.path.dirname(os.path.realpath(__file__))), "bin", "kittymux")
        boss.run_background_process([cli, "act", json.dumps(action)], env={"KITTY_WINDOW_ID": str(origin_id)})
        return
    import kittymux_tabactions
    do = "focus" if action.get("op") == "focus-tab" else str(action.get("do"))
    kittymux_tabactions.run(boss, do, int(action["tab"]), target_window_id=origin_id)
