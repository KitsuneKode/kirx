"""Shared checkout and release configuration. Keep the user's file and its symlink."""
import json
import os
from pathlib import Path
import re
import subprocess
import sys
import time

if __name__ == "__main__":
    sys.path.insert(0, str(Path(__file__).resolve().parents[1]))

from kirx_cli.common import CFG, STATE
from kittymux_keymap import respect_user_shortcuts
from kirx_cli.install_tx import fingerprint, identity, refresh_fonts, transaction, writable, write

BEGIN = b"# BEGIN kirX (managed)\n"
END = b"# END kirX (managed)\n"
RECEIPT = ".kirx-install.json"
REMOVED = b'{"files": {}}'             # the receipt after an uninstall: no block, and nothing there is ours


def replace_checkout_include(text, prefix, suffix, want):
    out, placed = [], False
    for raw in text.splitlines(keepends=True):
        line = raw.strip()
        if line.startswith(prefix + " ") and line.endswith(suffix):
            if not placed:
                out.append(want + "\n")
                placed = True
        else:
            out.append(raw)
    return "".join(out)


def checkouts(text):
    lines = set(text.splitlines())            # without the \r of a CRLF file
    bases = (re.fullmatch(r"geninclude (/.+)/python/kittymux_layout\.py", line) for line in lines)
    return {m[1] for m in bases if m and f"include {m[1]}/kittymux.conf" in lines}


def helpers(cfg, roots):
    dirs = [(Path(root) / "python").resolve() for root in roots]
    return [p for p in cfg.glob("kittymux_*.py") if p.is_symlink()
            and any(p.resolve().is_relative_to(d) for d in dirs)]


def configure(conf, root, leader, receipt, targets):
    cfg = conf.parent
    old = conf.read_bytes() if conf.exists() else b""
    if old.count(BEGIN) != old.count(END) or old.count(BEGIN) > 1:
        raise SystemExit("Check the managed kirX section in kitty.conf.")
    before, _, rest = old.partition(BEGIN)
    after = rest.partition(END)[2]
    lines = []
    if not old:
        receipt["created"] = not conf.exists()
        lines = ["allow_remote_control socket-only", "listen_on unix:${XDG_RUNTIME_DIR}/mykitty"]
    elif rest:
        lines = [line for line in rest.partition(END)[0].decode().splitlines()
                 if line.startswith(("allow_remote_control ", "listen_on "))]
    text = before.decode(errors="surrogateescape")
    # Recognize a legacy installation by the pair of generated directives.
    legacy = checkouts(text)
    if legacy:
        for prefix, suffix in (("include", "/kittymux.conf"), ("geninclude", "/python/kittymux_layout.py")):
            text = replace_checkout_include(text, prefix, suffix, f"{prefix} {root}{suffix}")
    before = text.encode(errors="surrogateescape")
    external = (before + after).splitlines()
    includes = [f"include {cfg}/kittymux-keys.conf"]
    if leader:
        includes.append(f"include {cfg}/kittymux-leader.conf")
    includes.append(f"include {root}/kittymux.conf")
    if not any(b"include-tab-edge.conf" in p.read_bytes() for p in cfg.glob("*.conf")
               if p != conf and p.is_file()):
        includes.append(f"include {cfg}/include-tab-edge.conf")
    includes.append(f"geninclude {root}/python/kittymux_layout.py")
    if legacy:
        receipt["legacy"] = [line for line in includes if line.encode() in external]
    lines.extend(line for line in includes if line.encode() not in external)
    if not rest:
        receipt["separator"] = bool(before and not before.endswith(b"\n"))
        if receipt["separator"]:
            before += b"\n"
    block = BEGIN + "".join(line + "\n" for line in lines).encode() + END
    new = before + block + after
    if new != old:
        if conf.exists():
            targets[cfg / f"kitty.conf.bak.{time.time_ns()}"] = old
        targets[conf.resolve()] = new
    receipt["block"] = block.decode()


