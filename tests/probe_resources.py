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
    # This process stands in for kitty. Its children have distinct footprints: heavy CPU+mem, idle, forked shared mem, and a nested kitty client.
    pid = os.getpid()
    env = dict(os.environ, HOME=str(home), KITTYMUX_STATE=str(home), KITTYMUX_SOCKET_DIRS=str(home),
               KITTY_LISTEN_ON="", KITTYMUX_TARGET="", PATH=f"{home}:" + os.environ["PATH"])
    with socket.socket(socket.AF_UNIX) as sock:
        sock.bind(str(home / f"mykitty-{pid}"))
        stub = home / "kitty"
        stub.write_text('#!/bin/sh\ncat "$HOME/listing"\n')
        stub.chmod(0o700)
        (home / f"scan-{pid}.json").write_text(json.dumps({
            "1": {"agent": "codex"}, "2": {"agent": "claude"}, "3": {"agent": "gemini"}, "4": {"agent": "opencode"},
        }))
        heavy_code = """import time
buf = bytearray(32 * 1024 * 1024)
end = time.monotonic() + 10
print("ready", flush=True)
while time.monotonic() < end:
    pass
"""
        shared_code = """import os, signal, time
buf = bytearray(32 * 1024 * 1024)
for i in range(0, len(buf), 4096):
    buf[i] = 1
child = os.fork()
if child == 0:
    time.sleep(60)
    os._exit(0)
def stop(*_):
    try:
        os.kill(child, signal.SIGTERM)
        os.waitpid(child, 0)
    except OSError:
        pass
    os._exit(0)
signal.signal(signal.SIGTERM, stop)
print("ready", flush=True)
time.sleep(60)
"""
        with subprocess.Popen([sys.executable, "-c", heavy_code], stdout=subprocess.PIPE) as heavy, \
                subprocess.Popen(["sleep", "60"]) as light, \
                subprocess.Popen([sys.executable, "-c", shared_code], stdout=subprocess.PIPE) as shared:
            try:
                assert heavy.stdout.readline() == b"ready\n"
                assert shared.stdout.readline() == b"ready\n"
                windows = [
                    {"id": 1, "pid": heavy.pid},
                    {"id": 2, "pid": light.pid},
                    {"id": 3, "pid": shared.pid},
                    {"id": 4, "pid": light.pid, "foreground_processes": [{"cmdline": ["kitty"]}]},
                ]
                (home / "listing").write_text(json.dumps([{"id": 1, "tabs": [{"id": 1, "windows": windows}]}]))

                def refresh():
                    out = json.loads(subprocess.check_output([ROOT / "bin/kirx", "activity", "--json"], env=env, timeout=6))["windows"]
                    return {w["w"]: w["resources"] for w in out}
                first = refresh()
                assert all(first[w]["cpu_percent"] is None for w in (1, 2, 3)), "one reading cannot know CPU"
                assert first[4] == {"source": "client", "client": "kitty", "memory_bytes": None, "cpu_percent": None}
                time.sleep(1.1)
                rows = refresh()
                a, b, c, d = rows[1], rows[2], rows[3], rows[4]
                assert a["source"] == b["source"] == c["source"] == "tree"
                assert a["memory_bytes"] > b["memory_bytes"] + 24 * 1024**2
                assert a["cpu_percent"] > 20 and b["cpu_percent"] < 1
                # Forked 32 MiB CoW buffer: RSS would sum to ~80+ MiB, PSS stays near ~36-48 MiB.
                assert 28 * 1024**2 < c["memory_bytes"] < 56 * 1024**2, f"shared memory double-counted: {c['memory_bytes']}"
                assert d == {"source": "client", "client": "kitty", "memory_bytes": None, "cpu_percent": None}
                print(f"PASS private panes: heavy={a['memory_bytes']//1024**2}MiB/{a['cpu_percent']}%, light={b['memory_bytes']//1024**2}MiB/{b['cpu_percent']}%, shared_fork={c['memory_bytes']//1024**2}MiB (PSS), client={d['client']}")
            finally:
                for p in (heavy, light, shared):
                    p.terminate()
                for p in (heavy, light, shared):
                    try:
                        p.wait(timeout=3)
                    except subprocess.TimeoutExpired:
                        p.kill()
                        p.wait()


if __name__ == "__main__":
    with tempfile.TemporaryDirectory() as directory:
        exercise(Path(directory))
