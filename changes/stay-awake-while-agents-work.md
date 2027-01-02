### Added

- **Stay awake while agents work.** Turn on `awake` in Settings and kirX asks systemd-logind to hold off idle sleep while an agent works on this computer, in any kitty or in Rex. Only on mains power, and only until a few seconds after the last agent stops. A line at the foot of the sidebar says **Awake until 2 finish**. Click it to let go in every kitty. On the compact sidebar it is one icon, with the words on hover. No system setting is changed. A desktop that sleeps by other means than logind may not respect it, and the lid is not held.