def install(root, leader_key, source, links, publish=None):
    home = Path.home()
    cfg, state = Path(CFG), Path(STATE)
    fonts = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share") / "fonts"
    bin_dir = Path(os.getenv("XDG_BIN_HOME") or home / ".local/bin")
    for p in (cfg, fonts, bin_dir, state, state / "sessions"):
        p.mkdir(mode=0o700, parents=True, exist_ok=True)
    for p in (state, state / "sessions"):
        p.chmod(0o700)
    conf = cfg / "kitty.conf"
    if conf.is_symlink() and not conf.exists():
        raise SystemExit("kitty.conf points to a missing file. Repair the link first.")
    record = cfg / RECEIPT
    receipt = json.loads(record.read_bytes() if record.is_file() else REMOVED)
    installed = "block" in receipt
    text = conf.read_bytes() if conf.is_file() else b""
    if installed and text:
        if (BEGIN in text or END in text) and receipt["block"].encode() not in text and identity(text) != receipt.get("before"):
            raise SystemExit("Managed kirX section changed. Restore it before upgrading.")
    release = bool(links)
    owned = receipt["files"]
    targets = {}
    names = ["tab_bar.py", "window_title_bar.py"]
    if not release:
        names.extend(sorted(p.name for p in (source / "python").glob("kittymux_*.py")))
    for name in names:
        targets[cfg / name] = root / "python" / name
    for name in ("kirx", "kittymux", "kirx-mcp"):
        targets[bin_dir / name] = root / "bin" / name
    leader = cfg / "kittymux-leader.conf"
    if not leader_key and leader.is_file():
        match = re.search(r"^map --new-mode leader .* (\S+)$", leader.read_text(), re.M)
        leader_key = match[1] if match else ""
    keys = cfg / "kittymux-keys.conf"
    actions = cfg / "open-actions.conf"

    def rendered(folder, dest):
        raw = (folder / (dest.name + ".tpl")).read_text().replace("@KITTYMUX_HOME@", str(root))
        if dest == keys:
            def cover(m):
                return (f"# off with leader mode (leader then {m[1]}): " if leader_key else "") + m[2]
            raw = re.sub(r"^# kittymux:leader-covers (\S+)\n(map[ \t].*)", cover, raw, flags=re.M)
            raw = respect_user_shortcuts(raw, str(cfg))
        return raw.replace("@KITTYMUX_LEADER@", leader_key).encode()

    targets[keys] = rendered(source, keys)
    if leader_key:
        targets[leader] = rendered(source, leader)
    if not actions.exists() or str(actions) in owned or actions.read_bytes().startswith("# kittymux — click a file reference".encode()):
        targets[actions] = rendered(source, actions)
    else:
        print("Kept your open-actions.conf.")
    edge = cfg / "include-tab-edge.conf"
    if not edge.exists():
        setting = re.search(rb"(?m)^\s*tab_bar_edge\s+(left|right|top|bottom)\b", text)
        targets[edge] = b"tab_bar_edge " + (setting[1] if setting else b"left") + b"\n"
    elif not edge.is_symlink() and edge.read_bytes().startswith(b"# kittymux legacy default"):
        targets[edge] = edge.read_bytes()
    font = fonts / "kittymux-icons.ttf"
    old_font = fingerprint(font.resolve())
    font_bytes = (source / "assets" / font.name).read_bytes()
    targets[font] = font_bytes
    generated, backups = {}, {}
    for dest in (leader, actions, keys):
        if dest not in targets:
            continue
        wanted = targets[dest]
        if release:
            generated[source / dest.name] = wanted
            targets[dest] = root / dest.name
        if not dest.is_file() or (dest.is_symlink() and fingerprint(dest) != identity(targets[dest])):
            continue
        prior = dest.read_bytes()
        if prior == wanted or identity(prior) == owned.get(str(dest)):
            continue
        # A release receipt identifies the link. Compare its contents with
        # the active version's template before switching to a new version.
        if dest.is_symlink() and (root / (dest.name + ".tpl")).is_file() and prior == rendered(root, dest):
            continue
        if str(dest) in owned or prior.startswith(b"# kittymux"):
            backups[dest] = prior
    if release:
        targets[font] = root / "assets" / font.name
        needed = {source / v.relative_to(root) for v in targets.values() if isinstance(v, Path)} - generated.keys()
        for p in sorted(needed | {source / "kittymux.conf", source / "python/kittymux_layout.py"}):
            if not p.is_file():
                raise SystemExit(f"This version is damaged, {p} is missing. Kept the current version.")
    # Check every destination before changing any link. Recognize pre-receipt installs.
    for dest, value in list(targets.items()):
        if not os.path.lexists(dest) or fingerprint(dest) == identity(value):
            continue
        if dest in backups:
            continue
        if str(dest) in owned:
            if fingerprint(dest) != owned[str(dest)]:
                raise SystemExit(f"Keep or move your changes in {dest} before upgrading.")
        elif dest == font and not dest.is_symlink() and dest.is_file():
            if dest.read_bytes() != font_bytes:
                backups[font] = dest.read_bytes()
        elif dest.is_symlink() and isinstance(value, Path) and Path(os.readlink(dest)).parts[-2:] == value.parts[-2:]:
            continue
        elif not dest.is_symlink() and dest.is_file() and (isinstance(value, bytes) or dest.suffix == ".conf") and (
                dest.read_bytes() == value or dest.read_bytes().startswith(b"# kittymux")):
            continue
        else:
            raise SystemExit(f"Move {dest} aside first. kirX won't replace it.")
    stale = helpers(cfg, checkouts(text.decode(errors="surrogateescape"))) if release else []
    for name, expected in list(owned.items()):
        path = Path(name)
        if path.parent == cfg and path.match("kittymux_*.py") and path not in targets:
            if path.is_symlink() and fingerprint(path) == expected:
                stale.append(path)
            del owned[name]
    owned.update({str(dest): identity(value) for dest, value in targets.items()})
    config = {}
    configure(conf, root, bool(leader_key), receipt, config)
    if config:
        receipt["before"] = fingerprint(conf.resolve())
    if not installed:
        import kittymux_switches as switches
        if switches.resolve("cards", str(state))[1] == "default":
            targets[state / switches.get("cards").on_file()] = b""
    targets[record] = json.dumps(receipt, sort_keys=True).encode()
    if edge in targets:
        targets[edge] = targets.pop(edge)  # publish its ownership before creating it
    # Preflight before replacing anything. A retry recognizes every completed
    # write by its contents. The managed section is the final installation step.
    backups = {p.with_name(f"{p.name}.bak.{time.time_ns()}"): data for p, data in backups.items()}
    writes = {**backups, **generated, **links, **targets, **config}
    for path, value in writes.items():
        if fingerprint(path) != identity(value):
            writable(path)
    for path, value in writes.items():
        if path == root and publish:
            publish()
        if path == record:
            for obsolete in stale:
                obsolete.unlink(missing_ok=True)
        write(path, value)
        if path in backups:
            print(f"Saved a backup at {path}", flush=True)
    if old_font != identity(font_bytes):
        refresh_fonts(fonts)
    if str(bin_dir) not in os.get_exec_path():
        print(f'Add export PATH="{bin_dir}:$PATH" to your shell profile.')
    print(f"Installed in {root}. Open a new kitty and run kirx doctor.")


if __name__ == "__main__":
    root = Path(sys.argv[1])
    data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "kirx"
    try:
        with transaction(data):
            install(root, sys.argv[2], root, {})
    except (OSError, subprocess.SubprocessError, ValueError) as exc:
        raise SystemExit(f"kirX setup failed: {exc}") from None
