"""Report the private rig's sidebar geometry, without reading any terminal text."""
import json
from kittens.tui.handler import result_handler


def main(args):
    pass


@result_handler(no_ui=True)
def handle_result(args, answer, wid, boss):
    import kittymux_pxbar as px
    osw = boss.active_tab.os_window_id
    bar = px._S.windows.get(osw, {})
    return json.dumps(dict(width=bar.get("right"), hits=[vars(h) for h in bar.get("hits", ())],
                           groups=[g.project for g in px.drawn_groups(osw) or ()],
                           active=boss.active_window.id, page=boss.active_window.user_vars.get("kittymux_modal_kind")))
