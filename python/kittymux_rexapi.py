"""Which control API revisions kirX speaks with Rex, and the one request that changed between them.

Each call kirX makes was run against a real server at every revision of the range, and its answer compared. A newer Rex
still speaks these. One that has dropped them closes the connection with a sentence, which becomes advice here."""
import re

API_MIN, API_MAX = 20, 76               # below 20 a closed block cannot be brought back


TERMINAL_CREATOR = "com.superlogical.terminal"


class ProtocolError(Exception):
    pass


class Declined(ProtocolError):
    """The server answered a request with an error."""

    def __init__(self, method, error):
        super().__init__(f"Rex declined {method}")
        status = error.get("status") if isinstance(error, dict) else None
        # Asked about a block that left its session, own_block answers 400 where the others answer 404.
        self.gone = status == 404 or (method, status) == ("session.own_block", 400)


def refusal(reply, method):
    """The result in an answer. One that says no, or nothing, raises."""
    if reply.get("error"):
        raise Declined(method, reply["error"])
    if not isinstance(reply.get("payload"), dict):
        raise ProtocolError(f"invalid Rex result for {method}")
    return reply["payload"]


class RevisionMismatch(ProtocolError):
    """The server speaks no control API revision that we do. `short` fits the line of a held pane."""

    def __init__(self, lowest=None, highest=None):
        if type(lowest) is int and lowest > API_MAX:
            full, self.short = "This Rex server is newer than this kirX understands. Update kirX.", "Rex there is newer. Update kirX."
        elif type(highest) is int and highest < API_MIN:
            full, self.short = "This Rex server is too old for this kirX. Update Rex there.", "Rex there is too old. Update it."
        else:
            full, self.short = "kirX and this Rex server speak no common revision. Update both.", "Update kirX and Rex."
        super().__init__(full)

    @classmethod
    def told(cls, reason):
        """From the sentence Rex closes with: "no common API revision: server speaks 0 to 76, client needs ..."."""
        m = re.search(rb"server speaks (\d{1,9}) to (\d{1,9})", reason)
        return cls(int(m[1]), int(m[2])) if m else cls()


def undoable(revision, seconds):
    """What block.close needs so that client.undo_close can bring the block back.

    From 33 on Rex ignores the old field without a word, and the program would end for good."""
    return {"undoable_for_secs": int(seconds)} if revision >= 33 else {"undoable": True}
