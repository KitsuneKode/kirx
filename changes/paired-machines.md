### Added

- **Machines you paired with Rex open without ssh.** kirX used to refuse a machine added with `rex pair`. It now opens through Rex's own
  encrypted connection, so there is no ssh sign-in to wait for. If the machine also has an `ssh://` address, ssh is used only when the
  pairing does not answer.
