//! Rex control API client. One thread, and only a pending key or RPC arms a timeout. A second one connects again (hold.rs).
mod control;
mod hold;
mod input;
mod keep;
mod link;
mod output;
mod picture;
mod tty;
mod typed;
mod vt;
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
/// How its program ended. Of a signal Rex says only that there was one.
fn exit_code(last: &Value) -> i32 {
    match last["exit_code"].as_i64().unwrap_or(0) {
        code if code < 0 => 128,
        code => code as i32,
    }
}
fn first_part(screen: &Value) -> Result<&str> {
    let part = screen["content"].as_str();
    part.ok_or(Error::Protocol("invalid terminal format"))
}
/// The first words on a data connection.
fn ticket(answer: &Value) -> Result<Vec<u8>> {
    let ticket = answer["ticket"].as_str().unwrap_or("");
    let ticket = ticket.replace('+', "-").replace('/', "_");
    let raw = URL_SAFE_NO_PAD.decode(ticket.trim_end_matches('='));
    let raw = raw.ok().filter(|v| v.len() == 16);
    let raw = raw.ok_or(Error::Protocol("invalid Rex data ticket"))?;
    Ok([&[1], &raw[..]].concat())
}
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
    size: tty::Size,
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
    /// It stands in for an ordinary tab: it ends without a word when its program does, and takes no key for itself.
    kept: Option<keep::View>,
    /// The picture was of a program on the alternate screen, and the screen under it is not known.
    blind: bool,
    exit: Option<Value>,
    _claim: Option<std::fs::File>,
}

