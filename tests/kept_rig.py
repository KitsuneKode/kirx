"""The life of tabs kept in Rex, in private kitties (tests/smoke_kept.sh)."""
from concurrent.futures import ThreadPoolExecutor
import glob
import json
import os
import shutil
import signal
import subprocess
import sys
import time

from kept_lab import ROOT, Lab, missing, until

ENDED = "WhatranherehasEnded.".lower()


def flat(text: str) -> str:
    """Without the line breaks a narrow pane puts into a word."""
    return "".join(text.split()).lower()


def others(own: str) -> list:
    """How many windows every other kitty on this computer has: the same before and after."""
    out = []
    for sock in sorted(glob.glob("/tmp/mykitty-*") + glob.glob(os.path.join(os.environ.get("XDG_RUNTIME_DIR") or "/nonexistent", "mykitty-*"))):
        if not sock.startswith(own):
            got = subprocess.run(["kitten", "@", "--to", "unix:" + sock, "ls"], capture_output=True, text=True, timeout=10)
            if got.returncode == 0:
                out.append((sock, sum(len(t["windows"]) for o in json.loads(got.stdout) for t in o["tabs"])))
    return out


def alive(pid: int) -> bool:
    try:
        with open(f"/proc/{pid}/stat") as f:
            return f.read().rsplit(")", 1)[1].split()[0] not in "ZX"
    except OSError:
        return False


