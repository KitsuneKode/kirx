//! Rex control API client. One thread, and only a pending key or RPC arms a timeout. A second one connects again (hold.rs).
mod control;
mod hold;
mod input;
mod keep;
mod output;
mod tty;
mod wire;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use hold::Hold;
use serde_json::{json, Value};
use std::{
    env,
    io::{self, Read},
    os::unix::fs::FileTypeExt,
    path::Path,
    time::{Duration, Instant},
};
use wire::{Endpoint, Ws, CONTROL, DATA};

const TIMEOUT: Duration = Duration::from_secs(5);
thread_local!(static HURRY: std::cell::Cell<Option<Instant>> = const { std::cell::Cell::new(None) });
/// When an answer is too late. A tab that is only opening has less time in all than one request has later.
fn deadline() -> Instant {
    let usual = Instant::now() + TIMEOUT;
    HURRY.get().map_or(usual, |t| t.min(usual))
}
/// The same as a length, never zero: zero means for ever to the kernel.
fn patience() -> Duration {
    deadline()
        .saturating_duration_since(Instant::now())
        .max(Duration::from_millis(1))
}
/// A server on TCP is asked after this long a silence, and has this long to answer.
const QUIET: Duration = Duration::from_secs(20);
const ANSWER: Duration = Duration::from_secs(10);
#[derive(Debug, Copy, Clone)]
enum Error {
    Io(io::ErrorKind),
    Protocol(&'static str),
    Closed(u16),
    Detach,
    Rejected(u8),
    Revision(Revision),
    /// The method, and whether the session or block is no longer there.
    Declined(&'static str, bool),
    Gone,
}
/// How the server's control API revisions miss ours.
#[derive(Debug, Copy, Clone, PartialEq)]
enum Revision {
    Newer,
    Older,
    Unknown,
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
fn open_data(mut ws: Ws, hello: &[u8]) -> Result<(Ws, Welcome)> {
    ws.send(2, hello)?;
    let (op, b) = ws.receive(deadline())?;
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
    size: tty::Size,
    data: Option<Ws>,
    welcome: Option<Welcome>,
    stream: output::Stream,
    /// It stands in for an ordinary tab: it ends without a word when its program does, and takes no key for itself.
    kept: Option<keep::View>,
}

impl Client {
    fn new(endpoint: Endpoint) -> Result<Self> {
        Ok(Client {
            endpoint,
            out: output::Output::new(tty::Tty::open()?),
            keys: Default::default(),
            target: Value::Null,
            control: None,
            token: Value::Null,
            owned: true,
            size: Default::default(),
            data: None,
            welcome: None,
            stream: Default::default(),
            kept: None,
        })
    }
    fn fresh(&mut self, hold: Option<&mut Hold>) -> Result<Option<Value>> {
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
        if let Some(view) = &mut self.kept {
            if !view.shows(&process, &mut self.out)? {
                return Err(Error::Gone);
            }
        }
        if self.kept.is_some() {
            // The picture has no title in it, and the program will not send it again.
            let title = self.terminal("com.superlogical.terminal.title", json!({}));
            let title = title
                .as_ref()
                .map_or("", |t| t["title"].as_str().unwrap_or(""));
            if !title.is_empty() && !title.contains(char::is_control) {
                self.out.write(format!("\x1b]2;{title}\x1b\\").as_bytes())?;
            }
        }
        let screen = self.terminal(
            "com.superlogical.terminal.format",
            json!({"format":"vt","extra_cursor":true,"extra_modes":true,
            "extra_style":true,"extra_scrolling_region":true,"max_bytes":49152}),
        )?;
        let (ws, welcome) = open_data(Ws::open(&self.endpoint, DATA)?, &hello)?;
        self.stream = output::Stream::new(welcome.nonce);
        self.welcome = Some(welcome);
        self.data = Some(ws);
        self.out.painted = true;
        if let Some(hold) = hold {
            self.leave(hold)?;
            self.out.write(b"\x1b[?1049l")?;
            self.forget()?;
        }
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

    /// Rex sends the history again. Drop ours where the pane is only this client, or it would be there twice.
    fn forget(&mut self) -> Result<()> {
        // SAFETY: both calls only read ids of this process.
        if unsafe { libc::getsid(0) == libc::getpid() } {
            self.out.write(b"\x1b[3J")?;
        }
        Ok(())
    }

    /// Back to the same program, however long it takes. Ends only with Detach or Gone.
    fn recover(&mut self, mut fresh: bool) -> Result<Option<Value>> {
        self.out.disconnected()?;
        self.data = None;
        let since = Instant::now();
        let deadline = since + self.welcome.as_ref().unwrap().keep;
        if let Some(view) = &mut self.kept {
            view.look();
        }
        let mut hold = Hold::new(&self.endpoint, self.keys.paste);
        let result = loop {
            let resume = !fresh && !hold.shown && Instant::now() < deadline;
            let attempt = if resume {
                self.resume(&mut hold)
            } else {
                fresh = true;
                self.rejoin(&mut hold)
            };
            let err = match attempt {
                Ok(None) => continue, // resuming will not do any more
                Ok(Some(exit)) => break Ok(exit),
                Err(Error::Detach) => break Err(Error::Detach),
                Err(Error::Declined(_, true)) => break Err(Error::Gone),
                Err(Error::Rejected(_)) if resume => {
                    fresh = true;
                    continue;
                }
                Err(err) => err,
            };
            // Its program ended with the server. One that only restarts is back in a moment, and says so itself.
            let back = !matches!(err, Error::Io(_) | Error::Closed(_));
            let over = |v: &keep::View| !v.alive() && (back || since.elapsed().as_secs() >= 3);
            if self.kept.as_ref().is_some_and(over) {
                break Err(Error::Gone);
            }
            let io = matches!(err, Error::Io(_) | Error::Closed(_));
            if fresh || self.data.is_some() || !io {
                self.control = None;
            }
            self.data = None;
            if let Err(err) = hold.failed(&mut self.out, &err) {
                break Err(err);
            }
        };
        self.leave(&mut hold)?;
        result
    }
    /// Carry on with the old stream, if the server kept it. Ok(None): our line is on the screen, so it will not do.
    fn resume(&mut self, hold: &mut Hold) -> Result<Option<Option<Value>>> {
        let ws = hold.dial(&mut self.out, &self.endpoint, DATA)?;
        if hold.shown {
            return Ok(None);
        }
        let old = self.welcome.as_ref().unwrap();
        let mut hello = vec![2];
        hello.extend(old.token);
        hello.extend(self.stream.received.to_le_bytes());
        let (ws, welcome) = open_data(ws, &hello)?;
        if old.nonce != welcome.nonce {
            return Err(Error::Protocol(
                "Rex changed the terminal channel during resume",
            ));
        }
        self.welcome = Some(welcome);
        self.data = Some(ws);
        self.restore_control(None)?;
        Ok(Some(None))
    }
    /// A new picture, on a new connection where the old one is not known to work.
    fn rejoin(&mut self, hold: &mut Hold) -> Result<Option<Option<Value>>> {
        if hold.shown {
            self.control = None;
        }
        let ws = match self.control {
            None => Some(hold.dial(&mut self.out, &self.endpoint, CONTROL)?),
            _ => None,
        };
        self.restore_control(ws)?;
        self.fresh(Some(hold)).map(Some)
    }
    fn leave(&mut self, hold: &mut Hold) -> Result<()> {
        if hold.leave(&mut self.out)? {
            let plain = self.keys.plain;
            self.keys = Default::default(); // what was not sent by now is not sent at all
            self.keys.plain = plain;
        }
        Ok(())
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
        if let Some(theme) = self.keys.theme.take() {
            match self.terminal("com.superlogical.terminal.set_theme", theme) {
                Ok(_) | Err(Error::Declined(..)) => (), // it only answers programs that ask for colours
                Err(err) => return Err(err),
            }
        }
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
        while !self.out.tty.ready([-1; 3], None)?[0] {}
        let _ = io::stdin().read(&mut [0]);
        Ok(())
    }

    fn run(&mut self, query: &str) -> Result<()> {
        match self.follow(query) {
            Err(Error::Gone) if self.kept.is_none() => self.wait_key("This session has ended."),
            result => result,
        }
    }
    fn follow(&mut self, query: &str) -> Result<()> {
        let query = self.kept.is_none().then_some(query);
        self.connect(query, None)?;
        let mut exit = self.fresh(None)?;
        if self.kept.is_some() {
            self.out.write(input::COLORS.as_bytes())?;
        }
        let mut answer = None; // the line must carry something by then
        let tunnel = matches!(self.endpoint, Endpoint::Tcp(..));
        // A picture is made for one size. A pane that changes its size in the same moment, as all do while a window opens, would
        // show it a few lines off for as long as nothing draws it again.
        let young = Instant::now() + Duration::from_millis(500);
        let mut ask = Instant::now() + QUIET; // when a server at the end of a tunnel is asked whether it is still there
        while exit.is_none() {
            // Drain read-ahead on both connections BEFORE sleeping indefinitely.
            match self.output() {
                Ok(Some(event)) => {
                    exit = Some(event);
                    break;
                }
                Ok(None) => (),
                Err(Error::Closed(1000 | 4000)) if self.kept.is_some() => {
                    // Closed on purpose, when the server is still there to say so.
                    let asked = self.terminal("com.superlogical.terminal.process", json!({}));
                    if matches!(asked, Err(Error::Declined(..))) {
                        return Ok(());
                    }
                    self.control = None;
                    exit = self.recover(true)?;
                    continue;
                }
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
            let mut off = false;
            let step = (|| {
                if self.keys.unsent.is_some() {
                    self.drain(false)?;
                    self.send_key()?;
                }
                self.drain(false)?;
                let fds = [
                    self.control.as_ref().unwrap().ws.fd(),
                    self.data.as_ref().unwrap().fd(),
                    self.out.tty.clock(),
                ];
                let due = answer.or_else(|| tunnel.then_some(ask));
                let first = [self.keys.deadline(), due].into_iter().flatten().min();
                let [input, ctrl, data, clock, resize] = self.out.tty.ready(fds, first)?;
                if ctrl || data {
                    answer = None;
                    ask = Instant::now() + QUIET;
                }
                if clock {
                    self.out.tty.read_clock();
                }
                // A line that died, in the sleep or behind a tunnel, looks alive until it is used.
                if clock || tunnel && answer.is_none() && ask <= Instant::now() {
                    self.control.as_mut().unwrap().ws.send(9, b"")?;
                    answer = Some(Instant::now() + if clock { TIMEOUT } else { ANSWER });
                }
                if answer.is_some_and(|t| t <= Instant::now()) {
                    return Err(Error::Io(io::ErrorKind::TimedOut));
                }
                if data && self.data.as_mut().unwrap().read().is_err() {
                    return Ok(true);
                }
                if ctrl {
                    self.drain(true)?;
                }
                if resize {
                    self.resize()?;
                    off = self.kept.is_some() && Instant::now() < young;
                }
                let mut buf = [0; 4096];
                if input {
                    match tty::read_keys(&mut buf) {
                        0 => return Err(Error::Detach),
                        n => self.input(&buf[..n])?,
                    }
                } else if self.keys.deadline().is_some_and(|t| t <= Instant::now()) {
                    self.input(&[])?;
                }
                Ok(false)
            })();
            let step = match step {
                Ok(false) if off => self.forget().and_then(|()| {
                    self.data = None; // Rex gives a viewer one stream
                    exit = self.fresh(None)?;
                    Ok(false)
                }),
                step => step,
            };
            match step {
                Ok(false) => (),
                Ok(true) => exit = self.recover(false)?,
                Err(Error::Io(_) | Error::Closed(_)) => {
                    self.control = None;
                    answer = None;
                    exit = self.recover(false)?;
                }
                Err(e) => return Err(e),
            }
        }
        if self.kept.is_some() {
            return Ok(());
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
    let mut client = Client::new(endpoint)?;
    let result = client.run(&query);
    client.close();
    result
}
/// The same for a kept terminal. Its view comes back, to say what it was.
fn show(endpoint: Endpoint, view: keep::View) -> (Option<keep::View>, Result<()>) {
    let mut client = match Client::new(endpoint) {
        Ok(client) => client,
        Err(err) => return (Some(view), Err(err)),
    };
    client.keys.plain = true;
    client.target = view.target();
    client.kept = Some(view);
    let result = client.run("");
    client.close();
    (client.kept.take(), result)
}
fn main() {
    let mut given = env::args_os().skip(1);
    let cli = given
        .next()
        .and_then(|a| a.into_string().ok())
        .unwrap_or_default();
    if given.next().is_some_and(|a| a == "rex") {
        match given.next().as_deref().and_then(|a| a.to_str()) {
            Some("keep") => keep::keep(cli, given),
            Some("shell") => keep::shell(given.next()),
            _ => (),
        }
    }
    let (endpoint,query)=args().unwrap_or_else(|_|{
        eprintln!("usage: kirx rex attach SESSION_OR_BLOCK [-S SERVER]\nUse a Unix socket path or a loopback host:port.");
        std::process::exit(2)
    });
    let message = match attach(endpoint, query) {
        Ok(()) | Err(Error::Detach) => return,
        Err(Error::Protocol(msg)) => msg.to_owned(),
        Err(Error::Gone) => "the session has ended".into(),
        Err(Error::Declined(name, _)) => format!("Rex declined {name}"),
        Err(Error::Revision(Revision::Newer)) => {
            "This Rex server is newer than this kirX understands. Update kirX.".into()
        }
        Err(Error::Revision(Revision::Older)) => {
            "This Rex server is too old for this kirX. Update Rex there.".into()
        }
        Err(Error::Revision(Revision::Unknown)) => {
            "kirX and this Rex server speak no common revision. Update both.".into()
        }
        Err(Error::Rejected(n)) => format!("Rex refused the data handshake (reason {n})"),
        Err(Error::Closed(_)) => "Rex connection closed".into(),
        Err(Error::Io(kind)) => kind.to_string(),
    };
    eprintln!("kirx rex attach: {message}");
    std::process::exit(1)
}
