"""Run every call kirX makes at every control API revision of a real, private Rex server, and compare the answers.

Before API_MAX in kittymux_rexapi goes up: install the newer Rex and run this. It prints each revision whose answers differ
in their names and types (not in their values) from those at 30, and exits 1 if one of them cannot bring a closed block back, or does not
keep the order of keys (then they go out one at a time, which is slow on a far machine). Revisions outside our range are shown too."""
import base64
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import time

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / "python"))
import kittymux_remote as RM  # noqa: E402
import kittymux_rexapi as API  # noqa: E402
import kittymux_rexattach as RA  # noqa: E402
import kittymux_rexclient as RC  # noqa: E402

OURS = range(API.API_MIN, API.API_MAX + 1)


def shape(value):
    """Names and types, without the values."""
    if isinstance(value, dict):
        return {k: shape(v) for k, v in sorted(value.items())}
    if isinstance(value, list):
        kinds = []
        for kind in map(shape, value):
            if kind not in kinds:
                kinds.append(kind)
        return kinds
    return type(value).__name__


def answers(endpoint, revision, upload):
    RA.API_MIN = RA.API_MAX = revision
    ctrl, out = RA.RexControl(endpoint), {}

    def note(name, call):
        try:
            result = call()
            out[name] = shape(list(result) if isinstance(result, tuple) else result)
            return result
        except (RA.ProtocolError, OSError) as err:
            out[name] = f"failed: {err}"

    sid, _ = note("create", lambda: RC.resolve_or_create_session(ctrl, create=True, label="probe", command=["sh", "-c", "seq 1 200; exec cat"]))
    try:
        block = ctrl.call("session.list_blocks", {"session_id": sid})["blocks"][0]
        target = {"session_id": sid, "block_id": block["block_id"]}

        def terminal(name, **args):
            return note(name, lambda: ctrl.call(f"{RA.TERMINAL_CREATOR}.{name}", {**target, "args": args})) or {}

        note("follow all", lambda: ctrl.call("session.attach_all", {"event_scope": "all"}))      # the keeper of a link to another machine
        note("view", lambda: ctrl.call("session.view", {"session_id": sid}))
        note("find", lambda: RC.resolve_or_create_session(ctrl, "probe"))
        note("own", lambda: ctrl.call("session.own_block", {"session_id": sid, "block_ids": [target["block_id"]], "mode": "take"}))
        terminal("resize", columns=90, rows=30)
        for name in ("ports", "program_status", "process"):
            terminal(name)
        deadline = time.monotonic() + 5
        while (screen := terminal("format", format="vt", extra_cursor=True, extra_modes=True, extra_style=True,
                                  extra_scrolling_region=True, max_bytes=200)) and "200" not in screen["content"] + str(screen.get("id")):
            if screen.get("id") or time.monotonic() > deadline:
                break
        if screen.get("id"):
            terminal("blob_read", id=screen["id"], offset=len(screen["content"].encode()), max_bytes=100)
        terminal("write", data="x")
        line = [note("in line: " + name, lambda: ctrl.call("client.action", {**target, "action": f"{RA.TERMINAL_CREATOR}.{name}", "args": args})) or {}
                for name, args in (("resize", {"columns": 80, "rows": 24}), ("write", {"data": "x"}), ("ports", {}))]       # what both clients send for keys
        out["says it keeps the order"] = isinstance(line[-1].get("ordered_after"), str)
        ticket = note("connect", lambda: ctrl.call("data.connect", {**target, "data_ref_id": "terminal", "subprotocol": RA.TERMINAL}))
        ws, _ = RA.open_data(endpoint, b"\1" + base64.b64decode(ticket["ticket"] + "==", altchars=b"-_"))
        ws.close()
        note("window", lambda: RC.create_window(ctrl, sid, label="w"))
        split = note("split", lambda: RC.create_split(ctrl, sid, target["block_id"]))
        note("pwd", lambda: RC.query_block_pwd(ctrl, sid, target["block_id"]))
        note("zoom", lambda: RC.zoom_block(ctrl, sid, target["block_id"], True))
        note("name window", lambda: RC.rename_window(ctrl, sid, block["window_id"], "z"))
        note("upload", lambda: RM.upload_files(endpoint, target["block_id"], [upload]))
        note("files", lambda: bool(RM.remote_list_dir(endpoint, target["block_id"], "/")))
        note("forwards", lambda: RM.discover_forwards(endpoint))
        note("close", lambda: RC.close_block(ctrl, sid, split))
        back = note("undo", lambda: RC.undo_close(ctrl)) or {}
        out["undo brings it back"] = bool(split) and back.get("block_id") == split
        note("float", lambda: RC.float_block(ctrl, sid, split))
        note("name session", lambda: RC.rename_session(ctrl, sid, "gone"))
    finally:
        ctrl.call("session.destroy", {"session_id": sid})
        ctrl.ws.close()
    return out


def main():
    if not shutil.which("rex"):
        print("SKIP: rex is not installed")
        return 0
    bad = []
    with tempfile.TemporaryDirectory(prefix="kirx-api.") as tmp:
        path = os.path.join(tmp, "sock")
        env = {k: v for k, v in os.environ.items() if not k.startswith(("REX_", "KITTY"))}
        env |= dict(HOME=tmp, XDG_RUNTIME_DIR=tmp, XDG_STATE_HOME=tmp, XDG_CONFIG_HOME=tmp, REX_AUTOSTART="0", DO_NOT_TRACK="1")
        os.environ.clear()
        os.environ.update(env)
        server = subprocess.Popen(["rex", "server", "run", "--listen", "unix://" + path, "--state-dir", tmp + "/state", "--restore=false", "--no-fs"],
                                  stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        try:
            for _ in range(100):
                if os.path.exists(path):
                    break
                time.sleep(.05)
            endpoint = RA.Endpoint.parse(path)
            ws = RA.WebSocket.open(endpoint, "/api/control", RA.CONTROL)
            ws.send(1, b'{"type":"hello","api_revision":30,"api_min_revision":30,"client":{"kind":"cli","name":"kirx"}}')
            newest = json.loads(ws.receive(time.monotonic() + 5)[1])["api_server_revision"]
            ws.close()
            base, last = answers(endpoint, 30, __file__), {}
            for revision in range(1, newest + 1):
                try:
                    got = answers(endpoint, revision, __file__)
                except RA.ProtocolError as err:
                    got = {"refused": str(err)}
                differs = {k: got.get(k) for k in base | got if got.get(k) != base.get(k)}
                if differs != last:
                    print(f"from {revision}: " + ("the same as 30" if not differs else json.dumps(differs)[:300]))
                last = differs
                if revision in OURS and not (got.get("undo brings it back") and got.get("says it keeps the order")):
                    bad.append(revision)
        finally:
            server.terminate()
            server.wait()
    print(f"Rex speaks up to {newest}, kirX {OURS[0]} to {OURS[-1]}.")
    if bad:
        print("FAIL: undo does not work, or the order of keys is not kept, at", bad)
    return bool(bad)


if __name__ == "__main__":
    sys.exit(main())
