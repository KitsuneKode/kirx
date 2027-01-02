//! Rex uses two independent WebSockets, with the same framing and bounds.
use crate::{link, Error, Result, TIMEOUT};
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    fs::File,
    io::{self, Read, Write},
    net::{TcpStream, ToSocketAddrs},
    os::{
        fd::{AsRawFd, FromRawFd, OwnedFd, RawFd},
        unix::{ffi::OsStrExt, net::UnixStream},
    },
    path::Path,
    time::{Duration, Instant},
};

pub const MAX: usize = 1 << 20;
pub const CONTROL: &str = "rex.control.v1";
pub const DATA: &str = "rex.data.terminal.v1";

#[derive(Clone)]
pub enum Endpoint {
    Unix(String),
    /// An ssh:// address, and the local socket that leads there.
    Link(String, String),
    Tcp(String, u16),
}

/// Linux bounds a Unix connect by the send timeout, and std can only set that after connecting.
/// A server that stops accepting must not hold a client whose signals are blocked.
fn connect_unix(path: &Path, timeout: Duration) -> io::Result<UnixStream> {
    let bytes = path.as_os_str().as_bytes();
    // SAFETY: the address is zeroed and the path, checked to fit with its final zero, is copied into it.
    // The new descriptor has one owner from here on.
    unsafe {
        let mut addr: libc::sockaddr_un = std::mem::zeroed();
        addr.sun_family = libc::AF_UNIX as _;
        if bytes.is_empty() || bytes.contains(&0) || bytes.len() >= addr.sun_path.len() {
            return Err(io::ErrorKind::InvalidInput.into());
        }
        for (to, from) in addr.sun_path.iter_mut().zip(bytes) {
            *to = *from as _;
        }
        let fd = libc::socket(libc::AF_UNIX, libc::SOCK_STREAM | libc::SOCK_CLOEXEC, 0);
        if fd < 0 {
            return Err(io::Error::last_os_error());
        }
        let stream = UnixStream::from_raw_fd(fd);
        stream.set_write_timeout(Some(timeout))?;
        let size = std::mem::size_of_val(&addr) as _;
        if libc::connect(fd, std::ptr::addr_of!(addr).cast(), size) == 0 {
            return Ok(stream);
        }
        Err(match io::Error::last_os_error() {
            e if e.kind() == io::ErrorKind::WouldBlock => io::ErrorKind::TimedOut.into(),
            e => e,
        })
    }
}

impl Endpoint {
    pub fn parse(s: &str) -> Result<Self> {
        let s = s.strip_prefix("unix://").unwrap_or(s);
        if s.starts_with('/') {
            return Ok(Self::Unix(s.into()));
        }
        if s.starts_with("ssh://") {
            return Ok(Self::Link(s.into(), String::new()));
        }
        let invalid = || Error::Protocol("use a Unix socket path, a TCP host:port or ssh://HOST");
        let s = match s.split_once("://") {
            Some((scheme, host))
                if matches!(
                    scheme.to_ascii_lowercase().as_str(),
                    "tcp" | "ws" | "http" | "tunnel"
                ) =>
            {
                host
            }
            Some(_) => return Err(invalid()),
            None => s,
        };
        let (host, port) = s
            .strip_suffix('/')
            .unwrap_or(s)
            .rsplit_once(':')
            .ok_or_else(invalid)?;
        if host.is_empty()
            || host.contains(['/', '?', '#', '@'])
            || host.bytes().any(|b| !b.is_ascii_graphic())
            || !port.bytes().all(|b| b.is_ascii_digit())
        {
            return Err(invalid());
        }
        let host = if let Some(ip) = host.strip_prefix('[').and_then(|h| h.strip_suffix(']')) {
            ip.parse::<std::net::Ipv6Addr>().map_err(|_| invalid())?;
            ip
        } else if host.contains([':', '[', ']']) {
            return Err(invalid());
        } else {
            host
        };
        let host = if host == "127.1" { "127.0.0.1" } else { host };
        if !host.eq_ignore_ascii_case("localhost")
            && !host
                .parse::<std::net::IpAddr>()
                .is_ok_and(|ip| ip.to_canonical().is_loopback())
        {
            return Err(Error::Protocol(
                "For remote Rex, use an SSH or TLS tunnel to a loopback port.",
            ));
        }
        Ok(Self::Tcp(
            host.to_ascii_lowercase(),
            port.parse().ok().filter(|&p| p != 0).ok_or_else(invalid)?,
        ))
    }

