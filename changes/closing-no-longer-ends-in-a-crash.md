### Fixed

- **Closing no longer ends in a crash report.** A card whose window went away while it was open could abort on its way out, because the fonts it had drawn with were still in use. That wrote a core dump and could hold up closing.
