import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

from . import HOME_DIR
from .install_tx import atomic, fingerprint, refresh_fonts, transaction, write
from .setup import BEGIN, END, RECEIPT, REMOVED, checkouts, helpers
from .common import BAD, CFG, OK, STATE, c


_MANAGED_FILES = ("kittymux-keys.conf", "kittymux-leader.conf", "include-tab-edge.conf", "include-tab-bar.conf", "open-actions.conf")


def _is_ours(path: str) -> bool:
    """A file install.sh rendered (it starts with kittymux's marker), not one you wrote yourself."""
    try:
        with open(path, encoding="utf-8") as f:
            return f.readline().startswith("# kittymux —")
    except OSError:
        return False


def plan_uninstall(cfg_dir: str, home_dir: str, font_dir: str, bin_dir: str | None = None) -> dict:
    """What install.sh put in place, found by looking — nothing is removed here.
    {"conf_lines": [...], "links": [...], "files": [...], "font": path|None}"""
    cfg = Path(cfg_dir)
    conf, record = cfg / "kitty.conf", cfg / RECEIPT
    data = conf.read_bytes() if conf.is_file() else b""
    text = data.decode(errors="surrogateescape")
    roots = checkouts(text)
    receipt = json.loads(record.read_bytes()) if record.is_file() else {}
    files, links = [], []
    for name, expected in receipt.get("files", {}).items():
        p = Path(name)
        if p.parent in (cfg, Path(font_dir), Path(bin_dir or cfg_dir)) and fingerprint(p) == expected:
            (links if p.is_symlink() else files).append(name)

    # Before the final config rename, the old checkout and the incoming
    # release can each own a subset of the links. Follow only those roots.
    # After a removal (a receipt without a block) no file is ours by its name alone.
    legacy = not receipt or (roots and not ("block" in receipt and BEGIN.decode() in text))
    font = None
    loose = set(receipt.get("legacy", ()))
    if legacy:
        bases = roots | {home_dir, str(Path(font_dir).parent / "kirx/current")}
        loose.update(f"include {cfg / n}" for n in _MANAGED_FILES[:3])
        for base in bases:
            loose.update((f"include {base}/kittymux.conf", f"geninclude {base}/python/kittymux_layout.py"))
            for directory, folder, names in ((cfg, "python", ("tab_bar.py", "window_title_bar.py")),
                                              (bin_dir, "bin", ("kirx", "kittymux", "kirx-mcp"))):
                for name in names if directory else ():
                    path = Path(directory) / name
                    if path.is_symlink() and path.resolve() == (Path(base) / folder / name).resolve():
                        links.append(str(path))
        links.extend(map(str, helpers(cfg, bases)))
        if not receipt:
            files.extend(str(cfg / n) for n in _MANAGED_FILES if (cfg / n).is_file()
                         and (n != "open-actions.conf" or _is_ours(cfg / n)))
            path = Path(font_dir) / "kittymux-icons.ttf"
            font = str(path) if path.is_file() else None

    block = receipt.get("block", "").encode()
    if block and block not in data and fingerprint(conf.resolve()) == receipt.get("before"):
        block = BEGIN + data.partition(BEGIN)[2].partition(END)[0] + END if BEGIN in data else b""
    lines = [line for line in text.splitlines() if line.strip() in loose]
    return dict(conf_lines=lines + block.decode().splitlines(), links=sorted(set(links)), files=files,
                font=font, receipt=receipt, block=block, loose=lines)


def apply_uninstall(plan: dict, cfg_dir: str, stamp: str) -> None:
    """Remove directives first. Repeating this after the rename is harmless."""
    path = Path(cfg_dir) / "kitty.conf"
    if path.is_file():
        data = path.read_bytes()
        block = plan["block"]
        if block and block not in data and (BEGIN in data or END in data):
            raise SystemExit("Managed kirX section changed. Restore that section before uninstalling.")
        if plan["receipt"].get("separator") and b"\n" + block in data and block:
            block = b"\n" + block
        kept = data.replace(block, b"", 1) if block else data
        # The old installer appended a blank line before each include. Only
        # remove those separators when the complete recorded suffix matches.
        suffix = b"".join(b"\n" + os.fsencode(line) + b"\n" for line in plan["receipt"].get("legacy", ()))
        kept = kept.removesuffix(suffix)
        loose = {os.fsencode(line) for line in plan["loose"]}
        kept = b"".join(line for line in kept.splitlines(keepends=True) if line.rstrip(b"\r\n") not in loose)
        if loose and not plan["receipt"]:
            kept = re.sub(rb"\n{3,}", b"\n\n", kept)
        if kept != data:
            shutil.copy2(path, f"{path}.bak.kittymux-uninstall-{stamp}")
            if plan["receipt"].get("created") and not kept and not path.is_symlink():
                path.unlink()
            else:
                atomic(path.resolve(), kept)
    for item in plan["files"] + ([plan["font"]] if plan["font"] else []) + sorted(
            plan["links"], key=lambda item: Path(item).name == "kirx"):
        Path(item).unlink(missing_ok=True)


