### Changed

- Rex attachments now refuse remote plaintext connections in both clients. An older native client left from an earlier build is no longer started. For another machine use `ssh://HOST`, or the local end of a tunnel of your own. Mark a forwarded loopback port with `tunnel://` to keep remote web links working. A machine saved in Rex with only a plain address stays in the palette, with a note that says to add it as `ssh://HOST`.
