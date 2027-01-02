### Fixed

- **Fewer typing hitches with agents open.** Kitty no longer waits for the disk each time the list of tabs and agents is saved. With 20 tabs open that wait could hold typing for up to 60 ms when you changed panes or an agent changed state. Splitting a pane or switching the sidebar's width now saves that list once, after the new frame; before, it was saved again for every pane, so the change itself had to wait.
