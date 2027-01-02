"""Drawn sidebar rows and their actions inside kitty. A hit carries both tab and pane identity."""
import os
import time

import kittymux_agents
import kittymux_pxbar


def mutes(state_dir) -> frozenset:
    """The muted windows of this kitty (`kittymux mute`), read once per pass: a muted agent stays listed, never needs you."""
    try:
        import kittymux_quiet
        return frozenset(kittymux_quiet.load_mutes(state_dir, os.getpid()))
    except Exception:
        return frozenset()


def activity_rows(tab, pal, boss, panes, base, read, row):
    live = boss.tab_for_id(tab.tab_id)
    rows = []
    if live is not None:
        active = base(live.active_window)
        for w in kittymux_pxbar._panes(live):
            entry = panes.get(str(w.id), {})
            if kittymux_agents.fresh_verdict(entry, time.monotonic()) or any(kittymux_agents.agent_in(c) for c in kittymux_pxbar.commands(w, read)):
                rows.append(row(tab, pal, pane=w, selected=w is active))
    return rows or [row(tab, pal)]


def attached_rows(boss, rows, hosts):
    """A viewer in this OS window takes the place of its Rex row, never another server's."""
    import kittymux_rexclient as client
    servers = {client._norm_socket(h.endpoint): h.id for h in hosts if h.endpoint}
    attached = {}
    for row in rows:
        tab = boss.tab_for_id(row.tab_id)
        if tab is None:
            continue
        for window in tab:
            uv = getattr(window, "user_vars", None) or {}
            if not uv.get(client.VAR_BLOCK):
                continue
            server = uv.get(client.VAR_SERVER)
            host = servers.get(client._norm_socket(server)) if server else "local"
            if host and uv.get(client.VAR_WINDOW):
                attached.setdefault((host, uv.get(client.VAR_SESSION), uv[client.VAR_WINDOW]), row)
    return attached


def click(tm, x, y, action):
    """Consume controls and pane releases. Let kitty see the press that arms a tab drag."""
    import kittymux_barsize as BS
    import kittymux_tabactions as actions
    from kitty.fast_data_types import GLFW_PRESS, GLFW_RELEASE, get_boss
    osw = tm.os_window_id
    if action == GLFW_PRESS:
        BS._S.px_down = None
    if not kittymux_pxbar.active(osw):
        return False
    if action == GLFW_PRESS:
        target = kittymux_pxbar.close_hit(osw, x, y)
        if BS._in_divider(tm, x) and not (target and kittymux_pxbar.rail(osw)):
            return False
        band = kittymux_pxbar.band_at(osw, x, y)
        if target:
            BS._S.px_down = ("close", target)
            return True
        if band is not None and getattr(band, "pane", 0):
            BS._S.px_down = ("pane", (osw, band.tab_id, band.pane, band.request))
            return False
        if band is not None and band.kind == "rex-session":
            BS._S.px_down = ("rex-session", (osw, band.rex_session))
            return True
        if band is not None and band.kind == "group":
            BS._S.px_down = ("group", band.project)
            return True
        if band is not None and band.kind in ("up", "down"):
            BS._S.px_down = ("page", band.kind)
            return True
        if band is not None and band.kind == "act":
            BS._S.px_down = ("act", band.project)
            return True
        return False
    if action == GLFW_RELEASE and getattr(BS._S, "px_down", None):
        kind, what = BS._S.px_down
        BS._S.px_down = None
        if kind == "close" and kittymux_pxbar.close_hit(osw, x, y) == what:
            import sys
            fdt = sys.modules["kitty.fast_data_types"]
            now = time.monotonic()
            last_osw, last_target, at, px, py = getattr(BS._S, "last_cross", (0, None, 0, 0, 0))
            interval = getattr(fdt, "get_click_interval", lambda: 0.5)()
            # A double click still belongs to the first row, even after it slides away.
            if osw == last_osw and last_target != what and now - at <= interval and (x - px)**2 + (y - py)**2 < 25:
                return True
            BS._S.last_cross = osw, what, now, x, y
            tid, wid = (what[1], what[2]) if isinstance(what, tuple) else (what, 0)
            if wid:
                actions.close_pane(get_boss(), osw, tid, wid)
            else:
                kittymux_pxbar.close_tab(get_boss(), tid)
        elif kind == "pane":
            from kitty.fast_data_types import get_tab_being_dragged, set_tab_being_dragged
            BS._S.tap = None
            if get_tab_being_dragged()[1]:
                return False  # kitty owns the drop
            set_tab_being_dragged()
            band = kittymux_pxbar.band_at(osw, x, y)
            if (band and band.kind == "tab" and (osw, band.tab_id, band.pane, band.request) == what
                    and not kittymux_pxbar.close_hit(osw, x, y)):
                boss = get_boss()
                pane = actions.live_pane(boss, osw, band.tab_id, band.pane)
                if pane and band.request:
                    kit = os.path.join(os.path.dirname(os.path.realpath(__file__)), "modal-kit.py")
                    boss.run_kitten_with_metadata(kit, args=("activity", "--request-pane", str(pane.id)),
                                                  window=tm.active_tab.active_window)
                elif pane:
                    tab = pane.tabref()
                    tm.set_active_tab(tab)
                    tab.set_active_window(pane)
        elif kind == "rex-session":
            band = kittymux_pxbar.band_at(osw, x, y)
            window = tm.active_tab.active_window if tm.active_tab is not None else None
            if band is not None and band.kind == kind and (osw, band.rex_session) == what and window is not None:
                host, sid = band.rex_session
                root = os.path.dirname(os.path.dirname(os.path.realpath(__file__)))
                kit = os.path.join(root, "python", "modal-kit.py")
                get_boss().run_kitten_with_metadata(kit, args=("palette", "--rex-detail", host, sid), window=window)
        elif kind == "group":
            band = kittymux_pxbar.band_at(osw, x, y)
            if band is not None and band.kind == "group" and band.project == what:
                if kittymux_pxbar.by_activity() and any(g.project == what and not g.heading for g in kittymux_pxbar.drawn_groups(osw) or ()):
                    kittymux_pxbar.toggle_section(osw, what)
                else:
                    kittymux_pxbar.toggle_group(what, osw)
                tm.mark_tab_bar_dirty()
        elif kind == "page":
            band = kittymux_pxbar.band_at(osw, x, y)
            if band is not None and band.kind == what:
                kittymux_pxbar.page(osw, -1 if what == "up" else 1)
                tm.mark_tab_bar_dirty()
        elif kind == "act":
            band = kittymux_pxbar.band_at(osw, x, y)
            if band is not None and band.kind == "act" and band.project == what:     # released on the same control
                BS._px_action(tm, what)
        return True
    return False
