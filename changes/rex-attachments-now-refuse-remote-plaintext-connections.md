### Changed

- Rex attachments now refuse remote plaintext connections in both clients. An older native client left from an earlier build is no longer started. Use a Unix socket or the local end of an SSH or TLS tunnel. A saved server with only such an address stays in the list and says why it does not open. Mark a forwarded loopback port with `tunnel://` to keep remote web links working.
