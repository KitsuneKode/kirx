import json
import sys

import kittymux_layout
import kittymux_rex
import kittymux_rexclient
import kittymux_themes

from .modal import modal_cmd
from .sockets import _run, _sockets


def theme_cmd(argv: list[str]) -> int:
    """`kirx theme [list [--dark|--light|--json]|set NAME|reset|show]` — theme picker card and live kitty colour switcher."""
    sdir = kittymux_layout.state_dir()
    if not argv:
        return modal_cmd(["themes"])
    sub = argv[0]
    if sub == "show":
        if len(argv) != 1:
            print("usage: kirx theme show", file=sys.stderr)
            return 2
        print(kittymux_themes.current_name(sdir) or "kitty.conf (default)")
        return 0
    if sub == "list":
        pol = "all"
        want_json = False
        for tok in argv[1:]:
            if tok == "--dark":
                pol = "dark"
            elif tok == "--light":
                pol = "light"
            elif tok == "--json":
                want_json = True
            else:
                print("usage: kirx theme list [--dark|--light|--json]", file=sys.stderr)
                return 2
        active = kittymux_themes.current_name(sdir)
        found = [t for t in kittymux_themes.discover() if pol == "all" or t.polarity == pol]
        if want_json:
            print(json.dumps({"active": active, "themes": [
                {"name": t.name, "polarity": t.polarity, "source": t.source, "bg": t.bg, "fg": t.fg, "accent": t.accent}
                for t in found
            ]}))
        else:
            for t in found:
                mark = "*" if active and t.name.lower() == active.lower() else " "
                print(f"{mark} {t.name:<22} {t.polarity:<6} {t.source}")
        return 0
    if sub == "reset":
        if len(argv) != 1:
            print("usage: kirx theme reset", file=sys.stderr)
            return 2
        kittymux_themes.clear_active(sdir)
        for sock in _sockets():
            _run(["kitty", "@", "--to", sock, "action", "load_config_file"], 4)
        print("theme reset to kitty.conf")
        return 0
    if sub == "set":
        name = " ".join(argv[1:]).strip()
        if not name:
            print("usage: kirx theme set NAME", file=sys.stderr)
            return 2
        theme = kittymux_themes.find_theme(name)
        if theme is None:
            print(f"kirx theme set: unknown theme {name!r} (run `kirx theme list`)", file=sys.stderr)
            return 2
        try:
            cpath = kittymux_themes.write_active(sdir, theme)
        except OSError as err:
            print(f"kirx theme set: {err}", file=sys.stderr)
            return 1
        for sock in _sockets():
            _run(["kitty", "@", "--to", sock, "set-colors", "--all", "--configured", cpath], 4)
            _run(["kitty", "@", "--to", sock, "action", "load_config_file"], 4)
        # Best-effort: if a local Rex server is running, push theme colors to attached Rex sessions.
        try:
            import kittymux_rexattach
            st = kittymux_rexclient.local_status()
            if st.get("state") == "Running" and st.get("socket_exists"):
                ep = kittymux_rexattach.Endpoint.parse(st["socket"])
                c_client = kittymux_rex.Client.discover()
                for s in ((c_client.sessions() if c_client else None) or {}).get("sessions") or []:
                    sid = s.get("session_id")
                    if kittymux_rex.valid_session_id(sid):
                        kittymux_rexclient.sync_theme_to_session(ep, sid, theme.colors, theme.polarity)
        except Exception:
            pass
        print(f"theme: {theme.name}")
        return 0
    print("usage: kirx theme [list [--dark|--light|--json] | set NAME | reset | show]", file=sys.stderr)
    return 2
