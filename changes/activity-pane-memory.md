### Added

- **Activity shows what each agent costs on Linux.** Memory and CPU stand quietly at the right of the row, and give way to the question when there is no room for both. Memory leaves out files that were read once and can be dropped. CPU covers the time since the previous refresh, including commands that already finished, and stays hidden under 1%. A pane attached to tmux, screen, zellij or Rex shows nothing, because its programs run elsewhere. Sampling stops when you leave Activity or bring another tab to the front. Use `kirx activity --json --all-panes` to include ordinary panes.
