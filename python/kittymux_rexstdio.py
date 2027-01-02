"""An SSH session per Rex stream when the server refuses direct-streamlocal.

Only the keeper runs this. Its synchronous Rex control client uses the same listener as every pane, so the listener
has a separate event loop. No polling. Each direction has one bounded read and waits for its writer before reading again.
"""
import asyncio
import contextlib
import os
import re
import select
import shlex
import socket
import subprocess
import threading

import kittymux_rexssh as ssh

CHANNELS = 8                    # leave two of sshd's usual ten sessions for setup and channels finishing there
MASTERS = 6                     # 47 streams beyond the keeper's. A terminal takes two
CHUNK = 65536
PATH = re.compile(r"/[\w./@+-]{1,100}", re.ASCII)


def command(args, check=False):
    """Only constant arguments and a validated socket path enter the remote shell. No login banner in the byte stream."""
    script = 'r=rex; command -v rex >/dev/null 2>&1 || r="$HOME/.local/bin/rex"; '
    if check:
        script += '"$r" __internal dial-stdio --help >/dev/null 2>&1 || exit 69; '
    return ["exec sh -c " + shlex.quote(script + 'exec "$r" ' + args)]


async def stop(child):
    if child.returncode is None:
        with contextlib.suppress(ProcessLookupError):
            child.kill()
    await child.wait()


class Group:
    """Share the sign-in even when several panes start at once. Overflow never asks questions."""

    def __init__(self, host, index):
        self.host, self.slot = host, "ssh" if not index else f"ssh{index}"
        self.lock, self.used = asyncio.Lock(), 0

    async def ensure(self):
        if self.slot == "ssh":
            return True
        async with self.lock:
            if ssh._accepts(ssh._file(self.host, self.slot)):
                return True
            ssh.forget(self.host, self.slot)
            child = await asyncio.create_subprocess_exec(*ssh.master(self.host, slot=self.slot), stdin=subprocess.DEVNULL,
                                                         stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
            try:
                return await asyncio.wait_for(child.wait(), ssh.PATIENCE) == 0
            finally:
                await stop(child)

    async def release(self):
        if self.slot == "ssh":
            return
        async with self.lock:
            if not self.used and os.path.exists(ssh._file(self.host, self.slot)):
                child = await asyncio.create_subprocess_exec(*ssh.inside(self.host, "-O", "exit", slot=self.slot),
                                                             stdin=subprocess.DEVNULL, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
                try:
                    await asyncio.wait_for(child.wait(), 3)
                finally:
                    await stop(child)
                    ssh.forget(self.host, self.slot)


async def copy(source, sink, probe=None):
    """Do not take another chunk until the whole previous one has been accepted."""
    loop = asyncio.get_running_loop()
    while data := await loop.sock_recv(source, CHUNK):
        await loop.sock_sendall(sink, data)
        probe = None
    if probe:
        listener, child = probe
        listener.outdated = await child.wait() == 69
    sink.shutdown(socket.SHUT_WR)


async def relay(peer, child, stdin, stdout, probe):
    """Separate socket pairs so closing stdout cannot close stdin or get stuck behind a full pipe at shutdown."""
    stdin.setblocking(False)
    stdout.setblocking(False)
    send = asyncio.create_task(copy(peer, stdin))
    receive = asyncio.create_task(copy(stdout, peer, (probe, child) if probe else None))
    try:
        done, _ = await asyncio.wait((send, receive), return_when=asyncio.FIRST_COMPLETED)
        if send in done:
            # A full close, unlike shutdown(WR), leaves nobody to take an answer. Give ssh time to finish.
            poll = select.poll()
            poll.register(peer, select.POLLHUP)
            if poll.poll(0):
                await asyncio.wait_for(receive, 5)
        await receive
        # The program may have closed stdout but still be reading. Keep sending until it actually exits.
        await child.wait()
    finally:
        for task in (send, receive):
            task.cancel()
        await asyncio.gather(send, receive, return_exceptions=True)


class Listener:
    def __init__(self, host, far):
        if not PATH.fullmatch(far):
            raise ValueError("invalid Rex socket")
        self.host, self.far, self.outdated = host, far, False
        self.groups = [Group(host, i) for i in range(MASTERS)]
        self.jobs = set()
        ssh.forget(host, "sock")
        self.door = socket.create_server(ssh.socket_path(host), family=socket.AF_UNIX, backlog=64)
        self.door.setblocking(False)
        self.done, self.wake = socket.socketpair()
        self.done.setblocking(False)
        self.thread = threading.Thread(target=asyncio.run, args=(self.serve(),), daemon=True)
        self.thread.start()

    def close(self):
        self.wake.close()
        self.thread.join()
        self.done.close()
        self.door.close()
        ssh.forget(self.host, "sock")

    async def serve(self):
        loop = asyncio.get_running_loop()
        loop.add_reader(self.door, self.accept)
        try:
            await loop.sock_recv(self.done, 1)
        finally:
            loop.remove_reader(self.door)
            for task in self.jobs:
                task.cancel()
            await asyncio.gather(*self.jobs, return_exceptions=True)

    def accept(self):
        try:
            peer, _ = self.door.accept()
        except BlockingIOError:
            return
        peer.setblocking(False)
        group = next((g for g in self.groups if g.used < CHANNELS), None)
        if group is None:
            return peer.close()
        group.used += 1
        task = asyncio.create_task(self.carry(peer, group, not self.jobs))
        self.jobs.add(task)
        task.add_done_callback(self.jobs.discard)

    async def carry(self, peer, group, check):
        try:
            if not await group.ensure():
                return
            remote = command(f"-S {self.far} __internal dial-stdio --autostart=false", check)
            args = ssh.inside(self.host, "-T", command=remote, slot=group.slot)
            stdin, reader = socket.socketpair()
            stdout, writer = socket.socketpair()
            with stdin, stdout, reader, writer:
                child = await asyncio.create_subprocess_exec(*args, stdin=reader, stdout=writer, stderr=subprocess.DEVNULL)
                reader.close()
                writer.close()
                try:
                    await relay(peer, child, stdin, stdout, self if check else None)
                finally:
                    await stop(child)
        except OSError:
            pass
        finally:
            peer.close()
            group.used -= 1
            await group.release()