    fn connect(&self) -> Result<(File, String)> {
        let (fd, host): (OwnedFd, _) = match self {
            Self::Link(address, path) => {
                // Another pane may have brought it back already. Only without it is there something to start.
                let s = match connect_unix(Path::new(path), TIMEOUT) {
                    Ok(s) => s,
                    Err(_) => connect_unix(Path::new(&link::open(address, false)?), TIMEOUT)
                        .map_err(|_| Error::Link(link::Found::lost("Connection lost.")))?,
                };
                (s.into(), "localhost".into())
            }
            Self::Unix(path) => {
                let s = connect_unix(Path::new(path), TIMEOUT)?;
                (s.into(), "localhost".into())
            }
            Self::Tcp(name, port) => {
                let mut last = io::ErrorKind::AddrNotAvailable.into();
                for addr in (name.as_str(), *port).to_socket_addrs()? {
                    // Check the actual address too, including localhost resolution.
                    if !addr.ip().to_canonical().is_loopback() {
                        continue;
                    }
                    match TcpStream::connect_timeout(&addr, TIMEOUT) {
                        Ok(s) => {
                            s.set_nodelay(true)?;
                            s.set_write_timeout(Some(TIMEOUT))?;
                            let host = if name.contains(':') {
                                format!("[{name}]:{port}")
                            } else {
                                format!("{name}:{port}")
                            };
                            return Ok((File::from(OwnedFd::from(s)), host));
                        }
                        Err(e) => last = e,
                    }
                }
                return Err(last.into());
            }
        };
        Ok((File::from(fd), host))
    }
}

#[derive(Default)]
struct Frames {
    bytes: Vec<u8>,
    pos: usize,
    fragment: Option<(u8, Vec<u8>)>,
}

impl Frames {
    fn append(&mut self, chunk: &[u8]) {
        self.bytes.drain(..self.pos);
        self.pos = 0;
        self.bytes.extend_from_slice(chunk);
    }

    // Keep partial frames and fragmented messages separate: control frames may interleave.
    fn next(&mut self) -> Result<Option<(u8, Vec<u8>)>> {
        loop {
            let b = &self.bytes[self.pos..];
            if b.len() < 2 {
                return Ok(None);
            }
            let op = b[0] & 15;
            let fin = b[0] & 128 != 0;
            if b[0] & 112 != 0 || b[1] & 128 != 0 || (op >= 8 && (!fin || b[1] > 125)) {
                return Err(Error::Protocol("invalid WebSocket frame flags"));
            }
            let (head, len) = match b[1] {
                126 if b.len() < 4 => return Ok(None),
                127 if b.len() < 10 => return Ok(None),
                126 => (4, u16::from_be_bytes(b[2..4].try_into().unwrap()) as u64),
                127 => (10, u64::from_be_bytes(b[2..10].try_into().unwrap())),
                n => (2, n as u64),
            };
            if (head == 4 && len < 126) || (head == 10 && len < 65536) {
                return Err(Error::Protocol("non-minimal WebSocket frame length"));
            }
            if len > MAX as u64 {
                return Err(Error::Protocol("Rex WebSocket frame is too large"));
            }
            let end = head + len as usize;
            if b.len() < end {
                return Ok(None);
            }
            let body = &b[head..end];
            self.pos += end;
            match op {
                0 if self.fragment.is_some() => {
                    let (_, partial) = self.fragment.as_mut().unwrap();
                    if partial.len() + body.len() > MAX {
                        return Err(Error::Protocol("Rex WebSocket message is too large"));
                    }
                    partial.extend_from_slice(body);
                    if fin {
                        return Ok(self.fragment.take());
                    }
                }
                1 | 2 if self.fragment.is_none() && !fin => {
                    self.fragment = Some((op, body.to_vec()))
                }
                1 | 2 if self.fragment.is_none() => return Ok(Some((op, body.to_vec()))),
                8 if body.len() == 1 => {
                    return Err(Error::Protocol("invalid WebSocket close frame"))
                }
                8..=10 => return Ok(Some((op, body.to_vec()))),
                _ => return Err(Error::Protocol("unexpected WebSocket opcode")),
            }
        }
    }
}

