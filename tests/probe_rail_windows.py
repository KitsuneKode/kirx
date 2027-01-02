# A test kitten (tests/rail_windows.py): per OS window where the bar, kitty's own regions and the panes are. `compact`: make the bar the slim rail.
# `fonts OSW=SIZE...`: change them in one go, as kitty does for "all windows".
import json
import os
import sys

from kittens.tui.handler import result_handler


def main(args):
    return ""


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import pt_to_px, viewport_for_window
    import kittymux_barwidth as width
    if args[1:] == ["compact"]:
        import kittymux_layout as L
        L.save(L.state_dir(), os.getpid(), L.Layout("left", "compact", 22))
        width.apply_width(boss, L.COMPACT_WIDTH)
    if args[1:2] == ["fonts"]:
        boss._change_font_size({int(a.split("=")[0]): float(a.split("=")[1]) for a in args[2:]})
    out = []
    drawn = sys.modules["_kittymux_pxbar_rt"].windows
    for osw, tm in boss.os_window_map.items():
        central, _bar, _vw, _vh, cell, _ = viewport_for_window(osw)
        scale = pt_to_px(72, osw) / 96
        out.append(dict(id=osw, cell=cell, scale=scale, native=central.left, bar=tm.tab_bar.window_geometry.right, best=width.rail_cells(cell, scale) * cell,
                        drawn=drawn.get(osw, {}).get("right", 0), cards=bool(drawn.get(osw, {}).get("cards")), panes=[w.geometry.left for t in tm for w in t]))
    return json.dumps(out)
