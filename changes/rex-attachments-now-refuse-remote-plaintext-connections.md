### Changed

- Rex attachments now refuse remote plaintext connections in both clients. Use a Unix socket or the local end of an SSH or TLS tunnel. Mark a forwarded loopback port with `tunnel://` to keep remote web links working. A machine saved in Rex with a plain address stays in the palette, with a note that says to add it as `ssh://HOST`.