class Rig:
    def __init__(self):
        self.lab, self.env = Lab(), {"KITTYMUX_REX_PERSIST": "0"} if os.environ.get("KEPT_CONTROL") else {}
        self.before = others(str(self.lab.home))
        self.t = time.monotonic()

    def ok(self, what):
        print(f"ok: {what} ({time.monotonic() - self.t:.1f} s)", flush=True)
        self.t = time.monotonic()

    def start(self):
        self.k = self.lab.kitty(env=self.env)
        return self.k

    def shape(self):
        """{folder and program: the program's pid} by tab, as a person would see it."""
        tabs = {}
        for w in self.k.panes().values():
            tabs.setdefault(w["tab"], []).append((w["cwd"].rsplit("/", 1)[-1], self.pid(w)))
        return sorted(tabs.values())

    @staticmethod
    def pid(w):
        return int((w["user_vars"].get("kittymux_kept") or ":0:").split(":")[1])

    def settled(self, panes, wait=12):
        """Every pane but the plain ones says what it keeps."""
        until(lambda: f"{panes} kept panes, got {self.shape()}", lambda: sum(alive(self.pid(w)) for w in self.k.panes().values()) == panes, wait)
        return self.shape()

    def hide(self, k):
        """A tab of its own, closed with the key as a person does: its program runs on, and no window shows it."""
        n = int(k.rc("launch", "--type=tab"))
        until("the new tab is not kept", lambda: self.pid(k.panes()[n]))
        pid = self.pid(k.panes()[n])
        k.type(n, f"echo shown-$((0+{pid}))\r")
        until("no output", lambda: f"shown-{pid}" in k.text(n))
        until("no prompt", lambda: k.panes()[n]["at_prompt"])
        k.key("ctrl+shift+q")
        until("the key did not close the tab", lambda: n not in k.panes())
        assert alive(pid), "a tab that can be undone has ended"
        return pid

    def activity(self, k, other):
        """Each program is counted in the pane that shows it, in both kitties, and the project of one can be packed from it."""
        mine = next(i for i, w in k.panes().items() if w["at_prompt"] and "out-2" in k.text(i, "last_cmd_output"))
        top = self.lab.home / "home/project"
        for argv in (["init", "-q", "-b", "calm", str(top)], ["-C", str(top), "-c", "user.name=x", "-c", "user.email=x@localhost", "commit", "-q", "--allow-empty", "-m", "x"]):
            subprocess.run(["git", *argv], env=k.env, check=True)
        (top / "notes.txt").write_text("new\n")
        k.type(mine, f"cd {top}; {ROOT}/bin/kirx continue --dry-run > ../packed 2>&1; cd - > /dev/null\r")
        packed = self.lab.home / "home/packed"
        until(lambda: f"the project was not packed from a kept pane: {packed.exists() and packed.read_text()}",
              lambda: packed.exists() and "project, branch calm" in packed.read_text() and "notes.txt" in packed.read_text())
        k.type(mine, "python3 -c 'import time; held = b\"x\" * (96 << 20); print(\"held\", len(held)); time.sleep(600)'\r")
        until("no memory is held", lambda: "held 100663296" in k.text(mine))
        sizes = {}
        for asked in (k, other):
            rows = json.loads(asked.cli("activity", "--json", "--all-panes"))["panes"]
            got = {(r["pid"], r["w"]): (r["resources"] or {}).get("memory_bytes") for r in rows}
            there = {(x.proc.pid, i) for x in (k, other) for i in x.panes()}
            big = {at for at, size in got.items() if size and size > 90 << 20}
            assert set(got) == there and all(got.values()) and big == {(k.proc.pid, mine)}, f"{mine} holds 96 MiB: {got}"
            sizes = got
        k.type(mine, "\x03")
        agents = lambda: [w for w in json.loads(k.cli("activity", "--json"))["windows"] if w["pid"] == k.proc.pid]      # noqa: E731
        until(lambda: f"the agent has no memory: {agents()}", lambda: [w["agent"] for w in agents() if w["resources"] and w["resources"]["memory_bytes"]] == ["claude"], step=.3)
        self.ok(f"memory counts in the pane that shows the program, also with two kitties ({sum(sizes.values()) >> 20} MiB in all), and kirx continue packs its project")

    def run(self):
        lab = self.lab
        lab.start_server()
        home = lab.home / "home"
        for d in ("one", "two"):
            (home / d).mkdir()
        k = self.start()
        if self.env:
            time.sleep(1)
        else:
            self.settled(1)
            self.ok("the very first tab lives in Rex")
        first, = k.panes()
        k.type(first, f"cd {home}/one\r")
        a = int(k.rc("launch", "--type=tab", "--cwd", str(home / "two")))
        k.rc("launch", "--location=vsplit", "--cwd=current")
        secret = "filler" * 5
        k.rc("launch", "--type=tab", "claude", "--api-key", secret, "--model", "m")
        k.rc("launch", "--type=tab", "sleep", "5000")
        k.type(a, "echo marker-$((40+2)); sleep 7777\r")
        until("no marker", lambda: "marker-42" in k.text(a))
        if not self.env:
            self.settled(4)
        until("the folder does not follow", lambda: self.shape()[0][0][0] == "home" or any(n == "one" for t in self.shape() for n, _ in t))
        time.sleep(1)
        was, shells = self.shape(), [w["pid"] for w in k.panes().values()]
        saved = lab.home / f"state/sessions/autosave-{k.proc.pid}.kitty-session"
        if not self.env:
            until("the layout was not saved", lambda: saved.exists() and saved.read_text().count("KIRX_KEPT_WAS") == 4, 20)
            held = [str(f) for d in ("state", "run") for f in (lab.home / d).rglob("*") if f.is_file() and secret.encode() in f.read_bytes()]
            assert not held and "--model m" in saved.read_text() and "<redacted>" not in saved.read_text(), (held, saved.read_text())
        self.ok("shells, a split and an agent, and their layout is saved, without the agent's secret")

        split = next(i for i, w in k.panes().items() if w["tab"] == k.panes()[a]["tab"] and i != a)
        k.type(split, "echo out-$((1+1))\r")
        until("no output", lambda: "out-2" in k.text(split, "last_cmd_output"))
        was = self.shape()

        k.stop(signal.SIGKILL)
        pids = [p for t in was for _n, p in t if p] or shells
        time.sleep(.5)
        assert pids and all(map(alive, pids)), f"kitty was killed and took its programs along: {was}"
        t = time.monotonic()
        k = self.start()
        took = time.monotonic() - t
        kept = [t for t in was if any(p for _n, p in t)]
        got = self.settled(5)                                    # four as they were, and a shell where the program outside Rex was
        new = [t for t in got if t not in kept]
        assert len(got) == len(was) and [[n for n, _p in t] for t in new] == [["home"]], f"after a crash {got}, before {was}"
        extra = new[0][0][1]
        assert not any("5000" in str(w["foreground_processes"]) for w in k.panes().values()), "a program ran again that nobody started"
        kept, pids = got, pids + [extra]
        by = {self.pid(w): i for i, w in k.panes().items()}
        busy = next(i for p, i in by.items() if b"7777" in b"".join(open(c, "rb").read() for c in glob.glob(f"/proc/{p}/cmdline")) or "marker-42" in k.text(i))
        until(lambda: f"title {k.panes()[busy]['title']}", lambda: "sleep 7777" in k.panes()[busy]["title"])
        ready = lambda: next((i for i, w in k.panes().items() if w["at_prompt"] and "out-2" in k.text(i, "last_cmd_output")), None)
        until(lambda: f"no prompt to jump to: {[(w['at_prompt'], k.text(i, 'last_cmd_output')) for i, w in k.panes().items()]}", ready)
        assert not k.panes()[busy]["at_prompt"], "a shell that runs something is not at its prompt"
        self.ok(f"kitty killed: the same programs in the same tabs, splits, folders and titles, {took:.2f} s after the start")

        # Another kitty beside it: started together, and with the command that opens everything. The first one had just closed a tab.
        shut = self.hide(k)
        k.stop(signal.SIGKILL)
        with ThreadPoolExecutor(2) as both:
            one, two = both.map(lambda _: lab.kitty(env=self.env), range(2))
        self.k = k = max((one, two), key=lambda x: len(x.panes()))
        other = two if k is one else one
        assert self.settled(5) == kept and len(other.panes()) == 1, (self.shape(), other.panes())
        assert alive(shut) and [row.split()[0] for row in k.cli("left").splitlines() if row.endswith("  kept")] == [str(shut)], k.cli("left")
        k.cli("left", "end", str(shut))
        until("ending it left it there", lambda: not alive(shut))
        self.ok("a tab closed just before kitty was killed is not opened again; it is in Still running")
        self.activity(k, other)
        other.cli("rex", "restore", "--all", ok=False)
        time.sleep(1)
        assert len(other.panes()) == 1 and self.shape() == kept, f"what one kitty shows was opened in another: {other.panes()}"
        other.rc("close-window", "--match", "all", ok=False)
        other.proc.wait(10)
        until("its own shell runs on", lambda: len(lab.blocks()) == 5)
        self.ok("two kitties started at once: one shows everything, the other a new tab, and nothing is there twice")

        n = int(k.rc("launch", "--type=tab"))
        until("the new tab is not kept", lambda: self.pid(k.panes()[n]))
        pid = self.pid(k.panes()[n])
        k.rc("close-tab", "--match", f"window_id:{n}")
        until("a closed tab runs on", lambda: not alive(pid))
        until("its terminal is still in Rex", lambda: len(lab.blocks()) == 5)
        self.ok("closing a tab ends what ran in it")

        # A person closes one: out of sight, and the same program is back. The next one is still out of sight when the window goes.
        pid = self.hide(k)
        assert "kept" not in k.cli("left"), "a tab out of sight for undo is called left behind"
        k.cli("undo")
        back = next((i for i, w in k.panes().items() if self.pid(w) == pid), None)
        assert alive(pid) and back and f"shown-{pid}" in k.text(back), f"undo brought back something else: {self.shape()}"
        k.rc("close-tab", "--match", f"window_id:{back}")
        until("a closed tab runs on after undo", lambda: not alive(pid))
        hidden = self.hide(k)
        self.ok("undo brings back a kept tab with its program and its screen")

        # A shell that was at its prompt when its window went, and waits for an answer since.
        ident, pid = next((w["user_vars"]["kittymux_kept"].split(":")[0], self.pid(w)) for w in k.panes().values() if self.pid(w) == extra)
        k.type(next(i for i, w in k.panes().items() if self.pid(w) == extra), "\r")
        time.sleep(.5)
        k.rc("action", "close_os_window", ok=False)
        k.proc.wait(10)
        until("a tab closed on purpose runs on without kitty", lambda: not alive(hidden))
        lab.rex("block", "send", "--submit", "-b", "block:" + ident, f"read -e -p 'Active task ' x; echo $x > {home}/answered")
        time.sleep(1)
        kirx = lambda *a: subprocess.run([str(ROOT / "bin/kirx"), *a], env=k.env, capture_output=True, text=True)
        kirx("left", "end", "idle")
        assert alive(pid), "a shell that waited for an answer was taken for an idle one and ended"
        lab.rex("block", "send", "--submit", "-b", "block:" + ident, "yes")
        until("the answer did not arrive", lambda: (home / "answered").exists() and (home / "answered").read_text() == "yes\n")
        self.ok("a shell that waits for an answer in its editor is never ended")
        assert all(map(alive, pids)), "closing the window ended a program"
        left = kirx("left").stdout
        assert left.count("  kept") == 5 and "sleep" in left and "Claude Code" in left, left
        k = self.start()
        got = self.settled(5)
        assert got == kept, f"after closing {got}, before {kept}"
        self.ok("window closed: everything runs on, kirx left lists it, and the next kitty shows it")
        saved = lab.home / f"state/sessions/autosave-{k.proc.pid}.kitty-session"
        copy = saved.stat().st_mtime                             # it begins with the layout it opened
        until("the new kitty did not save its layout", lambda: saved.stat().st_mtime > copy, 10)

        lab.stop_server()
        lab.start_server()
        until(lambda: f"after a restart {self.shape()}", lambda: all(p not in pids and alive(p) for t in self.shape() for _n, p in t), 15)
        for i in k.panes():
            until(lambda: f"pane {i} does not say so: {k.text(i)!r}", lambda: ENDED in flat(k.text(i)))
        assert sorted(n for t in self.shape() for n, _p in t) == sorted(n for t in kept for n, _p in t), self.shape()
        self.ok("Rex restarted: each pane says what ended and has a new shell in its folder")
        self.shape_was = self.shape()

        # Rex puts a shell in place of each that ended with it. Somebody may use one before a window comes back to where it was.
        names = [w["user_vars"]["kittymux_kept"].split(":")[0] for w in k.panes().values()]
        until("the layout was not saved after Rex came back", lambda: all(n in saved.read_text() for n in names), 2)
        k.stop(signal.SIGKILL)                                   # at once, or the splits would be tabs of their own in the next kitty
        before = sorted(sorted(n for n, _p in t) for t in self.shape_was)
        old = set(lab.blocks())
        lab.stop_server()
        lab.start_server()
        mine = [v for v in (lab.home / "run/kirx/views").iterdir() if "block:" + v.name in old]
        for v in mine:
            lab.rex("block", "send", "--submit", "-b", "block:" + v.name, f"echo begun >> {home}/used; read x; echo $x >> {home}/used")
        until("the new shells take no command", lambda: (home / "used").exists() and (home / "used").read_text().count("begun") == len(mine))
        k = self.start()
        assert (got := sorted(sorted(n for n, _p in t) for t in self.settled(5))) == before, f"after a crash right after Rex came back {got}, before {before}"
        self.ok("killed as soon as Rex was back: the same tabs and splits")
        for v in mine:
            lab.rex("block", "send", "--submit", "-b", "block:" + v.name, "done")
        until(lambda: f"work in a shell of Rex was ended: {(home / 'used').read_text().split()}", lambda: (home / "used").read_text().count("done") == len(mine))
        listed = [line.split() for line in k.cli("left").splitlines() if line.endswith("  kept")]
        assert len(listed) >= len(mine) and all(row[-3].startswith("~") for row in listed), listed
        k.cli("left", "end", listed[0][0])
        until("ending one left it there", lambda: not alive(int(listed[0][0])))
        rest = [row[0] for row in (line.split() for line in k.cli("left").splitlines()) if row and row[-1] == "kept"]
        assert rest == [row[0] for row in listed[1:]] and all(alive(int(p)) for p in rest), (listed, rest)
        self.ok(f"what somebody runs in a shell that Rex started again is never ended by itself; {len(listed)} of them are listed, and one is ended by its number")

        k.cli("modal", "running", pane=next(w["id"] for o in k.ls() for t in o["tabs"] if t["is_active"] for w in t["windows"] if w["is_active"]))
        until("no page", lambda: any(w["user_vars"].get("kittymux_modal") for w in k.panes().values()))
        kinds = lambda: {w["user_vars"].get("kittymux_modal_kind") for w in k.panes().values()}
        until(lambda: f"Delete asked in another way than the small card: {kinds()}", lambda: "ask" in kinds() or k.key("Delete"), step=.5)
        k.key("Return")                                                                        # Cancel
        until("the question stayed", lambda: "ask" not in kinds())
        assert all(alive(int(p)) for p in rest), "Enter on the question ended something"
        self.ok("Delete in Still running asks in the small card, and Enter keeps it")

        lab.stop_server(signal.SIGKILL)
        until(lambda: f"no shells after Rex went: {[k.text(i) for i in k.panes()]}", lambda: all(ENDED in flat(k.text(i)) and w["at_prompt"] and "rex-attach" not in str(w["foreground_processes"]) for i, w in k.panes().items()), 15)
        assert sorted(w["cwd"].rsplit("/", 1)[-1] for w in k.panes().values()) == sorted(n for t in kept for n, _p in t), self.shape()
        t = time.monotonic()
        n = int(k.rc("launch", "--type=tab"))
        until("no ordinary tab without Rex", lambda: "ready>" in k.text(n))
        took = time.monotonic() - t
        assert took < 1.5 and not k.panes()[n]["user_vars"].get("kittymux_kept"), (took, k.panes()[n])
        self.ok(f"Rex gone: ordinary shells in the same folders, and a new tab opens in {took:.2f} s")
        k.rc("close-tab", "--match", f"window_id:{n}")

        # A reboot: nothing in memory is left, and Rex brings back empty terminals. A kitty for something else comes first.
        lab.start_server()
        k.stop()
        k = self.start()
        until("no tab with Rex back", lambda: k.panes())
        k.rc("launch", "--type=tab", "--cwd", str(home / "one"))
        k.rc("launch", "--location=vsplit", "--cwd", str(home / "two"))
        saved = lab.home / f"state/sessions/autosave-{k.proc.pid}.kitty-session"
        until("the layout was not saved again", lambda: saved.exists() and saved.read_text().count("KIRX_KEPT_WAS") == len(k.panes()), 25)
        shape = [[n for n, _p in t] for t in self.shape()]
        k.stop(signal.SIGKILL)
        lab.stop_server()
        shutil.rmtree(lab.home / "run")
        (lab.home / "run").mkdir(mode=0o700)
        lab.start_server()
        saved.rename(saved.with_name(f"autosave-{lab.server.pid}.kitty-session"))      # its number is somebody else's now
        other = lab.kitty("--class", "scratch")
        until("its shell is not kept", lambda: any(w["user_vars"].get("kittymux_kept") for w in other.panes().values()))
        k = self.start()
        until(lambda: f"after a reboot {self.shape()}, before {shape}", lambda: [[n for n, _p in t] for t in self.shape()] == shape, 12)
        for i in k.panes():
            until(lambda: f"pane {i} does not say so: {k.text(i)!r}", lambda: ENDED in flat(k.text(i)))
        self.ok("after a reboot: the same tabs, splits and folders, new shells, and each says so, also when another kitty came first")
        other.stop()
        assert others(str(lab.home)) == self.before, "another kitty on this computer changed"
        self.ok("no other kitty was touched")


def tell(lab, k):
    """What a person would look at next."""
    print(k.log.read_text()[-1500:])
    for f in [*(lab.home / "run/kirx").rglob("*"), *(lab.home / "run/kirx").glob(".kitty-session")]:
        if f.is_file():
            print("──", f.relative_to(lab.home), "\n" + f.read_text(errors="replace")[:1500])
    if k.proc.poll() is None:
        for i, w in k.panes().items():
            print("── pane", i, w["pid"], w["user_vars"], [p["cmdline"][:9] for p in w["foreground_processes"]], "\n" + k.text(i)[:400])


def main():
    if gone := missing():
        print("SKIP: needs " + gone)
        return 0
    rig = Rig()
    try:
        rig.run()
        print("PASS")
        return 0
    except AssertionError as err:
        print("FAIL:", err)
        for k in rig.lab.kitties[-1:]:
            tell(rig.lab, k)
        return 1
    finally:
        rig.lab.close()


if __name__ == "__main__":
    sys.exit(main())
