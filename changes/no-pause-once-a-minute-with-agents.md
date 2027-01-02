### Fixed

- **No pause once a minute with agents open.** To save each agent's command and folder, kitty read the list of every process on the machine several times in a row, which held typing for about 60 ms or more. It now reads the list once. Moving between panes no longer reads it at all.
