### Fixed

- **Inbox JSON respects your limit.** `kirx inbox --json --limit 1` returns at most one event and still counts all retained unread events.
