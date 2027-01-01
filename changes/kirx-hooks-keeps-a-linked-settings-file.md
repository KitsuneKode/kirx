### Fixed

- `kirx hooks` keeps a linked settings file a link, keeps an edit the agent makes at the same moment, and leaves a file it cannot read as it is. Taking a hook out gives back the bytes that were there before, and a file kirX made is removed. It uses `CLAUDE_CONFIG_DIR` and `CODEX_HOME`. A permission hook that breaks no longer blocks the agent: it asks in its own pane. The MCP inbox lists the `request_id` of a request that can be answered.
