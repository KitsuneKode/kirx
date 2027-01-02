### Added

- **Fanout hands the task over inside each worktree.** Every agent gets it in a private file in its own folder (`.kirx/task.md`), which git ignores, so none has to ask before reading it and no agent's command line holds it. `kirx fanout "the task" claude,codex` works as before. Your own short command is in `ps` while kirX starts the agents, so keep `kirx fanout - AGENTS < task.txt` for anything secret. Antigravity gets the task in its prompt, and you press Enter. An agent that can get the task neither way is not started, and kirX says why.
