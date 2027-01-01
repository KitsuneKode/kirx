"""Run a reviewed snapshot, either here or as a visible kitty child."""
import codecs
import json
import os
from pathlib import Path
import selectors
import signal
import subprocess
import sys
import tempfile
import time


def clean(line):
    return "".join(c for c in line if c.isprintable())


def execute(folder, argv, context, visible=False, timeout=30, env=None):
    # A regular file for stdin avoids deadlock if the action writes before
    # consuming a large screen. Keep only the tail even on unlimited output.
    with tempfile.TemporaryFile(dir=folder) as src:
        src.write(json.dumps(context).encode() + b"\n")
        src.seek(0)
        env = dict(os.environ if env is None else env)
        env["PATH"] = str(Path(__file__).resolve().parents[2] / "bin") + os.pathsep + env.get("PATH", os.defpath)
        try:
            proc = subprocess.Popen(argv, cwd=folder / "files", env=env, stdin=src, stdout=subprocess.PIPE,
                                    stderr=subprocess.STDOUT, start_new_session=True)
        except OSError as e:
            return 126, clean(str(e))
        end = time.monotonic() + timeout
        tail = b""
        decoder = codecs.getincrementaldecoder("utf8")(errors="replace")
        with proc, selectors.DefaultSelector() as events:
            events.register(proc.stdout, selectors.EVENT_READ)
            try:
                while time.monotonic() < end and events.select(max(0, end - time.monotonic())):
                    block = os.read(proc.stdout.fileno(), 16384)
                    if not block:
                        code = proc.wait(timeout=max(0, end - time.monotonic()))
                        last = tail.rstrip(b"\r\n").rsplit(b"\n", 1)[-1]
                        return code if code >= 0 else 128 - code, clean(last.decode(errors="replace"))[-240:]
                    tail = (tail + block)[-8192:]
                    if visible:
                        # Keep line breaks, never replay terminal commands.
                        text = decoder.decode(block)
                        sys.stdout.write("".join(c for c in text if c.isprintable() or c in "\n\t"))
                        sys.stdout.flush()
            except subprocess.TimeoutExpired:
                pass
            finally:
                if proc.returncode is None:
                    try:
                        os.killpg(proc.pid, signal.SIGKILL)
                    except ProcessLookupError:
                        pass
    return 124, "Timed out"


if __name__ == "__main__":
    folder = Path(sys.argv[1])
    argv, context = json.loads((folder / "job").read_text())
    code, line = execute(folder, argv, context, visible=True)
    print(f"\nExit {code}  {line}", flush=True)
    tmp = folder / "writing"
    tmp.write_text(json.dumps([code, line]))
    tmp.replace(folder / "result")
    sys.exit(code)
