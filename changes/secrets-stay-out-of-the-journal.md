### Added

- **Secrets stay out of the journal.** The values of options such as `--api-key`, and text in a known credential format, are masked before writing. Folders, limits and every other argument are kept, so a conversation starts again the way it was. Where a secret was left out, kirX says so. The first write also cleans an older journal. Its original stays beside it, readable only by you, for a day and goes at the first write after that.
