"""Read the row used to render this tab and the actual pane bounds in kitty."""
import json
import sys

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import cell_size_for_window
    import kittymux_pxbar as bar
    w = boss.active_window
    cw, ch = cell_size_for_window(w.os_window_id)
    g = w.geometry
    # 0.49 includes title padding in geometry.top.
    cells = [g.left, g.bottom - w.screen.lines * ch, cw, ch]
    groups = bar.drawn_groups(w.os_window_id) or ()
    row = next((r for g in groups for r in g.rows if r.tab_id == w.tab_id), None)
    verdict = getattr(sys.modules.get("_kittymux_scan_rt"), "verdicts", {}).get(str(w.id), {})
    return json.dumps(dict(title=row.title if row else "", logo=row.mark if row else "",
                           state=row.state if row else "", agent=verdict.get("agent"),
                           scan=verdict.get("state"), at=verdict.get("ts_scan", 0),
                           geom=cells, columns=w.screen.columns, lines=w.screen.lines))
