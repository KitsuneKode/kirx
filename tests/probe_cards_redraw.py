"""Measure the installed draw path on two private tabs created by look.sh."""

import json
import os
import sys
from pathlib import Path
from time import monotonic_ns

from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import kittymux_pxbar as px
    from kitty.fast_data_types import add_timer, viewport_for_window

    root = Path(os.environ["KITTYMUX_STATE"])
    assert root == Path(args[1])
    tm = boss.active_tab_manager
    osw = tm.os_window_id
    assert viewport_for_window(osw)[2:4] == (2560, 1440)
    rt = sys.modules["_kittymux_pxbar_rt"]
    tabs = list(tm)
    assert [len(list(tab)) for tab in tabs] == [4, 8]
    calls = iter(
        (rep, j, delay, idx)
        for rep in range(-1, 3)
        for j in range(5 if rep >= 0 else 1)
        for delay in ((16, 50, 500) if rep >= 0 else (50,))
        for idx in ((0, 1) if (rep + j) % 2 else (1, 0))
    )
    results = []

    def step(timer):
        item = next(calls, None)
        (root / "progress").write_text(str(item))
        if not item:
            (root / "redraw.json").write_text(json.dumps(results))
            return
        rep, j, delay, idx = item
        tm.set_active_tab_idx(idx)
        tab = tm.active_tab
        tab.set_active_window(list(tab)[j % 2])
        tm.update_tab_bar_data()

        def measure(timer):
            state = rt.windows[osw]
            sig = state["sig"]
            assert len(state["cards"]) == len(list(tab))
            state["sig"] = None  # force a complete repaint even if the scanner just drew it
            start = monotonic_ns()
            swapped = px.publish(osw, sig[0], sig[1], sig[8])
            elapsed = (monotonic_ns() - start) / 1e6
            assert swapped and len(rt.windows[osw]["cards"]) == len(list(tab))
            assert not px.publish(osw, sig[0], sig[1], sig[8]), "redundant redraw"
            if rep >= 0:
                results.append([rep, delay, len(list(tab)), elapsed])
            # Give the measured texture a frame before selecting the next scene.
            add_timer(step, 0.04, False)

        add_timer(measure, delay / 1000, False)

    step(None)
