### Added

- **Worktrees you can put away.** `kirx worktree new` makes a branch and folder for an agent, with the ignored files you choose. `kirx worktree put-away` moves the folder to your desktop's Trash in one step and `kirx worktree restore` brings it back as it was, also in the middle of a rebase or merge. Neither deletes a file, and the branch stays. If agents or programs still run there, kirX names them and asks before it closes their panes, also when one runs on in a tab you just closed, or in Rex without a window. `kirx worktree list` shows both and any that was interrupted halfway.
