### Fixed

- **A busy agent is never closed without asking.** If kirX looked at a pane in the instant its agent was starting, it could ignore the agent's first "working" report. The close button then closed the pane at once.
