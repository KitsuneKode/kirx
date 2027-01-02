### Added

- **Agents can work beside you, when you let them.** Run `kirx grant TARGET` and confirm. The agent in that pane can then open a tab or split, run a command there, read its redacted screen, wait for its exit status and close it, from the command line or with the MCP tools `kirx_open`, `kirx_send` and `kirx_close`. Your focus stays where it is. The grant ends with that agent. `kirx grant --list` shows who has one, and `kirx revoke TARGET` or `kirx revoke --all` takes it back at once. Running jobs stay open.
