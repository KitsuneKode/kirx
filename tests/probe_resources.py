"""Real Linux parent/child accounting through the CLI, without contacting any kitty."""
import json
import os
from pathlib import Path
import socket
import subprocess
import sys
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def exercise(home):
    # This process stands in for kitty. Its two children have very different footprints.
    pid = os.getpid()
    env = dict(os.environ, HOME=str(home), KITTYMUX_STATE=str(home), KITTYMUX_SOCKET_DIRS=str(home),
               KITTY_LISTEN_ON="", KITTYMUX_TARGET="", PATH=f"{home}:" + os.environ["PATH"])
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(home / f"mykitty-{pid}"))
        stub = home / "kitty"
        stub.write_text('#!/bin/sh\ncat "$HOME/listing"\n')
        stub.chmod(0o700)
        (home / f"scan-{pid}.json").write_text(json.dumps({"1": {"agent": "codex"}, "2": {"agent": "claude"}}))
        code = """import time
buf = bytearray(32 * 1024 * 1024)
end = time.monotonic() + 10
print("ready", flush=True)
while time.monotonic() < end:
    pass
"""
        with subprocess.Popen([sys.executable, "-c", code], stdout=subprocess.PIPE) as heavy, \
                subprocess.Popen(["sleep", "60"]) as light:
            try:
                assert heavy.stdout.readline() == b"ready\n"
                windows = [{"id": 1, "pid": heavy.pid}, {"id": 2, "pid": light.pid}]
                (home / "listing").write_text(json.dumps([{"id": 1, "tabs": [{"id": 1, "windows": windows}]}]))

                def refresh():
                    return json.loads(subprocess.check_output([ROOT / "bin/kirx", "activity", "--json"], env=env, timeout=6))["windows"]
                assert all(w["resources"]["cpu_percent"] is None for w in refresh()), "one reading cannot know CPU"
                time.sleep(1.1)
                rows = refresh()
                assert len(rows) == 2 and all(w.get("resources") for w in rows), "activity lacks pane resources"
                a, b = [row["resources"] for row in rows]
                assert a["source"] == b["source"] == "tree"
                assert a["memory_bytes"] > b["memory_bytes"] + 24 * 1024**2
                assert a["cpu_percent"] > 20 and b["cpu_percent"] < 1
                print("PASS two private panes: distinct memory and CPU, no kitty contacted")
            finally:
                heavy.terminate()
                light.terminate()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory))
