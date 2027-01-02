### Changed

- **Ready for newer kitty releases.** Floating cards, context menus, 48 px compact rail padding and hover previews now check the kitty methods, arguments and fields they use instead of demanding exact kitty 0.51.1. Newer kitty releases keep working when those interfaces still match, fall back together with one plain `kirx doctor` line when they do not, and optional hooks (typed-letter settling and shader warm-start) now fail on their own without disabling pane cards or retrying at every start.