def unsafe_purge_reason(path: str, home: str | None = None) -> str | None:
    """Why `uninstall --purge` must NOT delete `path` (it comes from $KITTYMUX_STATE, which can be mistyped): the root, your home or anything above it, a symlink, or a directory that
    does not look like kittymux's own (named `kittymux`, or holding files only kittymux writes). None = safe."""
    home = os.path.realpath(home or os.path.expanduser("~"))
    try:
        real = os.path.realpath(path)
        if os.path.islink(path):
            return f"{path} is a symlink"
        if not os.path.isdir(real):
            return None                                     # nothing there: nothing to delete
        if real == "/" or real == home or home.startswith(real.rstrip("/") + "/"):
            return f"{real} is your home directory or one above it"
        ours = ("inbox.jsonl", "agent-sessions.json", "scan-", "panes-", "layout-", "decisions-", "notify-mute-until", "sessions")
        names = os.listdir(real)
        if os.path.basename(real) != "kittymux" and not any(n.startswith(ours) for n in names):
            return f"{real} does not look like a kittymux state directory (set KITTYMUX_STATE to a directory named 'kittymux', or delete it yourself)"
    except OSError as e:
        return str(e)
    return None


def uninstall(argv: list[str]) -> int:
    """Take kittymux back out of kitty: the include lines, symlinks, generated files, icon font and
    Claude hooks. Dry run unless --yes; the state dir (layouts, caches) only goes with --purge."""
    yes, purge = "--yes" in argv, "--purge" in argv
    if not yes:
        return _remove(yes, purge)
    data = Path(os.getenv("XDG_DATA_HOME") or Path.home() / ".local/share") / "kirx"
    try:
        with transaction(data):
            return _remove(yes, purge)
    except (OSError, ValueError) as exc:
        raise SystemExit(f"kirX uninstall failed: {exc}") from None


def _remove(yes, purge):
    font_dir = os.path.join(os.environ.get("XDG_DATA_HOME", os.path.expanduser("~/.local/share")), "fonts")
    bin_dir = os.environ.get("XDG_BIN_HOME") or os.path.expanduser("~/.local/bin")
    plan = plan_uninstall(CFG, HOME_DIR, font_dir, bin_dir)
    print(c("1", "kirx uninstall") + ("" if yes else c("2", "  (dry run — nothing is changed)")))
    for ln in plan["conf_lines"]:
        print(f"  kitty.conf  - {ln}")
    for path in plan["links"] + plan["files"] + ([plan["font"]] if plan["font"] else []):
        print(f"  remove      {path}")
    print(f"  Claude Code hooks: `kirx hooks --remove`" + ("" if yes else " (would run)"))
    if purge:
        print(f"  state dir   {STATE}")
    found = plan["conf_lines"] or plan["links"] or plan["files"] or plan["font"]
    if not found:
        print(f"  {OK} nothing of kirX is installed in {CFG}")
    if not yes:
        print("\nrerun with --yes to do it" + (" (and --purge also deletes the state dir)" if not purge else ""))
        return 0
    apply_uninstall(plan, CFG, str(time.time_ns()))
    from .hooks import hooks
    hooks(["--remove"])
    if purge:
        why = unsafe_purge_reason(STATE)
        if why:
            print(f"{BAD} not deleting the state dir: {why}", file=sys.stderr)
        else:
            shutil.rmtree(STATE, ignore_errors=True)
    refresh_fonts(font_dir)
    if plan["receipt"] or (found and os.path.isdir(CFG)):
        # Last, so that an interrupted removal repeats. What is still there now is yours: no later run may take it for ours.
        write(Path(CFG) / RECEIPT, REMOVED)
    print(f"\n{OK} removed. Running kitties keep their loaded config until reloaded (ctrl+shift+alt+r) or restarted;")
    print("  until then their tab bar keeps working. Your kitty.conf backup: kitty.conf.bak.kittymux-uninstall-*")
    return 0
