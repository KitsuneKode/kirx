"""Instrument the real button inside look.sh's private kitty."""
import json
import sys
import time

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import get_options, viewport_for_window
    import kittymux_barsize as bars
    import kittymux_pxbar as px

    tm = boss.active_tab_manager
    osw = tm.os_window_id
    state = px._S.windows[osw]
    if args[1:] == ["arm"]:
        original = bars._toggle_collapsed
        tm.toggle_ms = None
        tm.toggle_left = None

        def timed(*a, **kw):
            bars._toggle_collapsed = original
            start = time.perf_counter()
            original(*a, **kw)
            tm.toggle_ms = (time.perf_counter() - start) * 1000
            tm.toggle_left = viewport_for_window(osw)[0].left

        bars._toggle_collapsed = timed
    opts = get_options()
    # Keep option values inside the private process. Compare all scalar
    # settings and the compound settings that can affect pane geometry.
    values = {k: v for k, v in opts._asdict().items()
              if isinstance(v, (str, int, float, type(None))) or k.startswith(("tab_", "window_", "single_window_", "custom_shaders"))}
    changed = []
    if args[1:] == ["quick"]:
        tm.toggle_options = values
    elif args[1:] == ["compare"]:
        changed = sorted(k for k in values.keys() | tm.toggle_options.keys() if values.get(k) != tm.toggle_options.get(k))
    hit = next(h for h in state["hits"] if h.project == "collapse")
    return json.dumps(dict(
        ms=tm.toggle_ms, button=((hit.x0 + hit.x1) // 2, (hit.y0 + hit.y1) // 2),
        changed=changed, synchronous=tm.toggle_left, title_limit=tm.tab_bar.draw_data.max_tab_title_length,
        tabs=[tab.id for tab in tm],
        left=viewport_for_window(osw)[0].left, cards=state["cards"],
        cells=[list(w.geometry[:4]) for t in tm for w in t], windows=len(boss.window_id_map)))
