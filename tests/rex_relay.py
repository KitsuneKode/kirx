"""python3 rex_relay.py LISTEN TARGET FLAG: a relay in front of a Rex server's socket, for smoke_keep.sh. While the file FLAG exists, a request
for a new terminal reaches Rex and its answer does not come back: the connection ends, as it does when a link breaks at that moment."""
import pathlib
import socket
import sys
import threading
import time

listen, target, flag = sys.argv[1:]


def asks_for_a_terminal(data: bytes) -> bool:
    """Is this WebSocket frame from a client a session.new_window? Its bytes are masked with the four before them."""
    if len(data) < 6 or not data[1] & 0x80:
        return False
    at = 2 + {126: 2, 127: 8}.get(data[1] & 0x7f, 0)
    mask = data[at:at + 4]
    return b"session.new_window" in bytes(b ^ mask[i % 4] for i, b in enumerate(data[at + 4:at + 400]))


def copy(a, b, lost, watch):
    try:
        while data := a.recv(65536):
            if watch and pathlib.Path(flag).exists() and asks_for_a_terminal(data):
                lost.set()
                b.sendall(data)
                time.sleep(1)                             # Rex does it meanwhile
                break
            if not watch and lost.is_set():
                continue
            b.sendall(data)
    except OSError:
        pass
    for s in (a, b):
        try:
            s.shutdown(socket.SHUT_RDWR)
        except OSError:
            pass


server = socket.socket(socket.AF_UNIX)
server.bind(listen)
server.listen()
while True:
    client, rex, lost = server.accept()[0], socket.socket(socket.AF_UNIX), threading.Event()
    rex.connect(target)
    threading.Thread(target=copy, args=(client, rex, lost, True), daemon=True).start()
    threading.Thread(target=copy, args=(rex, client, lost, False), daemon=True).start()
