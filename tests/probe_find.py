"""Report counts only, never the text of a terminal or a search."""
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, target_window_id, boss):
    if args[1] == "fixture":
        # Inspect the actual PTYs independently of Page/search. Written to
        # the PTY does not imply consumed by kitty. A resize during the
        # 10k-line burst can also wrap the archive out of scrollback.
        counts = []
        for wid in (1, 2, 3):
            s = boss.window_id_map[wid].screen
            visible = "\n".join(str(s.line(y)) for y in range(s.lines))
            if wid == 2:
                complete = not s.is_main_linebuf() and "8 tests passed" in visible
            else:
                complete = s.is_main_linebuf() and "Review notes" in visible
            if not complete:
                return f"waiting for pane {wid}"
            archive = sum("stats archive" in str(s.historybuf.line(i))
                          for i in range(s.historybuf.count)) if wid != 2 else 0
            counts.append(f"{archive}+{visible.lower().count('stats')}")
        return " ".join(counts)
    if args[1] == "geometry":
        from kitty.fast_data_types import cell_size_for_window
        win = boss.window_id_map[1]
        cw, ch = cell_size_for_window(win.os_window_id)
        g = win.geometry
        return f"{g.left} {g.bottom-win.screen.lines*ch} {g.right} {cw} {ch}"
    if args[1] == "shown":                         # a digest of what pane 1 shows at its scroll offset
        import hashlib
        screen = boss.window_id_map[1].screen
        return hashlib.sha256("\n".join(str(screen.visual_line(y)) for y in range(screen.lines)).encode()).hexdigest()
    if args[1] in ("view", "card"):
        import sys
        view = getattr(sys.modules.get("kittymux_findview"), "_rt", None)
        active = view.active if view else None
        if not active or not hasattr(active, "drawn"):
            return "closed"
        overlay = boss.window_id_map[active.overlay]
        if overlay.title != boss.window_id_map[active.origin].title:
            return "title changed"
        mode = "drawn" if active.drawn else "cells"
        from kitty.fast_data_types import cell_size_for_window
        g = overlay.geometry
        cw, ch = cell_size_for_window(overlay.os_window_id)
        top = g.bottom - overlay.screen.lines * ch
        if args[1] == "card":
            import kittymux_cards
            header = getattr(overlay, "_kirx_header", None)
            l, t, r, b = active.bounds
            if (kittymux_cards.ready() and header and header[3] <= top
                    and 0 <= l < r <= cw * overlay.screen.columns and 0 <= t < b <= ch * overlay.screen.lines):
                return "inside"
            return "outside"
        if active.drawn:
            px = active.px
            scale = px.card.scale_for(ch)
            width = min(overlay.screen.columns * cw, round((px.FIELD + 2 * px.SHADOW) * scale))
            height = round((px.HEIGHT + 2 * px.SHADOW) * scale)
        else:
            width, height = min(46, overlay.screen.columns) * cw, ch
        return f"{mode} {active.scope} {active.count() or 'empty'} {g.right-width} {top} {g.right} {top+height}"
    win = boss.window_id_map[int(args[1])]
    return f"{win.screen.scrolled_by} {len(win.screen.marked_cells())} {int(win is boss.active_window)}"
