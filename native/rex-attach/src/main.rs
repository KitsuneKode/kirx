//! Single-threaded Rex API 30 client. Only a pending key or RPC arms a timeout.
mod control;
mod input;
mod output;
mod tty;
mod wire;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use serde_json::{json, Value};
use std::{
    env,
    io::{self, Read},
    os::unix::fs::FileTypeExt,
    path::Path,
    time::{Duration, Instant},
};
use wire::{Endpoint, Ws, DATA};

const TIMEOUT: Duration = Duration::from_secs(5);
#[derive(Debug, Copy, Clone)]
enum Error {
    Io(io::ErrorKind),
    Protocol(&'static str),
    Closed(u16),
    Detach,
    Rejected(u8),
    Declined(&'static str),
}
type Result<T> = std::result::Result<T, Error>;
impl From<io::Error> for Error {
    fn from(e: io::Error) -> Self {
        Self::Io(e.kind())
    }
}

struct Welcome {
    token: [u8; 16],
    keep: Duration,
    nonce: u64,
}
fn open_data(endpoint: &Endpoint, hello: &[u8]) -> Result<(Ws, Welcome)> {
    let mut ws = Ws::open(endpoint, DATA)?;
    ws.send(2, hello)?;
    let (op, b) = ws.receive(Instant::now() + TIMEOUT)?;
    if op != 2 {
        return Err(Error::Protocol("expected a binary Rex data welcome"));
    }
    if b.len() == 2 && b[0] == 130 {
        return Err(Error::Rejected(b[1]));
    }
    if b.len() != 32 || b[0] != 129 || b[17..20] != [0; 3] {
        return Err(Error::Protocol("invalid Rex data welcome"));
    }
    let nonce = u64::from_le_bytes(b[24..].try_into().unwrap());
    if nonce == 0 {
        return Err(Error::Protocol("Rex data welcome has no channel nonce"));
    }
    let keep = Duration::from_millis(u32::from_le_bytes(b[20..24].try_into().unwrap()) as u64);
    Ok((
        ws,
        Welcome {
            token: b[1..17].try_into().unwrap(),
            keep,
            nonce,
        },
    ))
}

struct Client {
    endpoint: Endpoint,
    out: output::Output,
    keys: input::Input,
    target: Value,
    control: Option<control::Control>,
    token: Value,
    owned: bool,
    size: (u16, u16),
    data: Option<Ws>,
    welcome: Option<Welcome>,
    stream: output::Stream,
}

impl Client {
    fn fresh(&mut self) -> Result<Option<Value>> {
        let mut args = self.target.clone();
        args["data_ref_id"] = json!("terminal");
        args["subprotocol"] = json!(DATA);
        let res = self.call("data.connect", args)?;
        let ticket = res["ticket"]
            .as_str()
            .unwrap_or("")
            .replace('+', "-")
            .replace('/', "_");
        let raw = URL_SAFE_NO_PAD
            .decode(ticket.trim_end_matches('='))
            .ok()
            .filter(|v| v.len() == 16)
            .ok_or(Error::Protocol("invalid Rex data ticket"))?;
        let mut hello = vec![1];
        hello.extend(raw);
        let process = self.terminal("com.superlogical.terminal.process", json!({}))?;
        let screen = self.terminal(
            "com.superlogical.terminal.format",
            json!({"format":"vt","extra_cursor":true,"extra_modes":true,
            "extra_style":true,"extra_scrolling_region":true,"max_bytes":49152}),
        )?;
        let (ws, welcome) = open_data(&self.endpoint, &hello)?;
        self.stream = output::Stream::new(welcome.nonce);
        self.welcome = Some(welcome);
        self.data = Some(ws);
        self.out.painted = true;
        self.out.write(b"\x1b[!p\x1b[2J\x1b[H")?;
        let content = screen["content"]
            .as_str()
            .ok_or(Error::Protocol("invalid terminal format"))?;
        self.out.write(content.as_bytes())?;
        let mut offset = content.len();
        if let Some(id) = screen.get("id").filter(|_| screen["eof"] != true) {
            loop {
                let blob = self.terminal(
                    "com.superlogical.terminal.blob_read",
                    json!({"id":id,"offset":offset,"max_bytes":49152}),
                )?;
                let part = blob["data"]
                    .as_str()
                    .ok_or(Error::Protocol("invalid terminal part"))?;
                self.out.write(part.as_bytes())?;
                if blob["eof"] == true {
                    break;
                }
                if part.is_empty() {
                    return Err(Error::Protocol(
                        "Rex terminal format returned an empty part",
                    ));
                }
                offset += part.len();
            }
        }
        Ok(process.get("last_exit").filter(|v| !v.is_null()).cloned())
    }

    fn recover(&mut self, mut fresh: bool) -> Result<Option<Value>> {
        self.out.disconnected()?;
        self.data = None;
        let deadline = Instant::now() + self.welcome.as_ref().unwrap().keep;
        let retry = deadline.max(Instant::now() + TIMEOUT);
        loop {
            let attempt = (|| {
                if !fresh && Instant::now() < deadline {
                    let old = self.welcome.as_ref().unwrap();
                    let mut hello = vec![2];
                    hello.extend(old.token);
                    hello.extend(self.stream.received.to_le_bytes());
                    match open_data(&self.endpoint, &hello) {
                        Err(Error::Rejected(_)) => (),
                        Err(e) => return Err(e),
                        Ok((ws, welcome)) => {
                            if old.nonce != welcome.nonce {
                                return Err(Error::Protocol(
                                    "Rex changed the terminal channel during resume",
                                ));
                            }
                            self.welcome = Some(welcome);
                            self.data = Some(ws);
                            self.restore_control()?;
                            return Ok(None);
                        }
                    }
                }
                fresh = true;
                self.restore_control()?;
                self.fresh()
            })();
            match attempt {
                Err(Error::Io(_) | Error::Closed(_)) if Instant::now() < retry => {
                    if fresh || self.data.is_some() {
                        self.control = None;
                    }
                    self.data = None;
                    self.out
                        .tty
                        .pause(Instant::now() + Duration::from_millis(250))?;
                }
                _ => return attempt,
            }
        }
    }

    fn output(&mut self) -> Result<Option<Value>> {
        let ws = self.data.as_mut().unwrap();
        while let Some((op, body)) = ws.message()? {
            if op != 2 {
                return Err(Error::Protocol("expected binary stream data from Rex"));
            }
            if let Some(exit) = self.stream.feed(&body, &mut self.out)? {
                return Ok(Some(exit));
            }
        }
        Ok(None)
    }
    fn input(&mut self, bytes: &[u8]) -> Result<()> {
        let (text, take, detach) = self.keys.feed(bytes, self.owned);
        if take {
            self.keys.unsent = Some(text);
            self.own("take")?;
        } else if !text.is_empty() {
            self.keys.unsent = Some(text);
        }
        self.send_key()?;
        if detach {
            return Err(Error::Detach);
        }
        Ok(())
    }
    fn send_key(&mut self) -> Result<()> {
        // If take failed, keep the key. Once write starts it must never be replayed.
        if let Some(data) = self.keys.unsent.take() {
            self.terminal("com.superlogical.terminal.write", json!({"data":data}))?;
        }
        Ok(())
    }
    fn wait_key(&mut self, notice: &str) -> Result<()> {
        self.out.clear();
        self.out.disconnected()?;
        self.out.write(
            format!("\x1b[0m\x1b[?25h\r\n{notice} Press any key to close.\r\n").as_bytes(),
        )?;
        while !self.out.tty.ready(-1, -1, None)?[0] {}
        let _ = io::stdin().read(&mut [0]);
        Ok(())
    }

    fn run(&mut self, query: &str) -> Result<()> {
        self.connect(Some(query))?;
        let mut exit = self.fresh()?;
        while exit.is_none() {
            // Drain read-ahead on both connections BEFORE sleeping indefinitely.
            match self.output() {
                Ok(Some(event)) => {
                    exit = Some(event);
                    break;
                }
                Ok(None) => (),
                Err(Error::Closed(1000 | 4000)) => {
                    return self.wait_key("Rex terminal block closed.")
                }
                Err(Error::Io(_) | Error::Closed(0)) => {
                    exit = self.recover(false)?;
                    continue;
                }
                Err(Error::Closed(code)) => {
                    exit = self.recover(code == 1013)?;
                    continue;
                }
                Err(e) => return Err(e),
            }
            let step = (|| {
                if self.keys.unsent.is_some() {
                    self.drain(false)?;
                    self.send_key()?;
                }
                self.drain(false)?;
                let [input, ctrl, data, resize] = self.out.tty.ready(
                    self.control.as_ref().unwrap().ws.fd(),
                    self.data.as_ref().unwrap().fd(),
                    self.keys.deadline(),
                )?;
                if data && self.data.as_mut().unwrap().read().is_err() {
                    return Ok(true);
                }
                if ctrl {
                    self.drain(true)?;
                }
                if resize {
                    self.resize()?;
                }
                let mut buf = [0; 4096];
                if input {
                    // SAFETY: read at most buf.len() bytes into this writable array.
                    // Stdin's buffered reader could retain bytes past the next poll.
                    let n = unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) };
                    if n <= 0 {
                        return Err(Error::Detach);
                    }
                    self.input(&buf[..n as usize])?;
                } else if self.keys.deadline().is_some_and(|t| t <= Instant::now()) {
                    self.input(&[])?;
                }
                Ok(false)
            })();
            match step {
                Ok(false) => (),
                Ok(true) => exit = self.recover(false)?,
                Err(Error::Io(_) | Error::Closed(_)) => {
                    self.control = None;
                    exit = self.recover(false)?;
                }
                Err(e) => return Err(e),
            }
        }
        let detail = exit
            .and_then(|v| v["exit_code"].as_u64())
            .map_or(String::new(), |c| format!(" (exit {c})"));
        self.wait_key(&format!("Rex terminal exited{detail}."))
    }
    fn close(&mut self) {
        if let Some(data) = &mut self.data {
            data.close();
        }
        if let Some(ctrl) = &mut self.control {
            ctrl.ws.close();
        }
        if self.out.painted {
            self.out.clear();
            let _ = self.out.disconnected();
            let _ = self.out.write(
                b"\x1b[?1049l\x1b[!p\x1b[?1000;1002;1003;1004;1006;2004l\x1b[=0u\x1b[0m\x1b[?25h",
            );
        }
    }
}

