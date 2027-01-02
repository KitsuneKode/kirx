### Fixed

- **Rex sessions on other machines open on those machines.** A session picked in the palette or the sidebar used to be looked up on this computer's server. If a machine is unknown or silent, kirX now says so by name and opens nothing. `kirx rex forward new` works: it always failed before. `kirx rex rename` outside a Rex pane asks for `--session` instead of renaming the first session on this computer, and no Rex command treats a pane it could not read as a local one.
