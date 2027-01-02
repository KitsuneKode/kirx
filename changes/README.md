# Change notes

One file here per user-visible change. Two branches never edit the same lines, so they never clash over the changelog.
Do not add entries to `CHANGELOG.md` by hand: `tools/change_notes.py` moves these files into it at release time.

Name the file after the change, such as `faster-find.md`. Write for the person using kirX: what they saw, and what is different now.

```markdown
### Fixed

- **Find keeps its place.** Opening Find twice no longer scrolls back to the top.
```

- The first line is one of `### Added`, `### Changed`, `### Deprecated`, `### Removed`, `### Fixed` or `### Security`.
- Then one entry, at most 1,200 characters. A second change gets a second file. Indent a wrapped line by two spaces.
- To correct an entry that is already in `CHANGELOG.md`, edit it there.

```sh
python3 tools/change_notes.py check                       # every note is well formed (the tests run this too)
python3 tools/change_notes.py show                        # print the unreleased notes
python3 tools/change_notes.py convert --base origin/main  # turn the lines this branch added to CHANGELOG.md into notes
python3 tools/change_notes.py release 0.3.0               # move everything unreleased under the version and delete the notes
```

On a stacked branch, run `convert --base origin/main` on every branch first, then merge the lower one up. Merged before it is converted, the upper branch conflicts in `CHANGELOG.md`.