fn default_socket() -> String {
    if let Ok(s) = env::var("REX_SERVER") {
        if !s.is_empty() {
            return s;
        }
    }
    let base = env::var("XDG_RUNTIME_DIR")
        .ok()
        .filter(|s| !s.is_empty())
        .unwrap_or_else(|| format!("/run/user/{}", unsafe { libc::getuid() }));
    let legacy = format!("{base}/rex");
    let modern = format!("{legacy}/server.sock");
    if !Path::new(&modern).exists()
        && Path::new(&legacy)
            .metadata()
            .is_ok_and(|m| m.file_type().is_socket())
    {
        legacy
    } else {
        modern
    }
}

fn args() -> Result<(Endpoint, String)> {
    // argv[1] is the CLI path, as with python3 bin/kittymux rex attach ...
    let mut args = env::args().skip(2);
    let usage = Error::Protocol("usage: kirx rex attach SESSION_OR_BLOCK [-S SERVER]");
    if args.next().as_deref() != Some("rex") {
        return Err(usage);
    }
    let (mut server, mut query) = (None, None);
    let mut options = true;
    let mut attach = false;
    while let Some(s) = args.next() {
        if options && s == "--" {
            options = false;
        } else if options && matches!(s.as_str(), "-S" | "--server") {
            server = Some(args.next().ok_or(usage)?);
        } else if options && s.starts_with("--server=") {
            server = Some(s[9..].to_string());
        } else if options && s.starts_with("-S") {
            server = Some(s[2..].trim_start_matches('=').to_string());
        } else if options && s.starts_with('-') && s != "-" {
            return Err(usage);
        } else if !attach && s == "attach" {
            attach = true;
        } else if !attach || query.replace(s).is_some() {
            return Err(usage);
        }
    }
    Ok((
        Endpoint::parse(&server.unwrap_or_else(default_socket))?,
        query.ok_or(usage)?,
    ))
}

