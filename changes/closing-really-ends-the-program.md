### Fixed

- **Closing really ends the program.** A program that ignored the close used to run on unseen. Once the time to undo is over, foreground jobs have one second to finish before kirX stops them. This also works across a reload or when kitty quits. Tabs closed together share that second. What you detached (`nohup`, `setsid`, background jobs, tmux and Rex servers) is never touched: the palette lists it under **Left running**, `kirx left` prints it, and either can end it for good. A program kirX could not end is in the same list. Linux only.
