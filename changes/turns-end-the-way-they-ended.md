### Fixed

- **Turns end the way they ended.** A subagent that stops and a turn you cancel no longer announce "finished". A failed stop reports an error even if the reply asks whether to retry. A failed OpenCode turn now shows as an error with its message, unless OpenCode goes on by itself (run `kirx hooks --opencode --install` again). `mux-status` takes a new state, `error`. A finished turn that only mentions "cancelled" or "sub-agent" still counts as finished.
