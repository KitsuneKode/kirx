"""Exercise the public CLI on a real PTY without a display or a user's server."""
import json
import os
from pathlib import Path
import shutil
import signal
import subprocess
import tempfile
import sys
import time

ROOT = Path(__file__).resolve().parents[1]
CLI = [ROOT / "bin/kirx", "app"]
TARGET = ["--ro", ROOT / "tests", "--", "python3", "app_fixture.py"]
sys.path.insert(0, str(ROOT / "python"))
from kirx_app import runtime

if not shutil.which("rex"):
    raise SystemExit(print("SKIP: install Rex to run the headless app rig"))


signal.signal(signal.SIGINT, signal.default_int_handler)      # a shell starts a background job with it ignored, and the children would inherit that


def run(*args, code=0):
    p = subprocess.run([*CLI, args[0], "--json", *args[1:]], text=True,
                       capture_output=True, timeout=55)
    assert p.returncode == code, (args, p.returncode, p.stdout[:500], p.stderr[:300])
    return json.loads(p.stdout)


with tempfile.TemporaryDirectory() as root:
    os.environ.update(TMPDIR=root, HOME=root, REX_AUTOSTART="0", KITTYMUX_SOCKET_DIRS=root,
                      REX_SERVER="unix:///missing", KITTY_LISTEN_ON="unix:/missing")
    start = time.monotonic()
    bad = run("fuzz", "--seed", "11", "--for", "12s", "--out", root, *TARGET, "stale", "crash", code=1)
    elapsed = time.monotonic() - start
    assert elapsed < 60
    faults = bad["faults"]
    assert set(faults) == {"redraw mismatch", "exit"}, bad
    assert faults["exit"]["steps"] == [["press", "/"], ["press", "tab"]], bad
    assert faults["redraw mismatch"]["steps"] == [["size", 40, 12]], bad
    for fault in faults.values():
        run("replay", fault["file"], *TARGET, "stale", "crash", code=1)
        run("replay", fault["file"], *TARGET)
    assert not run("fuzz", "--seed", "11", "--for", "12s", "--out", root, *TARGET)["faults"]
    guarded = run("fuzz", "--seed", "11", "--for", "3s", "--out", root, "--forbid", "tab",
                  "--forbid", "escape", "--forbid", "q", *TARGET, "clean", "crash")
    assert guarded["starts"] == 1 and guarded["quits"] == 0 and guarded["actions"] > 6, guarded
    for key in ("q", "escape", "ctrl+c"):
        replay = Path(root) / "quit.json"
        replay.write_text(json.dumps(dict(version=1, size="80x24", steps=[["press", key]])))
        assert run("replay", replay, *TARGET, "clean")["quits"] == 1
        assert run("replay", replay, *TARGET, "dirty", code=1)["faults"][0][0] == "terminal not restored"
    try:
        run("open", *TARGET, "picture")
        assert run("see").get("pictures") == 1, "Rex picture went unreported"
        assert run("see")["placements"] == [[5, 3, 5, 1]]
        image = Path(root) / "picture.png"
        assert run("shot", image)["omits"] == "inline pictures"
        saved = Path(root) / "picture.json"
        run("snapshot", saved)
        assert not run("press", "a").get("pictures")
        run("compare", saved)
        run("compare", image)
        run("close")
        result = run("open", "--size", "50x10", *TARGET)
        assert result["focus"] == [1] and result["mouse"] and result["screen"] == "alternate"
        assert run("list")["apps"] == ["default"]
        png = Path(root) / "sample.png"
        first = run("shot", png, "--rows", "1-2")
        assert first["sha256"] == run("shot", Path(root)/"again.png", "--rows", "1-2")["sha256"]
        run("compare", png)
        run("record", "start")
        timing = run("press", "--time", "down")["timing"]
        assert timing["first_ms"] <= timing["settled_ms"] and timing["changes"] > 0
        clip = run("record", "stop", Path(root)/"test.gif")
        from PIL import Image
        with Image.open(clip["path"]) as gif:
            assert gif.n_frames >= 2
        crop = run("compare", png, code=1)
        assert crop["pixels"][0] < first["pixels"][0]
        run("record", "start", Path(root)/"test.cast")
        run("press", "up")
        cast = run("record", "stop")
        assert json.loads(Path(cast["path"]).read_text().splitlines()[0])["version"] == 2
        snap = Path(root) / "sample"
        run("snapshot", snap)
        run("compare", snap)
        assert run("click", "--text", "Save")["changes"]
        run("scroll", "down")
        run("size", "40x12")
        run("wait", "--gone", "wide menu")
        run("compare", snap, code=1)
        run("wait", "--idle")
        run("wait", "Save")
        assert "html" in run("see", "--colors")["changes"][0]
        run("check", "missing", code=1)
        run("wait", "--timeout", ".1", "missing", code=1)
        run("close")
        check = ("import os, pathlib, socket, time; "
                 "assert os.environ['HOME'] == '/tmp/home'; "
                 "assert not os.path.exists('/run/user'); "
                 "assert [n for _, n in socket.if_nameindex()] == ['lo']; "
                 "print('private', flush=True); time.sleep(10)")
        assert run("open", "--", "python3", "-c", check)["changes"][0]["text"] == "private"
        run("close")
        run("open", "--", "cat")
        run("click", "1", "1", code=2)
        run("press", "?")
        run("check", "?")
        run("type", "海")
        run("check", "海")
        run("close")
        run("open", *TARGET, "crash")
        assert run("press", "/", "tab", code=1)["exit"] == 17
        assert not run("list")["apps"]
        runtime.supervise()
        with runtime.launch(dict(argv=["python3", "app_fixture.py"], ro=ROOT / "tests",
                                 unsafe=False, size=[50, 10])) as term:
            term.settle(.1, 2, True)
            target = ["--socket", term.ctrl.ws.sock.getpeername(), "--session", term.target["session_id"],
                      "--block", term.target["block_id"]]
            before = term.capture()
            assert "private" in run("shot", Path(root)/"named.png", *target)["warning"]
            run("record", "start", *target)
            run("record", "stop", Path(root)/"named.gif", *target)
            assert term.capture() == before and term.call("size")["owner"] is None
        proc = subprocess.Popen([*CLI, "fuzz", "--for", "60s", "--out", root, *TARGET],
                                stdout=subprocess.DEVNULL)
        time.sleep(.7)
        proc.send_signal(signal.SIGINT)
        assert proc.wait(5) != 0
        assert not list(Path(root).glob("kx-*"))
        with subprocess.Popen([ROOT / "bin/kirx-mcp"], stdin=subprocess.PIPE, stdout=subprocess.PIPE,
                              text=True, env=dict(os.environ, KIRX_MCP_APP_DIR=str(ROOT / "tests"))) as mcp:
            for i, argv in enumerate((["open", "--", "cat"], ["type", "sample"], ["check", "sample"],
                                      ["snapshot", "screen"], ["compare", "screen"], ["shot", "a.png"],
                                      ["compare", "a.png"], ["close"],
                                      ["open", "--", "python3", "app_fixture.py", "picture"], ["see"], ["close"])):
                msg = dict(jsonrpc="2.0", id=i, method="tools/call",
                           params=dict(name="kirx_app", arguments=dict(argv=argv)))
                print(json.dumps(msg), file=mcp.stdin, flush=True)
                answer = json.loads(mcp.stdout.readline())["result"]
                if argv == ["see"]:
                    assert answer["structuredContent"]["pictures"] == 1
                assert "structuredContent" in answer and answer["structuredContent"].get("matched", True), (argv, answer)
            mcp.stdin.close()
            assert mcp.wait(5) == 0
    finally:
        for name in run("list")["apps"]:
            run("close", "--name", name)
    print(f"PASS: both seeded faults in {elapsed:.2f}s, minimized replays, fixed control, actions, exit and interrupt cleanup")
