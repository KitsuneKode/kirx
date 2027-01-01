import json
import os
import sys
import time

import kittymux_awake
import kittymux_lid

from . import HOME_DIR
from .common import c
from .modal import modal_cmd
from .pick import _pick_data
from .sockets import _own_kitty_socket, _run, _socket_pid

NOTHING = {"ours": False, "away": {}, "programs": [], "rex": [], "lost": []}


def read() -> dict:
    """Who stops and who carries on. Outside kitty only the agents are known, not the programs or the links."""
    sock, here = _own_kitty_socket(), None
    if sock:
        code, out = _run(["kitty", "@", "--to", sock, "kitten", os.path.join(HOME_DIR, "python", "modal-kit.py"), "--lid"])
        try:
            here = json.loads(out) if code == 0 else None
        except ValueError:
            pass
    plugged = kittymux_awake.plugged_in()
    return kittymux_lid.merge(here or dict(NOTHING, plugged=plugged), _pick_data(time.time())[1], _socket_pid(sock) if sock else 0, kittymux_lid.ask_now(plugged))


def lid_cmd(argv: list[str]) -> int:
    """`kirx lid [--print|--json]`: what stops if the lid closes. Without an option, inside kitty, the card."""
    if argv not in ([], ["--print"], ["--json"]):
        print("usage: kirx lid [--print|--json]", file=sys.stderr)
        return 2
    if not argv and _own_kitty_socket():
        return modal_cmd(["lid"])
    d = read()
    if argv == ["--json"]:
        print(json.dumps(d))
        return 0
    print(c("1", kittymux_lid.headline(d)))
    group = ""
    for it in kittymux_lid.items(d):
        if it["group"] == "This computer":
            continue
        if it["group"] != group:
            group = it["group"]
            print(f"\n{group}")
        print(f"  {it['title']:<36} {it['detail']}".rstrip())
    return 0
