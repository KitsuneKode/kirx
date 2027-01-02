### Security

- **The shared card helper uses a private socket.** Programs without access to the login’s runtime directory cannot reach it. Requests can no longer set the program or its environment. Without a private runtime directory, cards start individually.