pub struct Ws {
    socket: File,
    random: File,
    frames: Frames,
    chunk: Box<[u8]>,
    /// What the server said when it closed.
    pub reason: Vec<u8>,
}

fn frame(random: &mut File, op: u8, data: &[u8]) -> Result<Vec<u8>> {
    if data.len() > MAX {
        return Err(Error::Protocol("Rex request is too large"));
    }
    let mut buf = Vec::with_capacity(data.len() + 14);
    buf.push(128 | op);
    match data.len() {
        n @ 0..=125 => buf.push(128 | n as u8),
        n @ 126..=65535 => {
            buf.push(254);
            buf.extend((n as u16).to_be_bytes())
        }
        n => {
            buf.push(255);
            buf.extend((n as u64).to_be_bytes())
        }
    }
    let mut mask = [0; 4];
    random.read_exact(&mut mask)?;
    buf.extend(mask);
    buf.extend(data.iter().enumerate().map(|(i, b)| b ^ mask[i % 4]));
    Ok(buf)
}

impl Ws {
    pub fn fd(&self) -> RawFd {
        self.socket.as_raw_fd()
    }

    pub fn open(endpoint: &Endpoint, protocol: &str) -> Result<Self> {
        Self::open_saying(endpoint, protocol, &[])
    }

    /// `first` travels with the upgrade, not after its answer: on a far machine every wait is felt.
    pub fn open_saying(endpoint: &Endpoint, protocol: &str, first: &[String]) -> Result<Self> {
        let (mut socket, authority) = endpoint.connect()?;
        let mut random = File::open("/dev/urandom")?;
        let mut raw = [0; 16];
        random.read_exact(&mut raw)?;
        let key = STANDARD.encode(raw);
        let path = if protocol == DATA { "data" } else { "control" };
        let request = format!("GET /api/{path} HTTP/1.1\r\nHost: {authority}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\nSec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\nSec-WebSocket-Protocol: {protocol}\r\n\r\n");
        let mut out = request.into_bytes();
        for text in first {
            out.extend(frame(&mut random, 1, text.as_bytes())?);
        }
        socket.write_all(&out)?;
        let deadline = Instant::now() + TIMEOUT;
        let mut head = Vec::new();
        let mut chunk = [0; 4096];
        loop {
            crate::tty::readable(socket.as_raw_fd(), deadline)?;
            let n = socket.read(&mut chunk)?;
            if n == 0 {
                return Err(Error::Closed(0));
            }
            head.extend_from_slice(&chunk[..n]);
            if let Some(end) = memchr::memmem::find(&head, b"\r\n\r\n").filter(|&e| e < 16384) {
                validate(&head[..end], &key, protocol)?;
                let mut frames = Frames::default();
                frames.append(&head[end + 4..]);
                return Ok(Self {
                    socket,
                    random,
                    frames,
                    chunk: vec![0; 65536].into_boxed_slice(),
                    reason: Vec::new(),
                });
            }
            if head.len() >= 16384 {
                return Err(Error::Protocol("WebSocket upgrade headers are too large"));
            }
        }
    }

    pub fn send(&mut self, op: u8, data: &[u8]) -> Result<()> {
        let out = frame(&mut self.random, op, data)?;
        self.socket.write_all(&out)?;
        Ok(())
    }

