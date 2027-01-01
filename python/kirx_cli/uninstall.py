import json
import os
from pathlib import Path
import re
import shutil
import sys
import time

from . import HOME_DIR
from .install_tx import atomic, fingerprint, refresh_fonts, transaction
from .setup import BEGIN, END, RECEIPT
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
    conf = os.path.join(cfg_dir, "kitty.conf")
    record = Path(cfg_dir) / RECEIPT
    if record.is_file():
        receipt = json.loads(record.read_text())
        files, links = [], []
        for name, expected in receipt["files"].items():
            p = Path(name)
            if p.parent not in (Path(cfg_dir), Path(font_dir), Path(bin_dir or cfg_dir)):
                continue
            if (p.is_symlink() or p.is_file()) and fingerprint(p) == expected:
                (links if p.is_symlink() else files).append(name)
        return dict(files=files, links=links, font=None,
                    conf_lines=receipt["block"].splitlines(), receipt=receipt)
    ours = {f"include {os.path.join(cfg_dir, n)}" for n in ("kittymux-keys.conf", "kittymux-leader.conf",
                                                            "include-tab-edge.conf")}
    ours |= {f"include {os.path.join(home_dir, 'kittymux.conf')}",
             f"geninclude {os.path.join(home_dir, 'python', 'kittymux_layout.py')}"}
    try:
        with open(conf, encoding="utf-8") as f:
            lines = [ln.rstrip("\n") for ln in f]
    except OSError:
        lines = []
    py_dir = os.path.join(home_dir, "python")
    links = []
    try:
        for name in sorted(os.listdir(cfg_dir)):
            path = os.path.join(cfg_dir, name)
            if (name in ("tab_bar.py", "window_title_bar.py") or name.startswith("kittymux_")) and os.path.islink(path) \
                    and os.path.realpath(path).startswith(os.path.realpath(py_dir) + os.sep):
                links.append(path)
    except OSError:
        pass
    if bin_dir:
        for name in ("kittymux", "kirx", "kirx-mcp"):
            cmd = os.path.join(bin_dir, name)
            target = os.path.join(home_dir, "bin", name)
            if os.path.islink(cmd) and os.path.realpath(cmd) == os.path.realpath(target):
                links.append(cmd)
    files = [os.path.join(cfg_dir, n) for n in _MANAGED_FILES if os.path.isfile(os.path.join(cfg_dir, n))
             and (n != "open-actions.conf" or _is_ours(os.path.join(cfg_dir, n)))]
    font = os.path.join(font_dir, "kittymux-icons.ttf")
    return {"conf_lines": [ln for ln in lines if ln.strip() in ours], "links": links, "files": files,
            "font": font if os.path.isfile(font) else None}


def apply_uninstall(plan: dict, cfg_dir: str, stamp: str) -> None:
    """Carry the plan out. kitty.conf is backed up first; only the exact lines install.sh added go."""
    conf = os.path.join(cfg_dir, "kitty.conf")
    if "receipt" in plan and os.path.isfile(conf):
        receipt = plan["receipt"]
        path = Path(conf)
        data = path.read_bytes()
        block = receipt["block"].encode()
        if block not in data:
            if BEGIN in data or END in data:
                raise SystemExit("Managed kirX section changed. Restore that section before uninstalling.")
            # An earlier invocation already removed the managed section.
        else:
            shutil.copy2(conf, f"{conf}.bak.kittymux-uninstall-{time.time_ns()}")
            if receipt.get("separator") and b"\n" + block in data:
                block = b"\n" + block
            kept = data.replace(block, b"", 1)
            if receipt.get("legacy"):
                legacy = {line.encode() for line in receipt["legacy"]}
                kept = b"".join(line for line in kept.splitlines(keepends=True) if line.rstrip(b"\r\n") not in legacy)
            if receipt.get("created") and not kept and not path.is_symlink():
                path.unlink()
            else:
                atomic(path.resolve(), kept)
    elif plan["conf_lines"] and os.path.isfile(conf):
        shutil.copy2(conf, f"{conf}.bak.kittymux-uninstall-{stamp}")
        with open(conf, encoding="utf-8") as f:
            kept = [ln for ln in f.read().split("\n") if ln.strip() not in set(plan["conf_lines"])]
        text = re.sub(r"\n{3,}", "\n\n", "\n".join(kept)).rstrip("\n") + "\n"
        with open(conf, "w", encoding="utf-8") as f:
            f.write(text)
    # Keep the command available until the last possible step.
    for path in plan["files"] + ([plan["font"]] if plan["font"] else []) + sorted(
            plan["links"], key=lambda item: Path(item).name == "kirx"):
        Path(path).unlink(missing_ok=True)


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
    if not (plan["conf_lines"] or plan["links"] or plan["files"] or plan["font"]):
        print(f"  {OK} nothing of kirX is installed in {CFG}")
    if not yes:
        print("\nrerun with --yes to do it" + (" (and --purge also deletes the state dir)" if not purge else ""))
        return 0
    apply_uninstall(plan, CFG, time.strftime("%Y%m%d-%H%M%S"))
    from .hooks import hooks
    hooks(["--remove"])
    if purge:
        why = unsafe_purge_reason(STATE)
        if why:
            print(f"{BAD} not deleting the state dir: {why}", file=sys.stderr)
        else:
            shutil.rmtree(STATE, ignore_errors=True)
    refresh_fonts(font_dir)
    if "receipt" in plan:
        (Path(CFG) / RECEIPT).unlink(missing_ok=True)
    print(f"\n{OK} removed. Running kitties keep their loaded config until reloaded (ctrl+shift+alt+r) or restarted;")
    print("  until then their tab bar keeps working. Your kitty.conf backup: kitty.conf.bak.kittymux-uninstall-*")
    return 0