impl Client {
    fn new(endpoint: Endpoint) -> Result<Self> {
        Ok(Client {
            endpoint,
            out: output::Output::new(tty::Tty::open()?),
            hold: None,
            target: Value::Null,
            control: None,
            token: Value::Null,
            owned: true,
            size: Default::default(),
            data: None,
            spare: None,
            welcome: None,
            stream: Default::default(),
            ended: None,
            broken: None,
            doubt: false,
            far_paste: "",
            close_paste: "",
            kept: None,
            blind: false,
            exit: None,
            _claim: None,
        })
    }
    fn tab(endpoint: Endpoint) -> Result<Self> {
        let mut client = Self::new(endpoint)?;
        client.out.tty.keys.plain = true;
        client.out.filter = Some(Default::default());
        Ok(client)
    }
    /// Show a new terminal, before anything runs in it: the stream is open, so nothing it prints is missed.
    fn first(&mut self, target: Value, size: tty::Size) -> Result<()> {
        self.target = target;
        self.size = size;
        self.own("request")?;
        self.size_now()?;
        let (ws, welcome) = self.stream()?;
        self.stream = output::Stream::new(welcome.nonce);
        self.welcome = Some(welcome);
        self.data = Some(ws);
        // Rex takes its picture after the welcome. Its program starts when that is over, or the first line would be in it.
        let until = deadline();
        while self.output()?.is_none() && !self.stream.live {
            let data = self.data.as_mut().unwrap();
            tty::readable(data.fd(), until)?;
            data.read()?;
        }
        Ok(())
    }
    /// The viewer of one that runs, as soon as Rex shows it. Until then the pane says so, and it is nothing else.
    fn watch(view: keep::View) -> Result<Self> {
        let mut client = Self::tab(Endpoint::parse(&view.server)?)?;
        client.target = view.target();
        client.kept = Some(view);
        client.exit = client.recover(true)?;
        client.introduce()?;
        Ok(client)
    }
    fn show(&mut self, view: keep::View) -> Result<()> {
        self.kept = Some(view);
        self.introduce()
    }
    /// Tells kitty what this pane shows, and asks for its colours.
    fn introduce(&mut self) -> Result<()> {
        let name = self.kept.as_ref().unwrap().name();
        self.out.write(name.as_bytes())?;
        self.out.write(input::COLORS.as_bytes())?;
        self.out.tty.keys.asked = Some(Instant::now() + Duration::from_secs(2));
        Ok(())
    }
    /// Until its program ends: with its exit code. While it runs, whatever goes wrong here is tried again.
    fn stay(&mut self) -> Result<i32> {
        let mut exit = self.exit.take();
        loop {
            match self.steer(exit) {
                Ok(exit) => return Ok(exit.map_or(0, |v| exit_code(&v))),
                Err(err @ (Error::Detach | Error::Gone)) => return Err(err),
                Err(_) => std::thread::sleep(Duration::from_millis(250)),
            }
            self.lose_control();
            exit = self.recover(true)?;
        }
    }
    fn readable(&mut self, fd: std::os::fd::RawFd, deadline: Instant) -> Result<()> {
        match &mut self.hold {
            Some(hold) => hold.wait(&mut self.out, Some(fd), Some(deadline)),
            None => tty::readable(fd, deadline),
        }
    }
    fn receive(&mut self, ws: &mut Ws) -> Result<(u8, Vec<u8>)> {
        let deadline = deadline();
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
    /// The parts of a formatted screen after its first one.
    fn rest(
        &mut self,
        screen: &Value,
        size: u32,
        mut take: impl FnMut(&mut Self, &str) -> Result<()>,
    ) -> Result<()> {
        let mut offset = first_part(screen)?.len();
        let id = screen.get("id").filter(|_| screen["eof"] != true);
        while let Some(id) = id {
            let blob = self.terminal(
                "com.superlogical.terminal.blob_read",
                json!({"id":id,"offset":offset,"max_bytes":size}),
            )?;
            let part = blob["data"]
                .as_str()
                .ok_or(Error::Protocol("invalid terminal part"))?;
            take(self, part)?;
            if blob["eof"] == true {
                break;
            }
            if part.is_empty() {
                return Err(Error::Protocol(
                    "Rex terminal format returned an empty part",
                ));
            }
            offset += part.len();
            if self.hold.is_some() && offset > 64 * wire::MAX {
                return Err(Error::Protocol("Rex terminal picture is too large"));
            }
        }
        Ok(())
    }
    /// What the program shows is ready: our line goes, and keys typed at it with it.
    fn return_to(&mut self) -> Result<()> {
        if let Some(mut hold) = self.hold.take() {
            let drained = hold.drain(&mut self.out);
            self.hold = Some(hold);
            drained?;
            self.leave()?;
        }
        Ok(())
    }
    /// A stream from now on: a snapshot, then everything the program prints.
    fn stream(&mut self) -> Result<(Ws, Welcome)> {
        let res = self.call("data.connect", self.ticket_request())?;
        let ws = self.open(DATA)?;
        self.open_data(ws, &ticket(&res)?, None)
    }
    fn open(&mut self, protocol: &'static str) -> Result<Ws> {
        match self.hold {
            Some(_) => self.dial(protocol),
            None => Ws::open(&self.endpoint, protocol),
        }
    }
    fn fresh(&mut self) -> Result<Option<Value>> {
        if self.kept.is_some() {
            return self.picture();
        }
        let res = self.call("data.connect", self.ticket_request())?;
        let hello = ticket(&res)?;
        let process = self.terminal("com.superlogical.terminal.process", json!({}))?;
        let screen = self.terminal(
            "com.superlogical.terminal.format",
            json!({"format":"vt","extra_cursor":true,"extra_modes":true,
            "extra_style":true,"extra_scrolling_region":true,"max_bytes":49152}),
        )?;
        let spare = self.spare.take().and_then(|s| s.recv().ok()?.ok());
        let ws = match spare {
            Some(ws) => ws,
            None => self.open(DATA)?,
        };
        let content = first_part(&screen)?.as_bytes();
        let mut picture = self.hold.as_ref().map(|_| content.to_vec());
        let initial = picture.is_none().then_some(content);
        let (ws, welcome) = self.open_data(ws, &hello, initial)?;
        self.control.as_mut().unwrap().sent.clear();
        self.stream = output::Stream::new(welcome.nonce);
        self.welcome = Some(welcome);
        self.data = Some(ws);
        self.rest(&screen, 49152, |client, part| match &mut picture {
            Some(picture) => {
                picture.extend(part.as_bytes());
                Ok(())
            }
            None => client.out.write(part.as_bytes()),
        })?;
        if let Some(picture) = picture {
            self.return_to()?;
            self.out.write(b"\x1b[?1049l")?;
            self.forget()?;
            self.paint(&picture)?;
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
        // Only the output may be lost: then the answers still come, and say what became of the keys.
        match self.settle() {
            Err(Error::Io(_) | Error::Closed(_)) => self.lose_control(),
            Err(Error::Declined(_, true)) => return Err(Error::Gone),
            settled => settled?,
        }
        self.out.disconnected()?;
        self.data = None;
        self.broken = None;
        let since = Instant::now();
        let deadline = since + self.welcome.as_ref().map_or(Duration::ZERO, |w| w.keep);
        if let Some(view) = &mut self.kept {
            view.look();
        }
        self.out.tty.keys.interrupt();
        let mut hold = Hold::new(&self.endpoint, self.doubt, self.out.painted);
        if self.doubt || self.out.tty.keys.cut {
            hold.show(&mut self.out)?;
        }
        self.hold = Some(hold);
        let result = loop {
            if self.kept.is_some() {
                HURRY.set(Some(
                    Instant::now() + self.hold.as_mut().unwrap().patience(),
                ));
            }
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
            // Its program ended with the server. One that only restarts is back in a moment, and says so itself.
            let over = |v: &keep::View| !v.alive() && (!io || since.elapsed().as_secs() >= 3);
            if self.kept.as_ref().is_some_and(over) {
                break Err(Error::Gone);
            }
            if fresh || self.data.is_some() || !io {
                self.lose_control();
            }
            self.data = None;
            if let Err(err) = self.hold.as_mut().unwrap().failed(&mut self.out, &err) {
                break Err(err);
            }
        };
        HURRY.set(None);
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
            self.lose_control();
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

    /// Does what came already, and was not looked at, say that the program ended?
    fn heard_end(&mut self, exit: &mut Option<Value>) -> bool {
        if exit.is_none() && self.data.is_some() {
            *exit = self.output().ok().flatten();
        }
        exit.is_some()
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
        let keys = &mut self.out.tty.keys;
        if let Some(filter) = &mut self.out.filter {
            keys.copies += std::mem::take(&mut filter.copies);
        }
        let (text, take, detach) = keys.feed(bytes, self.owned);
        let theme = keys.theme.take();
        if !text.is_empty() {
            keys.unsent = Some(text); // before anything that can fail
        }
        if let Some(theme) = theme {
            match self.terminal("com.superlogical.terminal.set_theme", theme) {
                Ok(_) | Err(Error::Declined(..)) => (), // it only answers programs that ask for colours
                Err(err) => return Err(err),
            }
        }
        if take {
            self.settle()?; // what was typed before comes before
            self.own("take")?;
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
            Err(Error::Gone) if self.kept.is_none() => self.wait_key("This session has ended."),
            result => result,
        }
    }
    fn follow(&mut self, query: &str) -> Result<()> {
        self.connect(Some(query), None)?;
        let exit = self.fresh()?;
        let exit = self.steer(exit)?;
        let detail = exit
            .and_then(|v| v["exit_code"].as_u64())
            .map_or(String::new(), |c| format!(" (exit {c})"));
        self.wait_key(&format!("Rex terminal exited{detail}."))
    }
    /// Show it and send what is typed, until its program ends.
    fn steer(&mut self, mut exit: Option<Value>) -> Result<Option<Value>> {
        let mut answer = None; // the line must carry something by then
        let tunnel = matches!(self.endpoint, Endpoint::Tcp(..));
        // A picture is made for one size. A pane that changes its size in the same moment, as all do while a window opens, would
        // show it a few lines off for as long as nothing draws it again.
        let young = Instant::now() + Duration::from_millis(500);
        let mut ask = Instant::now() + QUIET; // when a server at the end of a tunnel is asked whether it is still there
        while exit.is_none() {
            // Drain read-ahead on both connections BEFORE sleeping indefinitely.
            let output = self.output();
            if let Some(filter) = &mut self.out.filter {
                let over = matches!(output, Ok(Some(_))); // then that is all there is to show
                if !over && std::mem::take(&mut filter.left) && std::mem::take(&mut self.blind) {
                    exit = self.picture()?; // the screen under the program, which Rex could not tell us before
                    continue;
                }
            }
            match output {
                Ok(Some(event)) => {
                    exit = Some(event);
                    break;
                }
                Ok(None) => (),
                Err(Error::Closed(1000 | 4000)) if self.kept.is_some() => {
                    // Closed on purpose, when the server is still there to say so.
                    let asked = self.terminal("com.superlogical.terminal.process", json!({}));
                    if matches!(asked, Err(Error::Declined(..))) {
                        return Ok(None);
                    }
                    self.lose_control();
                    exit = self.recover(true)?;
                    continue;
                }
                Err(Error::Closed(1000 | 4000)) => {
                    return self
                        .wait_key("Rex terminal block closed.")
                        .and(Err(Error::Detach))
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
                    off = self.kept.is_some() && self.out.painted && Instant::now() < young;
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
            let step = match step {
                Ok(false) if off => self.picture().map(|over| {
                    exit = over;
                    false
                }),
                step => step,
            };
            match step {
                Ok(false) => (),
                Err(Error::Detach) => return Err(Error::Detach),
                // Rex takes a terminal away with its program. What came last says how that ended, and nobody comes back from it.
                _ if self.heard_end(&mut exit) => (),
                Ok(true) => exit = self.recover(false)?,
                Err(err @ Error::Declined(_, true)) if self.data.is_some() => {
                    self.last_words(err)?
                }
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
        Ok(exit)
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
    let mut client = Client::new(endpoint)?;
    client.target = target;
    let result = client.run(&query);
    client.close();
    result
}
/// What bin/kirx asks first. An older client answers nothing it knows, so Python runs instead. 2: only a socket, or an address of this computer. 3: also ssh://. 4: a terminal kirX keeps is in one
/// window at a time. 5: also paired://.
const ABI: &str = "rex-attach-5";

fn main() {
    let mut given = env::args_os().skip(1);
    let first = given.next();
    if first.as_deref().is_some_and(|a| a == "--kirx-abi") {
        println!("{ABI}");
        return;
    }
    let cli = first.and_then(|a| a.into_string().ok()).unwrap_or_default();
    if given.next().is_some_and(|a| a == "rex") {
        match given.next().as_deref().and_then(|a| a.to_str()) {
            Some("keep") => keep::keep(cli, given),
            Some("shell") => keep::shell(given.next()),
            _ => (),
        }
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
