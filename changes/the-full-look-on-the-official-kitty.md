### Added

- **The full look on the official kitty.** On Ubuntu, Fedora and everywhere else that kitty's own Python has no cairo, the sidebar, the card, the menus and the pane headers used to be plain text. kirX now has its own painter, one library that needs only fontconfig, and `install.sh` builds it there when Rust is installed. Where cairo is present nothing changes. `kirx settings painter auto|rust|cairo` chooses, and `kirx doctor` says which one draws, or why none does.
