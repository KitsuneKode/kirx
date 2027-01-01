"""Time complete launchers against a private snapshot. Run after conformance_hooks.py."""
import argparse
import json
import math
import os
from pathlib import Path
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


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--runs", type=int, default=200)
    parser.add_argument("--before", type=Path, help="optional directory containing original bin/ launchers and python/")
    args = parser.parse_args()
    for name, abi in (("status", "status-2"), ("tabs", "tabs-1")):
        exe = ROOT / "native/target/release" / f"kirx-{name}"
        if subprocess.check_output([exe, "--kirx-abi"]) != f"{abi}\n".encode():
            raise SystemExit(f"build {exe} first")
    with tempfile.TemporaryDirectory() as tmp:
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
