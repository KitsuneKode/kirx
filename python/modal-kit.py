# Opens the card (palette-kit.py) on one page, above this tab, remembering the pane you were in. The same key again closes it;
# another page's key replaces it. A no-UI kitten: it runs inside kitty.
#   kitten modal-kit.py [palette|activity|usage|settings|keys|themes|goto|forwards|tab ID] [--rex-detail HOST ID]
import json
import os
import subprocess
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


def _paths() -> str:
    here = os.path.dirname(os.path.realpath(_paths.__code__.co_filename))
    for d in (os.environ.get("KITTY_CONFIG_DIRECTORY") or os.path.expanduser("~/.config/kitty"), here):
        if d and d not in sys.path:
            sys.path.insert(0, d)
    return here


def _colors() -> str:
    """kitty's colours as the card wants them, so it need not ask for them."""
    from kitty.fast_data_types import get_options
    from kitty.rgb import color_as_int
    import kittymux_theme as T
    o = get_options()
    return json.dumps(T.colors_from_options(o, color_as_int(o.background), color_as_int))


def _font_pt() -> str:
    try:
        from kitty.fast_data_types import get_options
        pt = getattr(get_options(), "font_size", 0)
        return str(float(pt)) if pt and pt > 0 else ""
    except Exception:
        return ""


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    here = _paths()
    import kittymux_modal as M

    args = [str(a) for a in args or []]
    if "--listeners" in args:                                  # the card asks what this kitty forwards; nothing opens
        import kittymux_ports
        return json.dumps(kittymux_ports.snapshot(boss))
    kind = next((a for a in reversed(args) if a in M.PAGES), "palette")
    extra = ("--page", kind)
    pointer = None
    if "--pointer" in args:
        i = args.index("--pointer")
        if len(args) >= i + 3 and all(a.isdigit() for a in args[i+1:i+3]):
            pointer = tuple(map(int, args[i+1:i+3]))
        del args[i:i+3]
    if "tab" in args[:-1] and args[-1].isdigit():             # a right-click on that tab in the sidebar
        kind, extra = "tab", ("--page", "tab", "--tab", args[-1])
    requested = M.word_after(args, "--request-pane")
    if requested.isdigit() and int(requested) in boss.window_id_map:
        kind, extra = "request", ("--page", "request", "--request-pane", requested)
    if "--rex-detail" in args:
        from kittymux_palette import validate_action
        host, sid = (args[args.index("--rex-detail") + 1:] + ["", ""])[:2]
        if validate_action({"op": "rex-session", "host": host, "id": sid}) is None:
            return
        extra = ("--rex-detail", host, sid)
    origin = boss.window_id_map.get(target_window_id) or boss.active_window
    tab = origin.tabref() if origin is not None else None
    if tab is None:
        return
    if "--dialog" in args:                                     # kirx ask, kirx pick or an approval: one question for this pane
        _open(boss, here, origin, origin, ("--origin", str(origin.id), "--colors", _colors(), "--dialog", M.word_after(args, "--dialog")), None, True)
        return
    if getattr(origin, "_kirx_find", False) and origin.overlay_parent is not None:
        M.replace_reader(boss, origin, origin.overlay_parent, os.path.join(here, "modal-kit.py"), tuple(args[1:]))
        return
    if origin.overlay_parent is not None and M.modal_kind_of(origin) in M.KINDS:
        # The card of a text window covers the largest pane, not always yours.
        # It was told whose card it is, and its replacement keeps that pane.
        origin = boss.window_id_map.get(M.origin_of(origin)) or origin
    # Keep the same reader, origin and search anchor across page chords.
    # A pointer menu owns a different placement and cannot host a page.
    plan = None
    for window in tab:
        if getattr(window, "_kirx_question", False):
            if origin in (window, window.overlay_parent):
                return                                         # it waits for an answer, and Escape is one
            continue
        if getattr(window, "_kirx_above", False):
            # A page just asked for counts as open before the reader says so.
            current = getattr(window, "_kirx_page", None) or M.modal_kind_of(window)
            page = M.ALIAS.get(kind, kind)
            if hasattr(window, "_kirx_reopen"):
                # Removal is asynchronous. An additional key before it
                # completes toggles the pending page, never the dying child.
                window._kirx_reopen = None if window._kirx_reopen == kind else kind
                return
            if current not in M.SMALL and current != page and extra == ("--page", kind):
                window._kirx_page = page
                if tab.active_window is not window:            # you moved to another pane with the card still open
                    tab.set_active_window(window)
                window.write_to_child("\x1bP@kitty-cmd" + json.dumps({"page": kind}) + "\x1b\\")
                return
            origin = window.overlay_parent or origin
            if current == page and extra == ("--page", kind):
                plan = {"action": "toggle", "close": [window.id]}
            break
    plan = plan or M.modal_plan(list(tab), origin.id, kind)
    for wid in plan.get("close") or []:
        window = boss.window_id_map.get(int(wid))
        if window is not None:
            if getattr(window, "_kirx_above", False) and plan["action"] == "toggle":
                window._kirx_reopen = None

                def removed(reader):
                    page = reader._kirx_reopen
                    if page in M.PAGES and tab.active_window is origin and boss.active_tab is tab:
                        boss.run_kitten_with_metadata(os.path.join(here, "modal-kit.py"), args=(page,), window=origin)

                window.actions_on_removal.append(removed)
            boss.mark_window_for_close(window)
    if plan.get("action") != "open":
        return
    host = boss.window_id_map.get(plan["host"]) or origin
    font_pt = _font_pt()
    words = ("--origin", str(plan["origin"]), "--colors", _colors(), *(("--font-pt", font_pt) if font_pt else ()), *extra)
    pane = boss.window_id_map.get(plan["origin"])
    if kind == "tab":
        import kittymux_tabmenu
        if kittymux_tabmenu.open_menu(boss, pane, int(extra[-1]), pointer):
            return
    if kind == "tab" and (about := boss.tab_for_id(int(extra[-1]))):
        import kittymux_tabactions
        words += ("--row-window", str(about.os_window_id))
        if wid := kittymux_tabactions.row_pane(about.os_window_id, about.id, pointer):
            words += ("--row-pane", str(wid))
    _open(boss, here, pane, host, words, pointer)


def _open(boss, here, pane, host, words, pointer, question=False):
    """The card over `pane`, or as an ordinary overlay of `host`."""
    import kittymux_above
    kit = os.path.join(here, "palette-kit.py")
    if pane and kittymux_above.launch(boss, pane, kit, words, pointer, question):
        return
    sock = getattr(boss, "listening_on", "") or ""
    if not sock:
        boss.run_kitten_with_metadata(kit, args=words, window=host)
        return
    proc = subprocess.Popen(["kitty", "@", "--to", sock, "kitten", "--match", f"id:{host.id}", kit, *words], stdin=subprocess.DEVNULL,
                            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL, start_new_session=True)
    try:
        import kittymux_scan
        kittymux_scan.track_child(proc)
    except Exception:
        pass
