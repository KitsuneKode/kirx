"""Time complete launchers against a private snapshot. Run after conformance_hooks.py."""
import argparse
import json
import math
import os
from pathlib import Path
import socket
import statistics
import subprocess
import tempfile
import time

ROOT = Path(__file__).resolve().parents[1]


def fixture(root):
    env = dict(PATH=os.environ["PATH"], HOME=root, KITTYMUX_STATE=root, KITTYMUX_SOCKET_DIRS=root,
               XDG_RUNTIME_DIR=root, REX_AUTOSTART="0", LC_ALL="C.UTF-8")
    windows = [dict(kitty_pid=pid, tabs=[
        dict(tab_id=i, title=f"Editor 界 {i}", since=1234.125, active=i == 1,
             members=[dict(window_id=i, kind="pane", active=True)]) for i in range(1, 9)])
        for pid in (os.getpid(), os.getppid())]
    path = Path(root) / "tabs.json"
    path.write_text(json.dumps(dict(version=1, windows=windows), ensure_ascii=False))
    path.chmod(0o600)
    return env


def measure(label, variants, data, runs):
    samples = {k: [] for k in variants}
    reference = None
    for i in range(-5, runs):
        for key in list(variants)[::1 if i % 2 else -1]:
            cmd, env = variants[key]
            t = time.perf_counter_ns()
            output = subprocess.check_output(cmd, input=data, env=env, timeout=4)
            elapsed = (time.perf_counter_ns() - t) / 1e6
            if label == "inbox":
                doc = json.loads(output)
                del doc["updated"]
                output = doc
            if reference is None:
                reference = output
            if output != reference:
                raise RuntimeError(f"{label} output changed")
            if i >= 0:
                samples[key].append(elapsed)
    for key, values in samples.items():
        cmd, env = variants[key]
        # GNU time starts after Python fork/exec, so its RSS excludes this interpreter.
        rss = [int(subprocess.run(["/usr/bin/time", "-f", "%M", *cmd], input=data, check=True, env=env,
                                  stdout=subprocess.DEVNULL, stderr=subprocess.PIPE).stderr) for _ in range(10)]
        p95 = sorted(values)[math.ceil(runs * 0.95) - 1]
        print(f"{label:10} {key:8} n={runs} median={statistics.median(values):.3f} ms p95={p95:.3f} ms peak={max(rss)} KiB",
              flush=True)


def reads(tmp, before, runs):
    root = Path(tmp)
    env = fixture(tmp)
    env["PATH"] = f"{tmp}:{env['PATH']}"
    pid = os.getpid()
    events = [dict(op="add", id=f"sample-{i}", t=i + 0.1, pid=pid, w=str(i), status="unread",
                   agent="codex", title="雪😀", kind="question", severity="needs-you",
                   sources=["hook"], body="Continue?") for i in range(20)]
    events.append(dict(op="ack", t=21, ids=[e["id"] for e in events[:4]]))
    (root / "inbox.jsonl").write_text("\n".join(map(json.dumps, events)))
    stub = root / "kitty"
    stub.write_text("""#!/bin/sh
echo '[{"tabs":[{"id":1,"title":"Editor","windows":[{"id":1,"title":"Editor"}]}]}]'
""")
    stub.chmod(0o700)
    scan = root / f"scan-{pid}.json"
    with socket.socket(socket.AF_UNIX) as server:
        server.bind(str(root / f"mykitty-{pid}"))
        server.listen()
        scan.write_text("{}")
        for label, args in (("target", ["target", f"kitty:{pid}:1"]), ("inbox", ["inbox", "--json"]),
                            ("activity", ["activity", "--json"]), ("populated", ["activity", "--json"])):
            if label == "populated":
                scan.write_text(json.dumps({"1": dict(agent="codex", state="working")}))
            code = subprocess.run([ROOT / "native/target/release/kirx-read", *args], env=env,
                                  stdout=subprocess.DEVNULL, timeout=4).returncode
            if code != (75 if label == "populated" else 0):
                raise RuntimeError(f"{label} took the wrong path")
            variants = {mode: ([base / "bin/kirx", *args], dict(env, KIRX_NATIVE_HOOKS=mode))
                        for mode, base in (("python", before), ("native", ROOT))}
            measure(label, variants, b"", runs)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--reads", action="store_true", help="time target, inbox and activity only")
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--before", type=Path, help="optional directory containing original bin/ launchers and python/")
    args = parser.parse_args()
    for name, version in (("status", 2), ("read", 3)):
        exe = ROOT / "native/target/release" / f"kirx-{name}"
        if not subprocess.check_output([exe, "--kirx-abi"]).startswith(f"{name}-{version}-".encode()):
            raise SystemExit(f"build {exe} first")
    with tempfile.TemporaryDirectory() as tmp:
        if args.reads:
            return reads(tmp, args.before or ROOT, args.runs)
        env = fixture(tmp)
        for label, argv, data in (
            ("working", ["mux-status", "--print", "working"], b""),
            ("waiting", ["mux-status", "--print", "waiting"], b'{"message":"Allow this edit?"}'),
            ("done", ["mux-status", "--print", "done"], b'{"last_assistant_message":"Done. Continue?"}'),
            ("tabs", ["kirx", "tabs", "--json"], b""),
        ):
            before = args.before or ROOT
            variants = {mode: ([base / "bin" / argv[0], *argv[1:]], dict(env, KIRX_NATIVE_HOOKS=mode))
                        for mode, base in (("python", before), ("native", ROOT))}
            measure(label, variants, data, args.runs)


if __name__ == "__main__":
    main()
