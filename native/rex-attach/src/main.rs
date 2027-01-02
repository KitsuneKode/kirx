//! Rex control API client. One thread, and only a pending key or RPC arms a timeout. A second one connects again (hold.rs).
mod control;
mod hold;
mod input;
mod link;
mod output;
mod tty;
mod typed;
mod wire;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use hold::Hold;
use serde_json::{json, Value};
use std::{
    env, io,
    os::unix::fs::FileTypeExt,
    path::Path,
    sync::mpsc,
    thread,
    time::{Duration, Instant},
};
use wire::{Endpoint, Ws, CONTROL, DATA};

const TIMEOUT: Duration = Duration::from_secs(5);
/// A server on TCP is asked after this long a silence, and has this long to answer.
const QUIET: Duration = Duration::from_secs(20);
const ANSWER: Duration = Duration::from_secs(10);
#[derive(Debug, Clone)]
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
    Link(link::Found),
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
struct Client {
    endpoint: Endpoint,
    out: output::Output,
    hold: Option<Hold>,
    target: Value,
    control: Option<control::Control>,
    token: Value,
    owned: bool,
    size: (u16, u16),
    data: Option<Ws>,
    spare: Option<mpsc::Receiver<Result<Ws>>>,
    welcome: Option<Welcome>,
    stream: output::Stream,
    /// How the program or its stream ended, seen while a key waited for its answer.
    ended: Option<Value>,
    broken: Option<Error>,
    /// The line dropped with keys on it: nobody knows whether they arrived.
    doubt: bool,
    /// What ends the paste the program there is inside of; and that, when it is time.
    far_paste: &'static str,
    close_paste: &'static str,
}

impl Client {
    fn readable(&mut self, fd: std::os::fd::RawFd, deadline: Instant) -> Result<()> {
        match &mut self.hold {
            Some(hold) => hold.wait(&mut self.out, Some(fd), Some(deadline)),
            None => tty::readable(fd, deadline),
        }
    }
    fn receive(&mut self, ws: &mut Ws) -> Result<(u8, Vec<u8>)> {
        let deadline = Instant::now() + TIMEOUT;
        loop {
            if let Some(msg) = ws.message()? {
                return Ok(msg);
            }
            self.readable(ws.fd(), deadline)?;
            ws.read()?;
        }
    }

    fn paint(&mut self, content: &[u8]) -> Result<()> {
        self.out.painted = true;
        self.out.write(b"\x1b[!p\x1b[2J\x1b[H")?;
        self.out.write(content)
    }

