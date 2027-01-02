### Added

- **Worktrees you can put away.** `kirx worktree new` makes a branch and folder for an agent, with the ignored files you choose. `kirx worktree put-away` moves the folder to your desktop's Trash in one step and `kirx worktree restore` brings it back as it was, also in the middle of a rebase or merge. Neither deletes a file, and the branch stays. A running agent is stopped only when you type `y` or `yes`. `kirx worktree list` shows both and any that was interrupted halfway.