    pub fn read(&mut self) -> Result<()> {
        let n = self.socket.read(&mut self.chunk)?;
        if n == 0 {
            return Err(Error::Closed(0));
        }
        self.frames.append(&self.chunk[..n]);
        Ok(())
    }

    pub fn message(&mut self) -> Result<Option<(u8, Vec<u8>)>> {
        while let Some((op, body)) = self.frames.next()? {
            match op {
                8 => {
                    let _ = self.send(8, &body);
                    self.reason = body.get(2..).unwrap_or_default().to_vec();
                    return Err(Error::Closed(if body.is_empty() {
                        0
                    } else {
                        u16::from_be_bytes([body[0], body[1]])
                    }));
                }
                9 => self.send(10, &body)?,
                10 => (),
                _ => return Ok(Some((op, body))),
            }
        }
        Ok(None)
    }

    pub fn receive(&mut self, deadline: Instant) -> Result<(u8, Vec<u8>)> {
        loop {
            if let Some(msg) = self.message()? {
                return Ok(msg);
            }
            crate::tty::readable(self.fd(), deadline)?;
            self.read()?;
        }
    }
    pub fn close(&mut self) {
        // Do not let shutdown wait behind a full socket.
        let _ = crate::tty::nonblock(self.fd());
        let _ = self.send(8, &1000u16.to_be_bytes());
    }
}

fn validate(head: &[u8], key: &str, protocol: &str) -> Result<()> {
    let bad = || Error::Protocol("invalid WebSocket upgrade from Rex");
    let mut lines = std::str::from_utf8(head).map_err(|_| bad())?.split("\r\n");
    if !lines
        .next()
        .unwrap_or("")
        .split_whitespace()
        .take(2)
        .eq(["HTTP/1.1", "101"])
    {
        return Err(bad());
    }
    let mut headers = std::collections::HashMap::<String, String>::new();
    for line in lines {
        let (name, value) = line.split_once(':').ok_or_else(bad)?;
        headers
            .entry(name.to_ascii_lowercase())
            .and_modify(|v| v.push(','))
            .or_default()
            .push_str(value.trim());
    }
    let expected = STANDARD.encode(
        sha1_smol::Sha1::from(format!("{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11"))
            .digest()
            .bytes(),
    );
    let get = |name: &str| headers.get(name).map_or("", String::as_str);
    if !get("upgrade").eq_ignore_ascii_case("websocket")
        || !get("connection")
            .split(',')
            .any(|v| v.trim().eq_ignore_ascii_case("upgrade"))
        || get("sec-websocket-accept") != expected
        || get("sec-websocket-protocol") != protocol
        || headers.contains_key("sec-websocket-extensions")
    {
        return Err(bad());
    }
    Ok(())
}

