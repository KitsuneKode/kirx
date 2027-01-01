"""Report the private rig's sidebar geometry, without reading any terminal text."""
import json
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import kittymux_pxbar as px
    from kitty.fast_data_types import get_tab_being_dragged
    osw = boss.active_tab.os_window_id
    bar = px._S.windows.get(osw, {})
    layer = getattr(boss.mouse_handler, "__self__", None)
    page = boss.active_window.user_vars.get("kittymux_modal_kind")
    selected = page == "request" and bool(boss.primary_selection.data) and boss.primary_selection.get_text().startswith("Run the migration")
    return json.dumps(dict(place=getattr(layer, "place", None), scale=bar.get("sig", [1]*5)[4], selected=selected, width=bar.get("right"), hits=[vars(h) for h in bar.get("hits", ())],
                           groups=[g.project for g in px.drawn_groups(osw) or ()],
                           drag=get_tab_being_dragged()[:2], active=boss.active_window.id, page=page))
