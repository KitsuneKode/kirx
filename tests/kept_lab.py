"""A private Rex server, a private screen and private kitties with kirX, for everything that checks tabs kept in Rex. Nothing here talks
to the user's own server, kitty or display: each has its own home, runtime folder, sockets and state, and `close` ends what was started."""
import itertools
import json
import os
from pathlib import Path
import shutil
import signal
import socket
import subprocess
import tempfile
import time

ROOT = Path(os.environ.get("KMX_TREE") or Path(__file__).resolve().parents[1])
HERE = Path(__file__).resolve().parent
NEEDS = ("rex", "kitty", "kitten", "Xvfb", "xdotool")


def missing() -> str:
    gone = [n for n in NEEDS if not shutil.which(n)]
    if not gone and not (ROOT / "native/target/release/kirx-rex-attach").exists():
        gone = ["the native client (cargo build --release --manifest-path native/Cargo.toml)"]
    return ", ".join(gone)


def until(label, good, wait=8.0, step=.02):
    end = time.monotonic() + wait
    while not (got := good()):
        if time.monotonic() > end:
            raise AssertionError(label() if callable(label) else label)
        time.sleep(step)
    return got


def end(p, wait=15):
    """Stop one that we started, and take its exit status, whatever it does."""
    if p.poll() is None:
        p.terminate()
        try:
            p.wait(wait)
        except subprocess.TimeoutExpired:
            p.kill()
            p.wait()


