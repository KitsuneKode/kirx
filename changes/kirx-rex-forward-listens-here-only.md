### Security

- **A Rex port forward is for one computer only.** It listens on the loopback address of the computer where it listens: this one, or the Rex server's for a reverse forward (`R:9000:3000`). `kirx rex forward new` refuses an address that others can reach, such as `0.0.0.0:8080:80`. A bare port always meant that, and still does.
