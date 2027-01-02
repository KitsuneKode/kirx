import os
import sys

import kittymux_retired
import kittymux_switches

from .common import BAD, OK, WARN, c
from .sockets import _nudge_bars, _own_kitty_socket, _reloaded


PAINTER = "Painter: what draws the sidebar and the card. auto uses kirX's own library when available, else Cairo."


def features_cmd(argv: list[str]) -> int:
    return settings_cmd(argv, legacy_features=True)


def settings_cmd(argv: list[str], *, legacy_features: bool = False) -> int:
    """`kirx settings [list] | on NAME [--yes] | off NAME | reset NAME|GROUP|all | apply | open` — every switch in kittymux_switches, one list. The panel's Settings
    view (press `s`) edits the same flag files, so the two always agree."""
    SW = kittymux_switches
    sdir = SW.state_dir()
    cmd = argv[0] if argv else "list"
    usage = "usage: kirx settings [list] | on NAME [NAME ...] [--yes] | off NAME [NAME ...] | toggle NAME [NAME ...] | set NAME CHOICE | reset NAME|GROUP|all | painter [auto|rust|cairo] | apply | open"
    if cmd in ("-h", "--help", "help"):
        print(usage)
        return 0
    try:
        if cmd in ("list", "status") and len(argv) <= 1:
            for group, switches in SW.by_group():
                print(c("1", group))
                for sw in switches:
                    on, where, what = SW.resolve(sw.id, sdir)
                    src = {"env": c("33", f"env {what}"), "flag": c("2", "file"), "default": c("2", "")}[where]
                    note = c("2", "  (planned: not built yet)") if sw.status == SW.PLANNED else ""
                    says = SW.choice(sw.id, sdir)[0] if sw.choices else "on " if on else "off"
                    more = c("2", f"  ({', '.join(v for v, _label in sw.choices)})") if sw.choices else ""
                    print(f"  {sw.id:<15} {says}  {src:<28} {sw.label}: {sw.help}{more}{note}")
            word, where = SW.painter(sdir)
            src = {"env": c("33", "env KITTYMUX_PAINTER"), "file": c("2", "file"), "default": c("2", "")}[where]
            print(f"  {'painter':<15} {word:<5}{src:<28} {PAINTER}")
            print(c("2", "\n  change one: kirx settings on|off NAME · reset: kirx settings reset NAME|GROUP|all"))
            return 0
        if cmd == "preset" and len(argv) == 2:
            changed = SW.apply_preset(sdir, argv[1])
            print(f"{OK} kirX has one look, and yours is set to it" + (": " + ", ".join(changed) if changed else ""))
            print(c("2", f"  {_reloaded(_nudge_bars())}"))
            return 0
        if cmd == "set" and len(argv) == 3 and argv[1] == "painter":
            return settings_cmd(["painter", argv[2]])
        if (cmd == "set" and len(argv) == 3) or (cmd == "next" and len(argv) == 2):
            if not SW.get(argv[1]).choices:
                raise ValueError(f"{argv[1]} is on or off: kirx settings toggle {argv[1]}")
            name, value = argv[1], argv[2] if cmd == "set" else SW.next_choice(argv[1], sdir)
            SW.set_choice(sdir, name, value)
            now, where, what = SW.choice(name, sdir)
            print(f"{OK} {SW.get(name).label}: {SW.label(name, value)}" + (f"  {WARN} {what} is set in this shell's environment and wins over this" if where == "env" and now != value else ""))
            print(c("2", f"  {_reloaded(_nudge_bars())}"))
            return 0
        if cmd in ("on", "off", "toggle") and len(argv) >= 2:
            yes = "--yes" in argv[1:]
            names = [a for a in argv[1:] if a != "--yes"]
            gone = [n for n in names if n in kittymux_retired.SETTINGS]
            for name in gone:
                print(f"{name} is gone: {kittymux_retired.SETTINGS[name]}")
            names = [n for n in names if n not in gone]
            if gone and not names:
                return 0
            if not names:
                print(usage, file=sys.stderr)
                return 2
            switches = [SW.get(n) for n in names]
            want = {sw.id: (cmd == "on") if cmd != "toggle" else not SW.resolve(sw.id, sdir)[0] for sw in switches}
            # The original single-switch features command accepted this form without --yes.
            if not yes and not (legacy_features and cmd == "on" and len(argv) == 2):
                for sw in switches:
                    if want[sw.id] and sw.risk != SW.NONE:
                        print(f"{WARN} {sw.label}: {sw.consequence}", file=sys.stderr)
                        print(f"  to turn it on anyway: kirx settings on {sw.id} --yes", file=sys.stderr)
                        return 2
            for sw in switches:
                SW.set_switch(sdir, sw.id, want[sw.id])
                note = ""
                if SW.source(sw.id, sdir)[1] == "env":
                    note = f"  {WARN} {SW.resolve(sw.id, sdir)[2]} is set in this shell's environment and wins over this (kitty's own environment may differ)"
                if sw.status == SW.PLANNED:
                    note += f"  {WARN} not built yet: the choice is saved for when it exists"
                print(f"{OK} {sw.id} {'on' if want[sw.id] else 'off'}{note}")
            print(c("2", f"  {_reloaded(_nudge_bars())}"))
            return 0
        if cmd == "painter" and len(argv) <= 2:
            if len(argv) == 1:
                print(SW.painter(sdir)[0])
                return 0
            SW.set_painter(sdir, argv[1])
            note = f"  {WARN} KITTYMUX_PAINTER is set in this shell's environment and wins over this (kitty's own environment may differ)" if SW.painter(sdir)[1] == "env" else ""
            print(f"{OK} painter {argv[1]}{note}")
            print(c("2", f"  {_reloaded(_nudge_bars())}"))
            return 0
        if cmd == "reset" and len(argv) == 2:
            target = argv[1]
            painter = target in ("painter", "all") and SW.painter(sdir)[1] != "default" and os.path.exists(os.path.join(sdir, "painter"))
            if painter:
                SW.set_painter(sdir, "auto")
            names = [] if target == "painter" else list(SW.IDS) if target == "all" else [s.id for s in SW.CATALOG if s.group.lower().replace(" ", "-") == target.lower() or s.group.lower() == target.lower()] or [SW.get(target).id]
            gone = SW.reset(sdir, names) + ["painter"] * painter
            print(f"{OK} {len(gone)} setting{'s' if len(gone) != 1 else ''} back to the default" if gone else f"{OK} already the default")
            if gone:
                print(c("2", f"  {_reloaded(_nudge_bars())}"))
            return 0
        if cmd == "apply" and len(argv) == 1:
            print(_reloaded(_nudge_bars()))
            return 0
        if cmd == "open" and len(argv) == 1:
            if _own_kitty_socket() is not None:
                from .modal import modal_cmd
                return modal_cmd(["settings"])
            return settings_cmd(["list"])
    except ValueError as e:
        print(f"{BAD} {e}", file=sys.stderr)
        return 2
    except OSError as e:
        print(f"{BAD} cannot save the setting in {sdir}: {e}", file=sys.stderr)
        return 1
    print(usage, file=sys.stderr)
    return 2
