"""The right-click menu of a tab, drawn by kitty itself (kittymux_small). Its rows are kittymux_pages.tab, its picture kittymux_cardpx's
menu, and what a row does kittymux_tabactions: the same three the slower card (palette-kit.py --page tab) uses."""
from __future__ import annotations

import os
from typing import NamedTuple

import kittymux_small as S
import kittymux_tabactions as actions
from kittymux_pages import menu_items

PICK_BYTES = 1 << 20       # both decoded RGBA images together, only while the menu is open
STEPS = {"down": 1, "ctrl+n": 1, "ctrl+j": 1, "up": -1, "ctrl+p": -1, "ctrl+k": -1}


class Drawn(NamedTuple):
    png: bytes
    width: int
    height: int
    hits: tuple


def rows(boss, tab, *, pane=None) -> list:
    """Compose tab and pane menus here. Add new groups before the destructive actions."""
    import kittymux_custom
    import kittymux_layout
    import kittymux_pages
    import kittymux_quiet
    import kittymux_scan
    mine = kittymux_custom.items(kittymux_layout.state_dir(), tab.id)
    if pane is not None:
        import kittymux_float
        tm = boss.os_window_map[tab.os_window_id]
        floating = getattr(tm, "wm_class", "") == kittymux_float.FLOAT_CLASS
        several = len(actions._live_windows(boss, tab)) > 1
        return kittymux_pages.sidebar_menu(dict(id=tab.id, title="Pane", floating=floating, folder=actions.folder(pane),
                                                float=floating or several or len(tm) > 1,
                                                zoom=several and tab.current_layout.name == "splits"), pane=True, mine=mine)
    muted = kittymux_quiet.load_mutes(kittymux_layout.state_dir(), os.getpid())
    panes = [str(w.id) for w in tab if getattr(w, "overlay_parent", None) is None]
    rt = kittymux_scan._RT
    unread = any(wid in getattr(rt, "unread", ()) or rt.verdicts.get(wid, {}).get("state") == "done" for wid in panes)
    others = len(boss.os_window_map[tab.os_window_id]) > 1
    return kittymux_pages.tab(dict(id=tab.id, title="Tab", muted=bool(panes) and all(w in muted for w in panes),
                                   unread=unread, folder=actions.folder(actions._pane(boss, tab)),
                                   others=others, detach=others and hasattr(boss, "_move_tab_to")), mine)


def jump(items, index, letter):
    for step in range(1, len(items) + 1):
        i = (index + step) % len(items)
        if items[i]["title"].casefold().startswith(letter.casefold()):
            return i
    return index


def open_tab(boss, tm, tab_id, x, y):
    if tm.active_tab and (window := tm.active_tab.active_window):
        # The ordinary case needs no reader, colour serialisation or kitten dispatch.
        # Leave replacement of an existing overlay to the modal coordinator.
        if getattr(window, "overlay_parent", None) is None and open_menu(boss, window, tab_id, (int(x), int(y))):
            return
        kit = str(actions.ROOT / "python" / "modal-kit.py")
        boss.run_kitten_with_metadata(kit, args=("tab", str(tab_id), "--pointer", str(int(x)), str(int(y))), window=window)


def open_menu(boss, origin, tab_id: int, pointer):
    """Entry for the sidebar, rail and top bar. No focus change until an action is picked."""
    tab = boss.tab_for_id(tab_id)
    if tab is None or not pointer or origin is None or tab.os_window_id != origin.os_window_id:
        return None
    tm = boss.os_window_map[tab.os_window_id]
    others = tuple(t.id for t in tm if t is not tab)
    wid = actions.row_pane(tm.os_window_id, tab_id, pointer)
    pane = boss.window_id_map.get(wid) if wid else actions._pane(boss, tab)

    def choose(do, anchor):
        if boss.tab_for_id(tab_id) is not tab or tab.os_window_id != tm.os_window_id:
            return
        if do == "others":
            actions.ask_tabs(boss, tm.os_window_id, others, other=True, anchor=anchor)
        elif do == "close" and wid:
            actions.close_pane(boss, tm.os_window_id, tab_id, wid, "right-click it and choose Close")
        elif do == "close":
            import kittymux_ask
            import kittymux_pxbar as px
            # A tab may have more than one activity row. Anchor at the row that opened the menu.
            hit = px.band_at(tm.os_window_id, *pointer)
            box = (0, hit.y0, px._S.windows[tm.os_window_id]["right"], hit.y1) if hit and hit.tab_id == tab_id else None
            kittymux_ask.ask_close(boss, [tab_id], box, again="right-click it and choose Close", menu=True)
        elif do not in ("split", "down", "copy") or pane in actions._live_windows(boss, tab):
            actions.run(boss, do, tab_id, target_window_id=pane.id if pane else None)
    items = rows(boss, tab)
    if wid:
        # A pane close must never advertise the shortcut that closes the entire tab.
        for item in items:
            if item["action"].get("do") == "close":
                item.update(title="Close pane", right=actions.shortcuts().get("close-pane", ""))
    return _open(boss, origin, pointer, items, choose)


