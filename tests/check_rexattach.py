"""Cross-check a private Kitty's reported attach argv against its running child."""
import json
import os
from pathlib import Path
import sys

root = Path(__file__).resolve().parents[1]
expected = os.environ.get("KIRX_REX_ATTACH")
count = 0
for window in (w for o in json.load(sys.stdin) for t in o["tabs"] for w in t["windows"]):
    uv = window.get("user_vars", {})
    if not uv.get("kittymux_rex_block"):
        continue
    proc = Path("/proc", str(window["pid"]))
    cmd = window["cmdline"]
    assert cmd[1:] == [str(root / "bin/kittymux"), "rex", "attach", "-S", uv["kittymux_rex_server"],
                       "--", uv["kittymux_rex_block"]], cmd
    assert (proc / "cmdline").read_bytes().split(b"\0")[:-1] == list(map(os.fsencode, cmd))
    assert os.path.samefile(proc / "exe", cmd[0])
    actual = "native" if (proc / "exe").resolve().name == "kirx-rex-attach" else "python"
    assert not expected or actual == expected, (actual, expected)
    count += 1
assert count
print(f"  ok   verified {count} {actual} attach processes against /proc")
