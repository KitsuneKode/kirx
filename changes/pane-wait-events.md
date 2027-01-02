### Added

- **Follow every agent from one place.** `kirx events` prints each new state and inbox event as one JSON line, with a cursor to go on from after a break. Agents get the same from the MCP tool `kirx_events`. Waits wake on the change instead of checking again and again. `kirx inbox watch` no longer grows while it runs, and `kirx inbox --json --limit 1` returns at most one event and still counts every unread one.