    fn open_data(
        &mut self,
        mut ws: Ws,
        hello: &[u8],
        initial: Option<&[u8]>,
    ) -> Result<(Ws, Welcome)> {
        ws.send(2, hello)?;
        if let Some(screen) = initial {
            self.paint(screen)?;
        }
        let (op, b) = self.receive(&mut ws)?;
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
    fn ticket_request(&self) -> Value {
        let mut args = self.target.clone();
        args["data_ref_id"] = json!("terminal");
        args["subprotocol"] = json!(DATA);
        args
    }
    /// Open the second connection while the first is still talking. Its ticket comes later.
    fn open_ahead(&mut self) -> Result<()> {
        let (send, spare) = mpsc::channel();
        let to = self.endpoint.clone();
        thread::Builder::new().spawn(move || send.send(Ws::open(&to, DATA)))?;
        self.spare = Some(spare);
        Ok(())
    }
    fn fresh(&mut self) -> Result<Option<Value>> {
        let res = self.call("data.connect", self.ticket_request())?;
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
        let spare = self.spare.take().and_then(|s| s.recv().ok()?.ok());
        let ws = match spare {
            Some(ws) => ws,
            None if self.hold.is_some() => self.dial(DATA)?,
            None => Ws::open(&self.endpoint, DATA)?,
        };
        let content = screen["content"]
            .as_str()
            .ok_or(Error::Protocol("invalid terminal format"))?;
        let mut picture = self.hold.as_ref().map(|_| content.as_bytes().to_vec());
        let initial = picture.is_none().then_some(content.as_bytes());
        let (ws, welcome) = self.open_data(ws, &hello, initial)?;
        self.control.as_mut().unwrap().sent.clear();
        self.stream = output::Stream::new(welcome.nonce);
        self.welcome = Some(welcome);
        self.data = Some(ws);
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
                if let Some(picture) = &mut picture {
                    if offset + part.len() > 64 * wire::MAX {
                        return Err(Error::Protocol("Rex terminal picture is too large"));
                    }
                    picture.extend(part.as_bytes());
                } else {
                    self.out.write(part.as_bytes())?;
                }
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
        if let Some(picture) = picture {
            self.hold.as_mut().unwrap().drain(&mut self.out)?;
            self.leave()?;
            self.out.write(b"\x1b[?1049l")?;
            // Rex sends the history again. Clear ours only where the pane is this client alone.
            // SAFETY: both calls only read ids of this process.
            if unsafe { libc::getsid(0) == libc::getpid() } {
                self.out.write(b"\x1b[3J")?;
            }
            self.paint(&picture)?;
        }
        Ok(process.get("last_exit").filter(|v| !v.is_null()).cloned())
    }

    /// Back to the same program, however long it takes. Ends only with Detach or Gone.
    fn recover(&mut self, mut fresh: bool) -> Result<Option<Value>> {
        // Only the output may be lost: then the answers still come, and say what became of the keys.
        match self.settle() {
            Err(Error::Io(_) | Error::Closed(_)) => self.lose_control(),
            Err(Error::Declined(_, true)) => return Err(Error::Gone),
            settled => settled?,
        }
        self.out.disconnected()?;
        self.data = None;
        self.broken = None;
        let deadline = Instant::now() + self.welcome.as_ref().unwrap().keep;
        self.out.tty.keys.interrupt();
        let mut hold = Hold::new(&self.endpoint, self.doubt);
        if self.doubt || self.out.tty.keys.cut {
            hold.show(&mut self.out)?;
        }
        self.hold = Some(hold);
        let result = loop {
            let resume = !fresh && !self.hold.as_ref().unwrap().shown && Instant::now() < deadline;
            let attempt = if resume {
                self.resume()
            } else {
                fresh = true;
                self.rejoin()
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
            let io = matches!(err, Error::Io(_) | Error::Closed(_) | Error::Link(_));
            if fresh || self.data.is_some() || !io {
                self.control = None;
            }
            self.data = None;
            if let Err(err) = self.hold.as_mut().unwrap().failed(&mut self.out, &err) {
                break Err(err);
            }
        };
        self.leave()?;
        self.hold = None;
        result
    }
    fn dial(&mut self, protocol: &'static str) -> Result<Ws> {
        self.hold
            .as_mut()
            .unwrap()
            .dial(&mut self.out, &self.endpoint, protocol)
    }
    /// Carry on with the old stream, if the server kept it. Ok(None): our line is on the screen, so it will not do.
    fn resume(&mut self) -> Result<Option<Option<Value>>> {
        let ws = self.dial(DATA)?;
        if self.hold.as_ref().unwrap().shown {
            return Ok(None);
        }
        let old = self.welcome.as_ref().unwrap();
        let mut hello = vec![2];
        hello.extend(old.token);
        hello.extend(self.stream.received.to_le_bytes());
        let nonce = old.nonce;
        let (ws, welcome) = self.open_data(ws, &hello, None)?;
        if nonce != welcome.nonce {
            return Err(Error::Protocol(
                "Rex changed the terminal channel during resume",
            ));
        }
        self.welcome = Some(welcome);
        self.data = Some(ws);
        if !self.hold.as_ref().unwrap().shown {
            let ws = if self.control.is_none() {
                Some(self.dial(CONTROL)?)
            } else {
                None
            };
            self.restore_control(ws)?;
            self.hold.as_mut().unwrap().drain(&mut self.out)?;
        }
        if self.hold.as_ref().unwrap().shown {
            self.data = None;
            return Ok(None);
        }
        Ok(Some(None))
    }
    /// A new picture, on a new connection where the old one is not known to work.
    fn rejoin(&mut self) -> Result<Option<Option<Value>>> {
        if self.hold.as_ref().unwrap().shown {
            self.control = None;
        }
        let ws = match self.control {
            None => Some(self.dial(CONTROL)?),
            _ => None,
        };
        self.restore_control(ws)?;
        self.hold.as_mut().unwrap().settle(&mut self.out)?;
        self.fresh().map(Some)
    }
    fn leave(&mut self) -> Result<()> {
        if self.hold.as_mut().unwrap().leave(&mut self.out)? {
            self.out.tty.keys.unsent = None;
            self.close_paste = self.far_paste;
            self.doubt = false;
        }
        Ok(())
    }

    fn output(&mut self) -> Result<Option<Value>> {
        if let Some(err) = self.broken.take() {
            return Err(err);
        }
        if self.ended.is_some() {
            return Ok(self.ended.take());
        }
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
        let (text, take, detach) = self.out.tty.keys.feed(bytes, self.owned);
        if take {
            self.out.tty.keys.unsent = Some(text);
            self.settle()?; // what was typed before comes before
            self.own("take")?;
        } else if !text.is_empty() {
            self.out.tty.keys.unsent = Some(text);
        }
        self.send_key()?;
        if detach {
            return Err(Error::Detach);
        }
        Ok(())
    }
    fn send_key(&mut self) -> Result<()> {
        // If take failed, keep the key. Once write starts it must never be replayed.
        if self.out.tty.keys.unsent.is_some() {
            self.room()?;
            let data = self.out.tty.keys.unsent.take().unwrap();
            self.write_keys(data)?;
        }
        Ok(())
    }
    fn wait_key(&mut self, notice: &str) -> Result<()> {
        if let Some(ctrl) = &mut self.control {
            ctrl.typed = Default::default(); // the program has ended: no key arrives any more, so none is waited for
        }
        self.out.clear();
        self.out.disconnected()?;
        self.out
            .write(format!("\x1b[0m\x1b[?25h\r\n{notice} Press Enter to close.\r\n").as_bytes())?;
        self.out.tty.keys.interrupt();
        let mut buf = [0; 4096];
        loop {
            while !self.out.tty.ready([-1; 3], None)?[0] {}
            let n = tty::read_keys(&mut buf);
            if n == 0 || !self.out.tty.keys.offline(&buf[..n])?.is_empty() {
                return Ok(());
            }
        }
    }

    fn run(&mut self, query: &str) -> Result<()> {
        match self.follow(query) {
            Err(Error::Gone) => self.wait_key("This session has ended."),
            result => result,
        }
    }
    fn follow(&mut self, query: &str) -> Result<()> {
        self.connect(Some(query), None)?;
        let mut exit = self.fresh()?;
        let mut answer = None; // the line must carry something by then
        let tunnel = matches!(self.endpoint, Endpoint::Tcp(..));
        let mut ask = Instant::now() + QUIET; // when a server at the end of a tunnel is asked whether it is still there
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
                if self.out.tty.keys.unsent.is_some() {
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
                let keys_due = self.out.tty.keys.deadline();
                let answer_due = self.control.as_ref().unwrap().typed.due;
                let first = [keys_due, due, answer_due].into_iter().flatten().min();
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
                let typed = &self.control.as_ref().unwrap().typed;
                if typed.due.is_some_and(|t| t <= Instant::now()) {
                    return Err(Error::Io(io::ErrorKind::TimedOut));
                }
                if resize {
                    self.resize()?;
                }
                let mut buf = [0; 4096];
                if input {
                    match tty::read_keys(&mut buf) {
                        0 => return Err(Error::Detach),
                        n => self.input(&buf[..n])?,
                    }
                } else if keys_due.is_some_and(|t| t <= Instant::now()) {
                    self.input(&[])?;
                }
                // The line is back, and what it cut came only now: the same words, and a new picture.
                Ok(self.out.tty.keys.cut)
            })();
            match step {
                Ok(false) => (),
                Ok(true) => exit = self.recover(false)?,
                Err(err @ Error::Declined(_, true)) => self.last_words(err)?,
                Err(Error::Io(_) | Error::Closed(_)) => {
                    self.lose_control();
                    answer = None;
                    exit = match self.ended.take() {
                        None => self.recover(false)?,
                        ended => ended,
                    };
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
        let _ = self.settle_quietly();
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
    let usage = || Error::Protocol("usage: kirx rex attach SESSION_OR_BLOCK [-S SERVER]");
    if args.next().as_deref() != Some("rex") {
        return Err(usage());
    }
    let (mut server, mut query) = (None, None);
    let mut options = true;
    let mut attach = false;
    while let Some(s) = args.next() {
        if options && s == "--" {
            options = false;
        } else if options && matches!(s.as_str(), "-S" | "--server") {
            server = Some(args.next().ok_or_else(usage)?);
        } else if options && s.starts_with("--server=") {
            server = Some(s[9..].to_string());
        } else if options && s.starts_with("-S") {
            server = Some(s[2..].trim_start_matches('=').to_string());
        } else if options && s.starts_with('-') && s != "-" {
            return Err(usage());
        } else if !attach && s == "attach" {
            attach = true;
        } else if !attach || query.replace(s).is_some() {
            return Err(usage());
        }
    }
    Ok((
        Endpoint::parse(&server.unwrap_or_else(default_socket))?,
        query.ok_or_else(usage)?,
    ))
}

fn attach(mut endpoint: Endpoint, query: String) -> Result<()> {
    let mut target = Value::Null;
    let _in_use = match &mut endpoint {
        Endpoint::Link(address, path) => {
            // Before the keys are ours: ssh may have a question.
            let (found, known) = link::find(address, true, &query)?;
            target = known.unwrap_or_default();
            *path = found;
            Some(link::hold(path)?)
        }
        _ => None,
    };
    let mut client = Client {
        endpoint,
        out: output::Output::new(tty::Tty::open()?),
        hold: None,
        target,
        control: None,
        token: Value::Null,
        owned: true,
        size: (0, 0),
        data: None,
        spare: None,
        welcome: None,
        stream: Default::default(),
        ended: None,
        broken: None,
        doubt: false,
        far_paste: "",
        close_paste: "",
    };
    let result = client.run(&query);
    client.close();
    result
}
/// What bin/kirx asks first. An older client answers nothing it knows, so Python runs instead. 2: only a socket, or an address of this computer. 3: also ssh://.
const ABI: &str = "rex-attach-3";

fn main() {
    if env::args_os().nth(1).is_some_and(|a| a == "--kirx-abi") {
        println!("{ABI}");
        return;
    }
    let (endpoint,query)=args().unwrap_or_else(|_|{
        eprintln!("usage: kirx rex attach SESSION_OR_BLOCK [-S SERVER]\nUse a Unix socket path, a loopback host:port or ssh://HOST.");
        std::process::exit(2)
    });
    let message = match attach(endpoint, query) {
        Ok(()) | Err(Error::Detach) => return,
        Err(Error::Protocol(msg)) => msg.to_owned(),
        Err(Error::Link(found)) => found.why,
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
