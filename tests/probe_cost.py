"""A kitten for smoke_cost.sh: times what kirX runs on the main thread of a private kitty, and runs actions there.

start                       put clocks around every way in, and zero the counts
run ACTION TIMES GAP_MS     repeat one action from a kitty timer
read                        the counts so far, as JSON
profile, profiled           start Python's profiler; stop it and print what took the time
"""
import cProfile
import io
import json
import os
import pstats
import struct
import subprocess
import sys
import time
import types

from kittens.tui.handler import result_handler

_S = sys.modules.setdefault("_kirx_cost", types.SimpleNamespace(depth=0, outer=[], calls={}, left=0, uploads=0))


def main(args):
    pass


def clock(owner, name, label=None, note=None):
    fn = getattr(owner, name, None)
    if fn is None:
        return
    fn = getattr(fn, "_cost_original", fn)
    label = label or name

    def timed(*args, **kw):
        t0 = time.perf_counter_ns()
        _S.depth += 1
        try:
            result = fn(*args, **kw)
        finally:
            _S.depth -= 1
            ms = (time.perf_counter_ns() - t0) / 1e6
            _S.calls.setdefault(label, []).append(ms)
            if not _S.depth:
                _S.outer.append((label, ms))
        if note:
            note(args, kw, result)
        return result

    for key, value in vars(fn).items():
        setattr(timed, key, value)
    timed._cost_original = fn
    setattr(owner, name, timed)


def install(boss):
    import kittymux_agentsnap
    import kittymux_cards
    import kittymux_focushist
    import kittymux_pxbar
    import kittymux_scan
    import kitty.child
    from kitty.boss import Boss
    from kitty.tabs import Tab, TabManager

    def png(args, kw, result):
        data = kw.get("png_data") or b""
        if data:
            _S.uploads += 4 * struct.unpack(">I", data[16:20])[0] * struct.unpack(">I", data[20:24])[0]
            _S.calls.setdefault("png_kb", []).append(len(data) / 1024)
        _S.calls.setdefault("picture", []).append(1)

    def swapped(args, kw, result):
        _S.calls.setdefault("drawn" if result else "unchanged", []).append(1)

    for name in ("update_tab_bar_data", "handle_tab_bar_mouse", "handle_window_title_bar_mouse", "title_changed"):
        clock(TabManager, name)
    clock(Tab, "relayout")
    clock(Tab, "relayout_borders")
    clock(Boss, "set_background_image", note=png)
    for name in ("scan_all", "poke", "layout_changed", "refresh_bar", "_publish_agents", "_flush"):
        clock(kittymux_scan, name)
    clock(kittymux_focushist, "_cwd_of", "history_cwd")
    clock(kitty.child, "process_group_map", "process table")
    clock(subprocess.Popen, "__init__", "new process")
    clock(kittymux_agentsnap, "publish", "agents.json")
    clock(kittymux_pxbar, "publish", "publish", swapped)
    clock(kittymux_cards, "scene")
    clock(kittymux_cards, "encode")


def act(boss, tm, name, i):
    tab = tm.active_tab
    if name == "toggle":
        import kittymux_barsize
        kittymux_barsize._toggle_collapsed(tm)
    elif name == "tab":
        tm.set_active_tab_idx(i % 2)
    elif name == "focus":
        panes = [g.windows[0] for g in tab.windows.iter_visible_groups()]
        tab.set_active_window(panes[i % len(panes)])
    elif name == "split":
        if i % 2 == 0:
            _S.extra = boss.combine("launch --cwd=current sleep 600") and tab.active_window
        else:
            boss.mark_window_for_close(_S.extra)
    elif name == "redraw":
        import kittymux_scan
        kittymux_scan.refresh_bar(tm)


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import add_timer

    tm = boss.active_tab_manager
    if args[1] == "start":
        install(boss)
        tm.set_active_tab_idx(0)
        _S.outer.clear()
        _S.calls.clear()
        _S.uploads = 0
        return "ok"
    if args[1] == "run":
        name, times, gap = args[2], int(args[3]), int(args[4]) / 1000
        _S.left = times

        def step(timer):
            i = times - _S.left
            box = types.SimpleNamespace(act=act)
            clock(box, "act", "action")
            box.act(boss, tm, name, i)
            _S.left -= 1
            if _S.left:
                add_timer(step, gap, False)
        add_timer(step, 0.01, False)
        return "ok"
    if args[1] == "shown":
        import kittymux_pxbar
        groups = kittymux_pxbar.drawn_groups(tm.os_window_id) or ()
        meta = [r.meta for g in groups for r in g.rows if r.state == "working" and r.meta]
        return json.dumps(meta)
    if args[1] == "unthrottle":
        import kittymux_pxbar
        kittymux_pxbar.STEP_S = 0.0
        return "ok"
    if args[1] == "toggle":
        import kittymux_barsize
        kittymux_barsize._toggle_collapsed(tm)
        return "ok"
    if args[1] == "profile":
        _S.profile = cProfile.Profile()
        _S.profile.enable()
        return "ok"
    if args[1] == "profiled":
        _S.profile.disable()
        out = io.StringIO()
        stats = pstats.Stats(_S.profile, stream=out)
        stats.sort_stats("tottime").print_stats(18)
        stats.sort_stats("cumtime").print_stats(45)
        return out.getvalue()
    return json.dumps(dict(left=_S.left, outer=_S.outer, calls=_S.calls, uploads=_S.uploads, pid=os.getpid()))
