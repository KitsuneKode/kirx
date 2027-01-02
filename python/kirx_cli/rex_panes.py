import os
import sys

import kittymux_layout
import kittymux_rexattach
import kittymux_rexclient
import kittymux_rexhost

from . import CLI_PATH
from .rex_context import PaneUnknown, _rex_pane_ctx
from .sockets import _ls, _no_socket, _own_kitty_socket, _run


def _close_local_pane(sock, ctx, bid) -> None:
    close_kid = None
    if ctx["block_id"] == bid and os.environ.get("KITTY_WINDOW_ID", "").isdecimal():
        close_kid = int(os.environ["KITTY_WINDOW_ID"])
    else:
        close_kid = kittymux_rexclient.kitty_rex_map(_ls(sock) or []).get(bid)
    if close_kid is not None:
        _run(["kitty", "@", "--to", sock, "close-window", "--match", f"id:{close_kid}"], 4)


def pane_action(argv: list[str]) -> int:
    sub = argv[0]
    sock = _own_kitty_socket()
    origin = ""
    if sub == "split" and argv[1:2] == ["--from-pane"]:
        if len(argv) < 3 or not argv[2].isascii() or not argv[2].isdecimal():
            return 2
        origin = argv[2]
        argv = [sub, *argv[3:]]
    try:
        ctx = _rex_pane_ctx(sock, origin)
    except PaneUnknown as err:
        if origin:
            return kittymux_rexclient.launch_failed(sock, origin)
        print(f"kirx rex {sub}: {err}", file=sys.stderr)
        return 1
    if origin and not (ctx["session_id"] and ctx["block_id"]):
        return kittymux_rexclient.launch_failed(sock, origin)
    server, sid, wid, bid = None, "", "", ""
    label, direction, undoable, rename_session = "", "horizontal", True, False
    pos = []
    i = 1
    while i < len(argv):
        tok = argv[i]
        if tok == "-S" and i + 1 < len(argv):
            server = argv[i + 1]; i += 2
        elif tok in ("--session", "--session-id") and i + 1 < len(argv):
            sid = argv[i + 1]; i += 2
        elif tok == "--window" and i + 1 < len(argv):
            wid = argv[i + 1]; i += 2
        elif tok == "--block" and i + 1 < len(argv):
            bid = argv[i + 1]; i += 2
        elif tok == "--label" and i + 1 < len(argv):
            label = argv[i + 1]; i += 2
        elif tok == "--dir" and i + 1 < len(argv):
            direction = argv[i + 1]; i += 2
        elif tok == "--no-undo":
            undoable = False; i += 1
        elif tok == "--rename-session":
            rename_session = True; i += 1
        elif tok.startswith("-"):
            print(f"kirx rex {sub}: unknown flag {tok}", file=sys.stderr)
            return 2
        else:
            pos.append(tok); i += 1
    server = server or ctx["server"] or None
    ctx = kittymux_rexhost.pane_context(ctx, server, sid)
    sid, wid, bid = sid or ctx["session_id"], wid or ctx["window_id"], bid or ctx["block_id"]
    if sub == "rename" and not sid:
        print("kirx rex rename: not in a Rex pane (pass --session SESSION)", file=sys.stderr)
        return 2
    theme = kittymux_rexclient.active_theme_args(kittymux_layout.state_dir()) or None
    try:
        use_tok = sub in ("close", "undo-close")
        ctrl, srv = kittymux_rexclient.connect_client(server, use_token=use_tok)
        keep_alive_for_undo = False
        try:
            if sub == "undo-close":
                res = kittymux_rexclient.undo_close(ctrl)
                kittymux_rexclient.clear_undo_mark(srv)
                keep_alive_for_undo = kittymux_rexclient.undo_close_available(srv)
                rsid = str(res.get("session_id") or "")
                if rsid and sock:
                    view = ctrl.call("session.attach", {"session_id": rsid})["view"]
                    opened = kittymux_rexclient.open_workspace_in_kitty(sock, CLI_PATH, srv, view)
                    if opened["failed"]:
                        print(f"kirx rex undo-close: {len(opened['failed'])} pane launch(es) failed", file=sys.stderr)
                        return 1
                print(f"reopened {res.get('block_id') or res.get('window_id') or rsid}")
                return 0
            if not sid:
                sessions_list = ctrl.call("session.list", {}).get("sessions") or []
                if not sessions_list:
                    print(f"kirx rex {sub}: no Rex session found (start one with `kirx rex workspace --new`)", file=sys.stderr)
                    return 1
                sid = sessions_list[0]["session_id"]
            if sub == "new-tab":
                return _new_tab(ctrl, sock, srv, sid, bid, label, theme)
            if sub == "split":
                return _split(ctrl, sock, srv, sid, wid, bid, origin, direction, theme)
            if sub == "close":
                if not bid:
                    print("kirx rex close: not in a Rex-attached pane (pass --block BLOCK_ID)", file=sys.stderr)
                    return 2
                kittymux_rexclient.close_block(ctrl, sid, bid, undoable=undoable)
                keep_alive_for_undo = undoable
                if undoable:
                    kittymux_rexclient.mark_undo_close(srv)
                if sock:
                    _close_local_pane(sock, ctx, bid)
                return 0
            if sub == "rename":
                return _rename(ctrl, sock, sid, wid, pos, label, rename_session)
            if sub == "zoom":
                return _zoom(ctrl, sock, sid, bid)
            if sub == "sync-theme":
                return _sync_theme(srv, sid)
        finally:
            # Non-graceful close keeps the client ID + undo history alive on rex-server for 60s (see Reconnecting spec).
            ctrl.ws.close(graceful=not keep_alive_for_undo)
    except (OSError, ValueError, KeyError, kittymux_rexattach.ProtocolError) as err:
        if origin:
            return kittymux_rexclient.launch_failed(sock, origin)
        print(f"kirx rex {sub}: {err}", file=sys.stderr)
        return 1