fn attach(endpoint: Endpoint, query: String) -> Result<()> {
    let mut client = Client {
        endpoint,
        out: output::Output::new(tty::Tty::open()?),
        keys: Default::default(),
        target: Value::Null,
        control: None,
        token: Value::Null,
        owned: true,
        size: (0, 0),
        data: None,
        welcome: None,
        stream: Default::default(),
    };
    let result = client.run(&query);
    client.close();
    result
}
/// What bin/kirx asks first. An older client answers nothing it knows, so Python runs instead. 2: only a socket, or an address of this computer.
const ABI: &str = "rex-attach-2";

fn main() {
    if env::args_os().nth(1).is_some_and(|a| a == "--kirx-abi") {
        println!("{ABI}");
        return;
    }
    let (endpoint,query)=args().unwrap_or_else(|_|{
        eprintln!("usage: kirx rex attach SESSION_OR_BLOCK [-S SERVER]\nUse a Unix socket path or a loopback host:port.");
        std::process::exit(2)
    });
    let message = match attach(endpoint, query) {
        Ok(()) | Err(Error::Detach) => return,
        Err(Error::Protocol(msg)) => msg.to_owned(),
        Err(Error::Declined(name)) => format!("Rex declined {name}"),
        Err(Error::Rejected(n)) => format!("Rex refused the data handshake (reason {n})"),
        Err(Error::Closed(_)) => "Rex connection closed".into(),
        Err(Error::Io(kind)) => kind.to_string(),
    };
    eprintln!("kirx rex attach: {message}");
    std::process::exit(1)
}
