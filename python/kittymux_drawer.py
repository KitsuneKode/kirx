"""Session-local scratch terminals and a fixed repository tool, using OS floats."""
from __future__ import annotations

import os
import shutil

KINDS = ("right", "bottom", "lazygit")


def scope(w):
    return getattr(w, "_kirx_scope", None) or (
        ("session", w.effective_session_name) if getattr(w, "effective_session_name", "")
        else ("window", getattr(w, "_kirx_main", None) or w.os_window_id))


def root(cwd):
    import kittymux_git
    repo = kittymux_git.info(cwd)
    return repo.top if repo else None


def place(parent, kind):
    from kittymux_float import placement
    x, y, width, height = parent
    if kind == "right":
        w = min(width, max(440, round(width * .38)))
        return x + width - w, y, w, height
    if kind == "bottom":
        h = min(height, max(240, round(height * .38)))
        return x, y + height - h, width, h
    return placement(parent, share=(.8, .8))


def toggle(boss, origin, kind):
    import kittymux_float as floats
    if kind not in KINDS or not origin or not origin.tabref():
        return False
    from kitty.constants import version
    import kittymux_minimise
    if tuple(version)[:3] != (0, 51, 1) or not kittymux_minimise.install():
        floats.notice(origin, "Drawers require kitty 0.51.1")
        return False
    session = scope(origin)
    tool = kind == "lazygit"
    from kittymux_cards import foreground
    if tool:
        cwd = getattr(origin, "_kirx_repo", None) or root(foreground(origin.child)[1])
        if not cwd:
            floats.notice(origin, "Open a Git checkout first")
            return False
    key = session, cwd if tool else None
    for w in tuple(boss.window_id_map.values()):
        if getattr(w, "_kirx_drawer", None) != key or not w.tabref():
            continue
        if getattr(w, "_kirx_parked", None):
            w._kirx_edge = kind
            return reveal(boss, w)
        if getattr(w, "_kirx_min", None):
            w._kirx_edge = kind
            return floats.show(boss, w.id)
        if floats._is_float_os(boss, w.os_window_id):
            # A reader makes minimise asynchronous. Retry the whole edge
            # change after its removal or the late minimise hides the drawer.
            if w._kirx_edge != kind:
                tab = w.tabref()
                group = tab.windows.group_for_window(w)
                if group and kittymux_minimise.dismiss_before_minimise(
                        boss, tab, group, w, lambda: toggle(boss, w, kind)):
                    return True
            if not floats.minimise(boss, w):
                return False
            if w._kirx_edge == kind:
                return True
            w._kirx_edge = kind
            return floats.show(boss, w.id)
        # Put back or restored as a split via focus. Keep its running job.
        w._kirx_edge = kind
        return floats.float_window(boss, w)

    home = floats._destination(boss, origin) if floats._is_float_os(boss, origin.os_window_id) else origin.tabref()
    if not tool:
        cwd = foreground(origin.child)[1]
    if not home or not os.path.isabs(cwd) or not os.path.isdir(cwd):
        floats.notice(origin, "Open a local folder first")
        return False
    args = ["launch", "--type=os-window", f"--os-window-class={floats.FLOAT_CLASS}",
            f"--var={floats.HOME_VAR}={home.id}", f"--cwd={cwd}"]
    if tool:
        binary = shutil.which("lazygit")
        if not binary:
            floats.notice(origin, "Install lazygit to open it here")
            return False
        args.append(binary)
    plan = floats.prepare(os.getpid())
    if plan and not plan.get("parent"):
        # An invocation inside the session's other float has no active
        # main window. Use the last known parent of that float only.
        plan["parent"] = getattr(origin, "_kirx_parent", None)
    wid = boss.call_remote_control(origin, tuple(args))
    w = boss.window_id_map.get(int(wid or 0))
    if not w:
        return False
    w._kirx_scope, w._kirx_drawer, w._kirx_edge = session, key, kind
    w._kirx_repo = cwd if tool else None
    w._kirx_main = home.os_window_id
    w._kirx_parent = plan.get("parent")
    floats.place_later(os.getpid(), plan, kind)
    return True


def standalone(tm, w):
    """Never hide a second program or an overlay along with the drawer."""
    return len(tm) == 1 and list(next(iter(tm))) == [w]


def parked(tab):
    return tuple(getattr(tab, "_kirx_drawers", {}).values())


def forget(w):
    home = getattr(w, "_kirx_parked", None)
    if home is not None:
        w._kirx_parked = None
        home._kirx_drawers.pop(w.id, None)
        home.mark_tab_bar_dirty()


def hide(boss, w):
    """Keep the mapped-once OS window, its grid and its renderer together."""
    import kittymux_float as floats
    import time
    if not getattr(w, "_kirx_drawer", None) or not install():
        return False
    from kitty.fast_data_types import toggle_os_window_visibility
    home = floats._home_tab(boss, w)
    if home is None or not standalone(boss.os_window_map[w.os_window_id], w):
        return False
    focused = getattr(boss, "active_window", None) is w
    if not toggle_os_window_visibility(w.os_window_id, False):
        return False
    w._kirx_parked = home
    w._kirx_min_order = time.monotonic_ns()
    vars(home).setdefault("_kirx_drawers", {})[w.id] = w
    home.mark_tab_bar_dirty()
    if focused and home.active_window:
        boss.set_active_window(home.active_window, switch_os_window_if_needed=True)
    return True


def reveal(boss, w, focus=True):
    from kitty.fast_data_types import toggle_os_window_visibility
    import kittymux_float as floats
    # An empty home tab is false when its last shell exits.
    if getattr(w, "_kirx_parked", None) is None:
        return False
    plan = floats.prepare(os.getpid()) if focus else {}
    if plan and not plan.get("parent"):
        plan["parent"] = getattr(w, "_kirx_parent", None)
    toggle_os_window_visibility(w.os_window_id, True)
    forget(w)
    if focus:
        boss.set_active_window(w, switch_os_window_if_needed=True)
        floats.place_later(os.getpid(), plan, w._kirx_edge)
    return True


def destroy_window(original):
    # Window.as_launch_command excludes any pane with actions_on_removal,
    # even a visible shell that was hidden and restored an hour ago.
    def destroy(w, *args, **kwargs):
        try:
            forget(w)
        finally:
            original(w, *args, **kwargs)
    return destroy


def destroy_tab(original):
    def destroy(tab, *args, **kwargs):
        if getattr(tab, "_kirx_drawers", None):
            from kitty.fast_data_types import get_boss
            boss = get_boss()
            if boss and not boss.shutting_down and not boss.is_quitting:
                # The last shell exited, without an explicit close request.
                # Never leave the only way back in a vanished tab.
                for w in parked(tab):
                    reveal(boss, w, focus=False)
        return original(tab, *args, **kwargs)
    return destroy


def install():
    try:
        from kitty.boss import Boss
        from kitty.tabs import Tab
        from kitty.window import Window
        from kitty.fast_data_types import toggle_os_window_visibility
        from kittymux_barsize import _hook
        return (callable(toggle_os_window_visibility) and callable(getattr(Tab, "destroy", None))
                and callable(getattr(Boss, "set_active_window", None))
                and _hook(Tab, "destroy", destroy_tab) and _hook(Window, "destroy", destroy_window))
    except (ImportError, AttributeError):
        return False