def _new_tab(ctrl, sock, srv, sid, bid, label, theme) -> int:
    if not sock:
        return _no_socket("rex new-tab")
    live_cwd = (kittymux_rexclient.query_block_pwd(ctrl, sid, bid) if bid else "") or kittymux_rexhost.folder(srv)
    nwid, nbid = kittymux_rexclient.create_window(ctrl, sid, label=label, cwd=live_cwd, theme=theme)
    kid = kittymux_rexclient.launch_attached_pane(
        sock, CLI_PATH, srv, sid, nwid, nbid,
        location="tab", tab_title=label or "Rex", pane_title=label or "Rex")
    if kid is None:
        kittymux_rexclient.best_effort_close_block(srv, sid, nbid, sock=sock)
        return 1
    print(kid)
    return 0


def _split(ctrl, sock, srv, sid, wid, bid, origin, direction, theme) -> int:
    if not sock:
        return _no_socket("rex split")
    live_cwd = (kittymux_rexclient.query_block_pwd(ctrl, sid, bid) if bid else "") or kittymux_rexhost.folder(srv)
    nbid = kittymux_rexclient.create_split(ctrl, sid, bid or None, direction=direction, cwd=live_cwd, theme=theme)
    loc = "hsplit" if direction == "vertical" else "vsplit"
    pane = origin or os.environ.get("KITTY_WINDOW_ID", "")
    anchor = int(pane) if pane.isdecimal() else None
    kid = kittymux_rexclient.launch_attached_pane(
        sock, CLI_PATH, srv, sid, wid or "", nbid,
        location=loc, pane_title="Rex", anchor_kitty_id=anchor)
    if kid is None:
        return kittymux_rexclient.launch_failed(sock, origin)
    print(kid)
    return 0


def _rename(ctrl, sock, sid, wid, pos, label, rename_session) -> int:
    new_label = " ".join(pos).strip() or label
    if not new_label:
        print("usage: kirx rex rename LABEL [--rename-session] [-S SERVER]", file=sys.stderr)
        return 2
    if rename_session or not wid:
        kittymux_rexclient.rename_session(ctrl, sid, new_label)
    else:
        kittymux_rexclient.rename_window(ctrl, sid, wid, new_label)
        if sock and os.environ.get("KITTY_WINDOW_ID", "").isdecimal():
            _run(["kitty", "@", "--to", sock, "set-tab-title", "--match", f"window_id:{os.environ['KITTY_WINDOW_ID']}", new_label], 4)
    print(new_label)
    return 0


def _zoom(ctrl, sock, sid, bid) -> int:
    if not bid:
        print("kirx rex zoom: not in a Rex-attached pane (pass --block BLOCK_ID)", file=sys.stderr)
        return 2
    zres = kittymux_rexclient.zoom_block(ctrl, sid, bid)
    if sock and os.environ.get("KITTY_WINDOW_ID", "").isdecimal():
        lay = "stack" if zres.get("zoomed") else "splits"
        _run(["kitty", "@", "--to", sock, "goto-layout", "--match", f"window_id:{os.environ['KITTY_WINDOW_ID']}", lay], 4)
    print("zoomed" if zres.get("zoomed") else "unzoomed")
    return 0


def _sync_theme(srv, sid) -> int:
    import kittymux_themes
    cur = kittymux_themes.current_name(kittymux_layout.state_dir())
    th = kittymux_themes.find_theme(cur) if cur else None
    if th is None:
        print("kirx rex sync-theme: no active kirX theme set", file=sys.stderr)
        return 1
    n = kittymux_rexclient.sync_theme_to_session(kittymux_rexattach.Endpoint.parse(srv), sid, th.colors, th.polarity)
    print(f"synced {th.name} to {n} Rex block(s)")
    return 0