def open_pane(boss, tm, pane, pointer):
    import kittymux_cards
    import kittymux_float
    tab = tm.active_tab
    if not pane or pane.tabref() is not tab:
        return
    items = rows(boss, tab, pane=pane)

    def choose(do, anchor):
        if tm.active_tab is not tab or boss.window_id_map.get(pane.id) is not pane or pane.tabref() is not tab:
            return
        if do == "copy":
            actions.copy_folder(pane)
        elif do == "minimise":
            from kitty.fast_data_types import toggle_os_window_visibility
            for t in tm:
                for w in t:
                    w.set_user_var(kittymux_float.MIN_VAR, "1")
            toggle_os_window_visibility(tm.os_window_id, False)
        else:
            tab.set_active_window(pane)
            if do in ("split", "down"):
                actions.split_pane(boss, pane, auto=False, down=do == "down")
            else:
                kittymux_cards.activate(tab, pane, "close" if do == "close-pane" else do)
    return _open(boss, tab.active_window, pointer, items, choose, pane=pane)


def open_bar(boss, tm, project, pointer):
    import kittymux_barsize as bs
    import kittymux_pxbar as px
    import kittymux_scan
    origin, osw = S.under(tm.active_tab.active_window), tm.os_window_id
    if project is None:
        items = menu_items("Sidebar", 0, [
            [("New tab", "new"), ("New agent…", "agent")],
            [("Group by activity", "activity"), ("Compact", "collapse")],
        ])
        checked = {"activity": px.by_activity(), "collapse": px.is_rail(osw)}
        for item in items:
            item["checked"] = checked.get(item["action"]["do"], False)
        return _open(boss, origin, pointer, items, lambda do, anchor: bs._px_action(tm, do))
    group = next((g for g in px.drawn_groups(osw) or () if g.project == project and not g.heading), None)
    if not group or px.by_activity():
        return
    ids = group.members or tuple(r.tab_id for r in group.rows)
    path = next((path for tid in ids if (tab := boss.tab_for_id(tid)) and
                 (path := actions.folder(actions._pane(boss, tab)))), "")
    items = menu_items("Project", 0, [
        [path and ("New tab here", "here"), ("Unfold" if group.hidden else "Fold", "fold")],
        [ids and ("Close all", "all")],
    ])

    def choose(do, anchor):
        if do == "fold":
            px.fold_project(osw, project, not group.hidden)
            kittymux_scan.refresh_bar(tm)
        elif do == "here" and boss.window_id_map.get(origin.id) is origin:
            px.fold_project(osw, project, False)
            boss.call_remote_control(origin, ("launch", "--type=tab", f"--cwd={path}"))
        elif do == "all":
            actions.ask_tabs(boss, osw, ids, anchor=anchor)
    return _open(boss, origin, pointer, items, choose)


