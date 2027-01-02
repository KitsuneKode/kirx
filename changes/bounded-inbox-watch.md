### Fixed

- **The inbox commands stay within their limits.** `kirx inbox watch` forgets event IDs when the inbox drops them, so a long watch no longer grows. `kirx inbox --json --limit 1` returns at most one event and still counts every unread one.
