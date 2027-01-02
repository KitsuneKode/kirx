### Added

- **Ask before closing: Automatic, Always or Never.** Closing a pane running vim, ssh or a dev server used to happen without a word. Automatic, the default, now also asks when a program is running, when an agent finished or failed and you have not looked, and when a command ended in a tab you were not in. The question names them. An idle shell never asks. If you had turned the question off, it stays off (Never). Change it in Settings or with `kirx settings set closeguard always`.
