"""Shared checkout and release configuration. Keep the user's file and its symlink."""
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys
import time

BEGIN = b"# BEGIN kirX (managed)\n"
END = b"# END kirX (managed)\n"
RECEIPT = ".kirx-install.json"


def fingerprint(path):
    if path.is_symlink():
        return "link:" + os.readlink(path)
    return hashlib.sha256(path.read_bytes()).hexdigest()


def atomic(path, data):
    import tempfile
    with tempfile.NamedTemporaryFile(dir=path.parent, delete=False) as f:
        tmp = Path(f.name)
        try:
            f.write(data)
            f.close()
            if path.exists():
                tmp.chmod(path.stat().st_mode & 0o777)
            tmp.replace(path)
        finally:
            tmp.unlink(missing_ok=True)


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


def configure(conf, root, leader, receipt):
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
    paths = re.findall(r"(?m)^geninclude (.+)/python/kittymux_layout\.py$", text)
    legacy = any(f"include {base}/kittymux.conf" in text.splitlines() for base in paths)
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
            shutil.copy2(conf, cfg / f"kitty.conf.bak.{time.time_ns()}")
        if new.startswith(old):
            with conf.open("ab") as f:
                f.write(new[len(old):])
        else:
            atomic(conf.resolve(), new)
    receipt["block"] = block.decode()


def install(root, leader_key):
    home = Path.home()
    cfg = Path(os.getenv("XDG_CONFIG_HOME") or home / ".config") / "kitty"
    state = Path(os.getenv("KITTYMUX_STATE") or Path(os.getenv("XDG_STATE_HOME") or home / ".local/state") / "kittymux")
    fonts = Path(os.getenv("XDG_DATA_HOME") or home / ".local/share") / "fonts"
    bin_dir = Path(os.getenv("XDG_BIN_HOME") or home / ".local/bin")
    for p in (cfg, fonts, bin_dir, state, state / "sessions"):
        p.mkdir(mode=0o700, parents=True, exist_ok=True)
    conf = cfg / "kitty.conf"
    if conf.is_symlink() and not conf.exists():
        raise SystemExit("kitty.conf points to a missing file. Repair the link first.")
    record = cfg / RECEIPT
    receipt = json.loads(record.read_text()) if record.is_file() else {"files": {}}
    if record.exists() and conf.is_file() and receipt["block"].encode() not in conf.read_bytes():
        raise SystemExit("Managed kirX section changed. Restore it before upgrading.")
    owned = receipt["files"]
    targets = {}
    for p in [root / "python/tab_bar.py", root / "python/window_title_bar.py", *sorted((root / "python").glob("kittymux_*.py"))]:
        targets[cfg / p.name] = p
    for name in ("kirx", "kittymux", "kirx-mcp"):
        targets[bin_dir / name] = root / "bin" / name
    leader = cfg / "kittymux-leader.conf"
    if not leader_key and leader.is_file():
        match = re.search(r"^map --new-mode leader .* (\S+)$", leader.read_text(), re.M)
        leader_key = match[1] if match else ""
    def template(name):
        return (root / (name + ".tpl")).read_text().replace("@KITTYMUX_HOME@", str(root))
    if leader_key:
        targets[leader] = template(leader.name).replace("@KITTYMUX_LEADER@", leader_key).encode()
    keys = template("kittymux-keys.conf")
    def cover(m):
        return (f"# off with leader mode (leader then {m[1]}): " if leader_key else "") + m[2]
    keys = re.sub(r"^# kittymux:leader-covers (\S+)\n(map[ \t].*)", cover, keys, flags=re.M)
    targets[cfg / "kittymux-keys.conf"] = keys.encode()
    actions = cfg / "open-actions.conf"
    if not actions.exists() or actions.read_bytes().startswith("# kittymux — click a file reference".encode()):
        targets[actions] = template(actions.name).encode()
    else:
        print("Kept your open-actions.conf.")
    edge = cfg / "include-tab-edge.conf"
    if not edge.exists():
        user = conf.read_bytes() if conf.exists() else b""
        setting = re.search(rb"(?m)^\s*tab_bar_edge\s+(left|right|top|bottom)\b", user)
        targets[edge] = b"tab_bar_edge " + (setting[1] if setting else b"left") + b"\n"
    font = fonts / "kittymux-icons.ttf"
    targets[font] = (root / "assets" / font.name).read_bytes()
    # Check every destination before changing any link. Recognize pre-receipt installs.
    for dest, value in list(targets.items()):
        if not os.path.lexists(dest):
            continue
        if str(dest) in owned:
            if fingerprint(dest) != owned[str(dest)]:
                raise SystemExit(f"Keep or move your changes in {dest} before upgrading.")
        elif dest.is_symlink() and isinstance(value, Path) and Path(os.readlink(dest)).parts[-2:] == value.parts[-2:]:
            continue
        elif not dest.is_symlink() and dest.is_file() and isinstance(value, bytes) and (
                dest.read_bytes() == value or dest.read_bytes().startswith(b"# kittymux")):
            continue
        else:
            raise SystemExit(f"Move {dest} aside first. kirX won't replace it.")
    for dest, value in targets.items():
        if isinstance(value, Path):
            if not dest.is_symlink() or os.readlink(dest) != str(value):
                tmp = dest.with_name(f".kirx-{os.getpid()}")
                tmp.symlink_to(value)
                tmp.replace(dest)
        elif not dest.exists() or dest.read_bytes() != value:
            atomic(dest, value)
            if dest == font and shutil.which("fc-cache"):
                subprocess.run(["fc-cache", "-f", fonts], capture_output=True)
        owned[str(dest)] = fingerprint(dest)
    configure(conf, root, bool(leader_key), receipt)
    if not record.exists():
        sys.path.insert(0, str(root / "python"))
        import kittymux_switches as switches
        if switches.resolve("cards", str(state))[1] == "default":
            switches.set_switch(str(state), "cards", True)
    data = json.dumps(receipt, sort_keys=True).encode()
    if not record.exists() or record.read_bytes() != data:
        atomic(record, data)
    if str(bin_dir) not in os.get_exec_path():
        print(f'Add export PATH="{bin_dir}:$PATH" to your shell profile.')
    print(f"Installed in {root}. Open a new kitty and run kirx doctor.")


if __name__ == "__main__":
    install(Path(sys.argv[1]), sys.argv[2])
