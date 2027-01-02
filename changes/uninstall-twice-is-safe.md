### Fixed

- **Uninstalling twice is safe.** A second `kirx uninstall --yes` could delete a file of yours that the first one had kept, such as your own `include-tab-edge.conf`. It now remembers that kirX is already removed.
