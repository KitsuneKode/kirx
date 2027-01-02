"""Capture the published map and kitty's live cells independently."""

import json
import sys
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    from kitty.fast_data_types import viewport_for_window
    from kitty.shaders.slang import load_shader_programs

    if args[1:] == ["encoder-version"]:
        import ctypes
        import kittymux_cards
        from pathlib import Path

        address = ctypes.cast(kittymux_cards.encoder(), ctypes.c_void_p).value
        for line in Path("/proc/self/maps").read_text().splitlines():
            bounds, *_, path = line.split(maxsplit=5)
            lo, hi = (int(x, 16) for x in bounds.split("-"))
            if lo <= address < hi and path.endswith("libcards_encode.so"):
                return Path(path).parents[3].name
        return "unmapped"
    if args[1:] == ["fail-shader"]:
        from kitty.fast_data_types import get_options

        get_options().custom_shaders = ("kirx-nonexistent-test-pipeline",)
        load_shader_programs.recompile_if_needed()
    if args[1:] == ["close-state"]:
        card = getattr(boss.active_window, "_kirx_small", None)
        return json.dumps(card and dict(said=getattr(card, "said", None), place=card.place, size=card.size[:2], over=card.origin.id))
    rt = sys.modules["_kittymux_pxbar_rt"]
    data = []
    for osw, tm in boss.os_window_map.items():
        state = rt.windows.get(osw, {})
        cards = state.get("cards", {})
        cells = {g.windows[0].id: list(g.geometry[:4]) for g in tm.active_tab.windows.iter_visible_groups()}
        data.append(
            dict(
                cards=cards,
                shown=state.get("shown"), total=state.get("total"),
                cells=cells,
                central=list(viewport_for_window(osw)[0][:4]),
                size=viewport_for_window(osw)[2:4],
                cell=viewport_for_window(osw)[4:6],
                errors=load_shader_programs.custom_shader_errors,
                ms=rt.last_ms,
            )
        )
    return json.dumps(data)