def _open(boss, origin, pointer, items, perform, *, pane=None):
    def after(action, rect):
        if action["op"] != "custom":
            perform(action["do"], rect)
            return
        import json
        tab = boss.tab_for_id(action["tab"])
        if not tab or tab.os_window_id != origin.os_window_id or boss.window_id_map.get(origin.id) is not origin:
            return
        if pane is not None:
            if pane not in actions._live_windows(boss, tab):
                return
            action = dict(action, window=pane.id)
        boss.run_background_process([str(actions.ROOT / "bin/kittymux"), "act", json.dumps(action)],
                                    env={"KITTY_WINDOW_ID": str(origin.id)})


    class Menu(S.Small):
        kind = "tab"
        index = 0
        labels = tuple(it["title"] for it in items)

        def __init__(self, boss, origin, overlay, view):
            self.picks, self.signature, self.visible = {}, None, 1
            super().__init__(boss, origin, overlay, view, pointer)

        def paint(self):
            if self.size and not self.over and not self.overlay.destroyed and self.colors != S.palette():
                self.draw()
            else:
                super().paint()

        def show(self, room, scale):
            # The stand-in owns this entire screen. Keep only image IDs and geometry in Python.
            self.colors = S.palette()
            signature = self.grid, self.view, scale, self.colors, repr(items), S.resources()
            send = self.overlay.screen.restore_scrollback
            if self.signature != signature or self.pressed is not None:
                if self.picks:
                    send(b"\x1b_Ga=d,d=I,i=2,q=2;\x1b\\")
                self.picks.clear()
                self.signature = signature
                self.visible = 1
            if self.index in self.picks:
                image, card = self.picks[self.index]
                if image != self.visible:
                    cols, rows = self.grid
                    send(f"\x1b[H\x1b_Ga=d,d=i,i={self.visible},q=2;\x1b\\\x1b_Ga=p,i={image},p=1,q=2,C=1,z=1,c={cols},r={rows};\x1b\\".encode())
                    self.visible = image
                return card
            card = self.render(room, scale)
            if self.picks and self.size and self.size[:2] != [card.width, card.height]:
                send(b"\x1b_Ga=d,d=I,i=2,q=2;\x1b\\")
                self.picks.clear()
            image = 3 - self.visible if self.picks else 1
            if self.picks:
                send(b"\x1b_Ga=d,d=i,i=%d,q=2;\x1b\\" % self.visible)
            send(S.picture(card.png, *self.grid, 1, image))
            self.visible = image
            if self.pressed is None and 8 * card.width * card.height <= PICK_BYTES:
                self.picks = {i: pair for i, pair in self.picks.items() if pair[0] != image}
                self.picks[self.index] = image, card._replace(png=b"")
            return card

        def leave(self):
            # Kitty frees both images with the overlay. Keep the last one visible until then.
            self.picks.clear()
            self.signature = None

        def render(self, room, scale):
            import kittymux_cardpx as CP
            card = CP.render(items, "", self.index, 0, self.colors, *room, scale, menu=True, resources=S.resources(),
                             hot=self.hot, pressed=self.pressed if self.hot == self.pressed else None)
            return Drawn(card.png, card.width, card.height, tuple((0, y0, card.width, y1, i) for y0, y1, i in card.hits))

        def hover(self, target):
            """One lit row, moved by the pointer and by the keys alike. Nothing here ends work or runs something new without its own question."""
            was = self.hot, self.index
            self.hot = target
            if isinstance(target, int):
                self.index = target
            return was[1] != self.index or self.pressed is not None and was[0] != target

        def key(self, name):
            if name in ("escape", "ctrl+c"):
                self.close()
            elif name == "enter":
                self.choose(self.index)
            elif name in STEPS or len(name) == 1 and name.isalpha():
                self.hot = self.pressed = None
                self.index = (self.index + STEPS[name]) % len(items) if name in STEPS else jump(items, self.index, name)
                self.draw()

        def choose(self, target):
            action = items[target]["action"]
            if not action:
                self.draw()                     # one of yours that cannot run: its row is dim
                return
            # Once the overlay is gone, so that closing it cannot undo a change of focus.
            left, top = self.place
            rect = (left, top, left + self.size[0], top + self.size[1])
            self.overlay.actions_on_removal.append(lambda *_: after(action, rect))
            self.close()

    overlay = S.open_over(boss, origin, "tab", Menu)
    if overlay:
        from kitty.fast_data_types import mark_os_window_dirty, wakeup_main_loop
        mark_os_window_dirty(origin.os_window_id)
        wakeup_main_loop()
    return overlay


def target_at(tm, x, y):
    """What the pointer names on both press and release. The terminal never goes through here."""
    import kittymux_pxbar as px
    osw = tm.os_window_id
    if not px.active(osw):
        tid = tm.tab_bar.tab_id_at(int(x), int(y))
        return ("tab", tid) if tid > 0 else None
    band = px.band_at(osw, x, y)
    if band is None:
        return "bar", None
    if band.kind == "group" and not px.by_activity():
        return "bar", band.project
    if band.kind == "tab":
        return ("tab", band.tab_id, band.pane) if getattr(band, "pane", 0) else ("tab", band.tab_id)
