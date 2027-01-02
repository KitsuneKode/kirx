"""What a connection to a Rex server can be. One list of names, for the pane, the sidebar and anything else that asks.

A pane that shows a Rex block publishes one of them as the user variable `kittymux_rex_link`. Empty means linked."""

VAR = "kittymux_rex_link"

LINKED = "linked"
LOST = "lost"              # it stopped answering. The work there may have moved on, so old marks are not shown as true
REFUSED = "refused"        # the machine answers, but no Rex server takes us there
ASLEEP = "asleep"          # the machine is paused, and its work with it. Nothing is wrong, and only a person wakes it
RESTING = "resting"        # paused by its plan until a known time. Waking it would fail
LET_GO = "let-go"          # kirX closed the link itself, so the machine may sleep
PAUSED = "paused"          # a person told this pane to stop trying
ENDED = "ended"            # the server answers, and the session or block is gone

CALM = frozenset({LINKED, ASLEEP, RESTING, LET_GO, PAUSED, ENDED})      # never drawn as an error, never retried in a loop
