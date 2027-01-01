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
    cwd = origin.get_cwd_of_child() or origin.child.cwd or ""
    if tool:
        cwd = getattr(origin, "_kirx_repo", None) or root(cwd)
        if not cwd:
            floats.notice(origin, "Open a Git checkout first")
            return False
    key = session, cwd if tool else None
    for w in tuple(boss.window_id_map.values()):
        if getattr(w, "_kirx_drawer", None) != key or not w.tabref():
            continue
        if getattr(w, "_kirx_min", None):
            w._kirx_edge = kind
            return floats.show(boss, w.id)
        if floats._is_float_os(boss, w.os_window_id):
            # Park the same group in its home tab. It now has a restore
            # row and participates in the normal close confirmation.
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