#[test]
#[ignore = "one minute parser fuzz run"]
fn fuzz_frames() {
    let start = Instant::now();
    let mut seed = 0x13579bdfu32;
    let mut random = || {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        seed as u8
    };
    let mut count = 0u64;
    while start.elapsed() < std::time::Duration::from_secs(60) {
        let mut bytes = vec![0x02, 2, 1, 2, 0x89, 1, 0, 0x80, 1, 3, 0x82, 126, 0, 126];
        bytes.resize(140, 0);
        for _ in 0..=random() % 24 {
            let i = random() as usize % bytes.len();
            bytes[i] = random();
        }
        let mut parser = Frames::default();
        'stream: for chunk in bytes.chunks(1 + random() as usize % 32) {
            parser.append(chunk);
            loop {
                match parser.next() {
                    Ok(Some((_, data))) => assert!(data.len() <= MAX),
                    Ok(None) => break,
                    Err(_) => break 'stream,
                }
            }
        }
        count += 1;
    }
    eprintln!("{count} mutated streams");
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn endpoint_forms() {
        for addr in [
            "/run/lab",
            "unix:///run/lab",
            "localhost:23",
            "tunnel://127.0.0.1:42",
            "[::ffff:127.0.0.1]:81",
            "127.1:81",
            "tcp://127.1.2.3:42/",
            "http://127.0.0.1:11",
            "ws://[::1]:99",
        ] {
            assert!(Endpoint::parse(addr).is_ok(), "{addr}");
        }
        for remote in [
            "tcp://lab:42/",
            "tunnel://192.0.2.2:81",
            "http://192.0.2.1:42",
            "0.0.0.0:42",
            "ws://[2001:db8::1]:42",
            "[::ffff:192.0.2.1]:42",
            "localhost.example:42",
        ] {
            assert!(
                matches!(Endpoint::parse(remote), Err(Error::Protocol(msg)) if msg.contains("SSH"))
            );
        }
        for bad in [
            "ws://user@host:80",
            "wss://host:80",
            "tcp://lab:0",
            "lab:65536",
            "lab:80/path",
            "foo\r\nbar:123",
            "foo:80?q",
            "no-port",
        ] {
            assert!(Endpoint::parse(bad).is_err(), "{bad}");
        }
    }

    #[test]
    fn no_extension_or_wrong_protocol() {
        let key = STANDARD.encode([0; 16]);
        let digest =
            sha1_smol::Sha1::from(format!("{key}258EAFA5-E914-47DA-95CA-C5AB0DC85B11")).digest();
        let head=format!("HTTP/1.1 101 OK\r\nUpgrade: websocket\r\nConnection: keep-alive, Upgrade\r\nSec-WebSocket-Accept: {}\r\nSec-WebSocket-Protocol: {DATA}",STANDARD.encode(digest.bytes()));
        assert!(validate(head.as_bytes(), &key, DATA).is_ok());
        assert!(validate(head.as_bytes(), &key, CONTROL).is_err());
        assert!(validate(head.as_bytes(), "bad", DATA).is_err());
        assert!(validate(
            format!("{head}\r\nSec-WebSocket-Extensions: unknown").as_bytes(),
            &key,
            DATA
        )
        .is_err());
    }

    #[test]
    fn a_unix_server_that_stops_accepting_cannot_hold_the_client() {
        let dir = std::env::temp_dir().join(format!("kirx-connect-{}", std::process::id()));
        std::fs::create_dir_all(&dir).unwrap();
        let path = dir.join("s");
        let server = std::os::unix::net::UnixListener::bind(&path).unwrap();
        // SAFETY: a second listen on our own socket only makes its queue shorter.
        unsafe { libc::listen(server.as_raw_fd(), 0) };
        let wait = Duration::from_millis(80);
        let start = Instant::now();
        let mut held = Vec::new();
        let err = loop {
            assert!(held.len() < 8, "the queue never filled");
            match connect_unix(&path, wait) {
                Ok(s) => held.push(s),
                Err(e) => break e,
            }
        };
        assert_eq!(err.kind(), io::ErrorKind::TimedOut);
        assert!(!held.is_empty() && start.elapsed() >= wait);
        std::fs::remove_dir_all(&dir).unwrap();
        assert_eq!(
            connect_unix(&path, wait).unwrap_err().kind(),
            io::ErrorKind::NotFound
        );
        let long = "x".repeat(200);
        assert_eq!(
            connect_unix(Path::new(&long), wait).unwrap_err().kind(),
            io::ErrorKind::InvalidInput
        );
    }

    #[test]
    fn frame_cuts_and_fragment_limits() {
        let mut wire = vec![2, 126, 0, 126];
        wire.extend([42; 126]);
        wire.extend([137, 1, 3, 128, 1, 9]);
        for cut in 0..=wire.len() {
            let mut f = Frames::default();
            let mut got = Vec::new();
            for part in [&wire[..cut], &wire[cut..]] {
                f.append(part);
                while let Some(m) = f.next().unwrap() {
                    got.push(m);
                }
            }
            assert_eq!(
                got,
                vec![(9, vec![3]), (2, [vec![42; 126], vec![9]].concat())]
            );
        }
        let mut f = Frames {
            fragment: Some((2, vec![0; MAX])),
            ..Frames::default()
        };
        f.append(&[128, 1, 0]);
        assert!(f.next().is_err());
    }
}