class Lab:
    def __init__(self, size="1100x720", shell="/bin/bash", screen=True):
        self.home = Path(tempfile.mkdtemp(prefix="kept.", dir=os.environ.get("TMPDIR")))
        for d in ("home", "run", "rexrun", "state", "rexstate"):
            (self.home / d).mkdir(mode=0o700)
        (self.home / "bin").mkdir()
        fake = self.home / "bin/claude"
        fake.write_text("#!/bin/bash\nprintf '> \\n'\n[[ $# = 0 ]] && exec -a claude sleep 100000\nexec -a claude bash -c 'sleep 100000; :' \"$@\"\n")
        fake.chmod(0o755)
        rc = 'PS1="ready> "\nHISTFILE=\n'
        (self.home / "home/.bashrc").write_text(rc)
        (self.home / "home/.zshrc").write_text('PS1="ready> "\nunset HISTFILE\n')
        self.sock = f"unix://{self.home}/rex.sock"
        self.started, self.server, self.kitties, self.numbers = [], None, [], itertools.count(1)
        # The server's own environment is poor on purpose: a tab must not depend on it.
        self.base = {k: os.environ[k] for k in ("PATH", "LANG", "USER", "TMPDIR") if k in os.environ}
        self.base["PATH"] = f"{self.home}/bin:{self.base['PATH']}"
        self.base |= {"HOME": str(self.home / "home"), "SHELL": shell}
        if screen:
            number = self.home / "display"
            number.touch()
            x = subprocess.Popen(["bash", "-c", 'exec 3>"$1"; exec bash "$2" -screen 0 "$3"', "x", str(number), str(HERE / "xvfb.sh"), size + "x24"],
                                 stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            self.started.append(x)
            until("SKIP: Xvfb would not start", lambda: number.read_text().strip())
            self.display = ":" + number.read_text().strip()

    # ── Rex ──
    def start_server(self, *more):
        env = {**self.base, "XDG_RUNTIME_DIR": str(self.home / "rexrun"), "REX_AUTOSTART": "0"}
        with open(self.home / "rex.log", "a") as log:
            self.server = subprocess.Popen(["rex", "server", "run", "--listen", self.sock, "--state-dir", str(self.home / "rexstate"), "--no-fs", *more],
                                           env=env, stdin=subprocess.DEVNULL, stdout=log, stderr=subprocess.STDOUT, start_new_session=True)
        self.started.append(self.server)
        until("the private Rex server did not start", self.answers)

    def answers(self):
        try:
            with socket.socket(socket.AF_UNIX) as s:
                s.connect(self.sock.removeprefix("unix://"))
                return True
        except OSError:
            return False

    def stop_server(self, sig=signal.SIGTERM):
        self.server.send_signal(sig)
        self.server.wait(15)

    def rex(self, *args):
        env = {**self.base, "XDG_RUNTIME_DIR": str(self.home / "rexrun")}
        return subprocess.run(["rex", "--autostart=false", "-S", self.sock, *args], env=env, capture_output=True, text=True, timeout=20)

    def blocks(self):
        """{block id: its session's label} of every terminal the server has."""
        out = {}
        for s in json.loads(self.rex("ls", "--json").stdout or "{}").get("sessions") or []:
            data = json.loads(self.rex("block", "ls", "-s", s["session_id"], "--json").stdout or "[]")
            for b in data if isinstance(data, list) else data["blocks"]:
                out[b["block_id"]] = s["label"]
        return out

    # ── kitty ──
    def kitty(self, *args, conf="", env=None, state="state"):
        n = next(self.numbers)
        cfg, run = self.home / f"cfg{n}", self.home / "run"
        cfg.mkdir(mode=0o700)
        for f in [*(ROOT / "python").glob("kittymux_*.py"), ROOT / "python/tab_bar.py", ROOT / "python/window_title_bar.py"]:
            (cfg / f.name).symlink_to(f)
        keys = (ROOT / "kittymux-keys.conf.tpl").read_text().replace("@KITTYMUX_HOME@", str(ROOT)).replace("@KITTYMUX_LEADER@", "ctrl+space")
        (cfg / "keys.conf").write_text(keys)
        (cfg / "kitty.conf").write_text(f"""allow_remote_control socket-only
listen_on unix:{run}/mykitty
confirm_os_window_close 0
update_check_interval 0
cursor_blink_interval 0
enable_audio_bell no
include {ROOT}/kittymux.conf
watcher {ROOT}/python/pane-state.py
geninclude {ROOT}/python/kittymux_layout.py
include keys.conf
{conf}
""")
        env = {**self.base, "XDG_RUNTIME_DIR": str(run), "XDG_CONFIG_HOME": str(self.home / "home/.config"), "XDG_STATE_HOME": str(self.home / "home/st"),
               "KITTY_CONFIG_DIRECTORY": str(cfg), "KITTY_CACHE_DIRECTORY": str(self.home / "cache"), "KITTYMUX_STATE": str(self.home / state),
               "KITTYMUX_SOCKET_DIRS": str(run), "KITTYMUX_NOTIFY": "0", "KITTYMUX_JOURNAL": "0", "KITTYMUX_REX_PERSIST": "1", "REX_AUTOSTART": "0", "REX_SERVER": self.sock,
               "KITTYMUX_REX_ENDPOINT": self.sock, "DISPLAY": self.display, "LIBGL_ALWAYS_SOFTWARE": "1", "__GLX_VENDOR_LIBRARY_NAME": "mesa",
               "KITTYMUX_CLAUDE_HOME": str(self.home / "home/.claude"), **(env or {})}
        k = Kitty(self, env, n, args)
        self.kitties.append(k)
        return k

    def close(self, keep=False):
        for p in [*(k.proc for k in self.kitties), *reversed(self.started)]:          # one that hangs does not keep the others alive
            end(p)
        if not keep:
            shutil.rmtree(self.home, ignore_errors=True)


class Kitty:
    def __init__(self, lab, env, n, args):
        self.lab, self.env, self.n = lab, env, n
        self.log = lab.home / f"kitty{n}.log"
        self.proc = subprocess.Popen(["kitty", "-o", "linux_display_server=x11", *args], env=env, cwd=env["HOME"],
                                     stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=open(self.log, "w"))
        self.sock = f"unix:{env['XDG_RUNTIME_DIR']}/mykitty-{self.proc.pid}"
        try:
            until(lambda: f"kitty {n} did not start: {self.log.read_text()[-800:]}", lambda: self.rc("ls", ok=False), 30)
        except BaseException:
            end(self.proc, 3)                          # nobody else knows it yet
            raise

    def rc(self, *args, ok=True, stdin=None):
        got = subprocess.run(["kitten", "@", "--to", self.sock, *args], capture_output=True, text=True, env=self.env, input=stdin, timeout=20)
        assert not ok or got.returncode == 0, got.stderr
        return got.stdout.strip() if got.returncode == 0 else ""

    def ls(self):
        return json.loads(self.rc("ls"))

    def panes(self):
        return {w["id"]: {**w, "tab": t["id"], "tab_title": t["title"], "os": o["id"]} for o in self.ls() for t in o["tabs"] for w in t["windows"]}

    def text(self, wid, extent="screen"):
        return self.rc("get-text", "--match", f"id:{wid}", "--extent", extent, ok=False)

    def type(self, wid, text):
        self.rc("send-text", "--match", f"id:{wid}", "--stdin", stdin=text)

    def cli(self, *args, pane=None, ok=True, **env):
        pane = pane or next(iter(self.panes()))
        got = subprocess.run([str(ROOT / "bin/kirx"), *args], env={**self.env, "KITTY_LISTEN_ON": self.sock, "KITTY_PID": str(self.proc.pid),
                                                                     "KITTY_WINDOW_ID": str(pane), **env}, capture_output=True, text=True, timeout=40)
        assert not ok or got.returncode == 0, (args, got.stdout, got.stderr)
        return got.stdout

    def key(self, *chords):
        env = {**self.env}
        wid = subprocess.run(["xdotool", "search", "--onlyvisible", "--pid", str(self.proc.pid)], env=env, capture_output=True, text=True).stdout.split()
        subprocess.run(["xdotool", "windowfocus", "--sync", wid[0]], env=env, check=True)
        subprocess.run(["xdotool", "key", "--clearmodifiers", *chords], env=env, check=True)

    def picture(self, path):
        subprocess.run(["import", "-display", self.env["DISPLAY"], "-window", "root", str(path)], check=True)

    def stop(self, sig=signal.SIGTERM):
        if self.proc.poll() is None:
            self.proc.send_signal(sig)
            self.proc.wait(15)
