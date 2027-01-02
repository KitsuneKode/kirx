### Changed

- **Less memory and faster cards.** kirX now uses its own Rust painter by default when built, keeping Cairo, PyGObject, Pango and librsvg out of kitty and the card helper (`kirx settings set painter cairo` switches back). On Linux with glibc, kirX returns unused memory once after startup settles and once after the last card closes and kitty has been quiet for 30 s (disabled automatically after two consecutive trims over 6 ms). The shared card helper stays ready for five quiet minutes, and both warm and cold card openings start faster.
