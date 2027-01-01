"""One private, nonblocking channel from kitty to each active notice helper."""
import json
import socket
import subprocess


class Notice:
    def __init__(self, channel, state):
        self.channel = channel
        self.state = state

    def close(self):
        self.channel.close()


def clear(rt, wid):
    channel = vars(rt).get("notices", {}).pop(str(wid), None)
    if channel is not None:
        channel.close()  # EOF also covers kitty dying without a quit callback.


def show(rt, argv):
    wid = argv[2]
    notices = vars(rt).setdefault("notices", {})
    if wid in notices:
        try:
            notices[wid].channel.send(json.dumps(argv).encode(), socket.MSG_DONTWAIT)
            notices[wid].state = argv[12]
            return
        except OSError:  # already dismissed or expired
            clear(rt, wid)
    parent, child = socket.socketpair(type=socket.SOCK_SEQPACKET)
    try:
        with child:
            proc = subprocess.Popen(argv, stdin=child, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
                                    start_new_session=True)
        notices[wid] = Notice(parent, argv[12])
        return proc
    except Exception:
        parent.close()
        raise


def address():
    try:
        from kitty.fast_data_types import get_boss
        return getattr(get_boss(), "listening_on", "") or ""
    except Exception:
        return ""
