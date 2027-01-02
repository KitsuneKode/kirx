//! Rex control API client. One thread, and only a pending key or RPC arms a timeout. A second one connects again (hold.rs).
mod control;
mod hold;
mod input;
mod keep;
mod output;
mod tty;
mod vt;
mod wire;
use base64::{engine::general_purpose::URL_SAFE_NO_PAD, Engine};
use control::rows;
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
/// As much of a picture as Rex puts into one answer.
const PART: u32 = 900_000;
/// A colour nobody uses, by a shade: the mark in a stream that says where a picture was taken.
const MARK: &str = "254=#e4e4e3";
/// A screen as a new pane has it.
const CLEAN: &[u8] =
    b"\x1b[?1049l\x1b[!p\x1b[?1000;1002;1003;1004;1006;2004l\x1b[=0u\x1b[0m\x1b[2J\x1b[H";

/// What came from a stream, until there is enough of it.
fn collect(
    ws: &mut Ws,
    raw: &mut Raw,
    until: Instant,
    enough: impl Fn(&Raw) -> bool,
) -> Result<()> {
    loop {
        while let Some((_, body)) = ws.message()? {
            raw.add(&body);
        }
        if enough(raw) {
            return Ok(());
        }
        tty::readable(ws.fd(), until)?;
        ws.read()?;
    }
}
/// Everything that is on its way.
fn quiet(ws: &mut Ws, raw: &mut Raw) -> Result<()> {
    let until = deadline();
    loop {
        let was = raw.bytes.len();
        let pause = Instant::now() + Duration::from_millis(15);
        match collect(ws, raw, pause.min(until), |raw| raw.bytes.len() > was) {
            Ok(()) if Instant::now() < until => (),
            Ok(()) | Err(Error::Io(io::ErrorKind::TimedOut)) => return Ok(()),
            Err(err) => return Err(err),
        }
    }
}
/// How its program ended. Of a signal Rex says only that there was one.
fn exit_code(last: &Value) -> i32 {
    match last["exit_code"].as_i64().unwrap_or(0) {
        code if code < 0 => 128,
        code => code as i32,
    }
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
    /// The picture was of a program on the alternate screen, and the screen under it is not known.
    blind: bool,
    exit: Option<Value>,
    _claim: Option<std::fs::File>,
}

/// A raw stream, and Rex's messages in it.
struct Raw {
    bytes: Vec<u8>,
    nonce: String,
    messages: Vec<(usize, usize, Value)>,
    scanned: usize,
}
impl Raw {
    fn add(&mut self, more: &[u8]) {
        self.bytes.extend_from_slice(more);
        let (from, head) = (self.scanned, self.nonce.len() + 8);
        for (a, b, message) in vt::messages(&self.bytes[from..], &self.nonce) {
            self.messages.push((from + a, from + b, message));
        }
        let end = self.messages.last().map_or(0, |m| m.1).max(from);
        let open = memchr::memmem::rfind(&self.bytes[end..], b"\x1b_rex1;");
        let tail = self.bytes.len().saturating_sub(head);
        self.scanned = open.map_or(tail, |n| tail.min(end + n)).max(end);
    }
    fn first(&self, kind: &str) -> Option<&(usize, usize, Value)> {
        self.messages.iter().find(|m| m.2["type"] == kind)
    }
    /// Did the program print nothing before this place?
    fn silent(&self, to: usize) -> bool {
        let Some(first) = self.first("resize") else {
            return false;
        };
        let ours = self.messages.iter().filter(|m| m.0 > first.0 && m.1 <= to);
        ours.map(|m| m.1 - m.0).sum::<usize>() == to - first.1
    }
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
            blind: false,
            exit: None,
            _claim: None,
        })
    }
    fn tab(endpoint: Endpoint, control: Option<control::Control>, target: Value) -> Result<Self> {
        let mut client = Self::new(endpoint)?;
        client.keys.plain = true;
        client.out.filter = Some(Default::default());
        client.control = control;
        client.target = target;
        Ok(client)
    }
    /// The viewer of a new terminal, before anything runs in it: the stream is open, so nothing it prints is missed.
    fn first(
        endpoint: Endpoint,
        control: control::Control,
        target: Value,
        size: tty::Size,
    ) -> Result<Self> {
        let mut client = Self::tab(endpoint, Some(control), target)?;
        client.size = size;
        client.own("request")?;
        client.resize()?;
        let (ws, welcome) = client.dial()?;
        client.stream = output::Stream::new(welcome.nonce);
        client.welcome = Some(welcome);
        client.data = Some(ws);
        // Rex takes its picture after the welcome. Its program starts when that is over, or the first line would be in it.
        let until = deadline();
        while client.output()?.is_none() && !client.stream.live {
            let data = client.data.as_mut().unwrap();
            tty::readable(data.fd(), until)?;
            data.read()?;
        }
        Ok(client)
    }
    /// The viewer of one that runs, as soon as Rex shows it. Until then the pane says so, and it is nothing else.
    fn watch(view: keep::View) -> Result<Self> {
        let mut client = Self::tab(Endpoint::parse(&view.server)?, None, view.target())?;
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
        self.keys.asked = Some(Instant::now() + Duration::from_secs(2));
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
            self.control = None;
            exit = self.recover(true)?;
        }
    }
    /// A stream from now on: a snapshot, then everything the program prints.
    fn dial(&mut self) -> Result<(Ws, Welcome)> {
        let mut args = self.target.clone();
        args["data_ref_id"] = json!("terminal");
        args["subprotocol"] = json!(DATA);
        let res = self.call("data.connect", args)?;
        open_data(Ws::open(&self.endpoint, DATA)?, &ticket(&res)?)
    }

    /// What a program that runs has on its screen, and its history, painted as it was at one place in its stream. The stream
    /// goes on from exactly that place. Rex does not say where a picture belongs, so it is taken between two marks: a change
    /// of colours leaves one in the stream, and a program does not notice. With nothing between them, the picture belongs there.
    fn picture(&mut self, hold: Option<&mut Hold>) -> Result<Option<Value>> {
        let process = self.terminal("com.superlogical.terminal.process", json!({}))?;
        let view = self.kept.as_mut().unwrap();
        if !view.shows(&process) {
            return Err(Error::Gone);
        }
        view.write()?;
        if let Some(mut old) = self.data.take() {
            old.close();
        }
        let until = deadline();
        let (mut ws, welcome) = loop {
            match self.dial() {
                Err(Error::Rejected(2)) if Instant::now() < until => {
                    std::thread::sleep(Duration::from_millis(5)); // the old stream is not closed yet
                }
                dialed => break dialed?,
            }
        };
        let mut raw = Raw {
            bytes: Vec::new(),
            nonce: welcome.nonce.to_string(),
            messages: Vec::new(),
            scanned: 0,
        };
        // The picture has no title in it, and the program will not send it again.
        let title = self.terminal("com.superlogical.terminal.title", json!({}));
        collect(&mut ws, &mut raw, until, |raw| {
            raw.first("resize").is_some()
        })?;
        let theme = raw.messages.iter().rev().find(|m| m.2["type"] == "theme");
        let mut theme = theme.map_or(json!({}), |m| m.2.clone());
        theme.as_object_mut().unwrap().remove("type");
        let mut mark = theme.clone();
        let mut palette = rows(&theme["palette"]).to_vec();
        palette.push(MARK.into());
        mark["palette"] = palette.into();
        let (mut frozen, mut seen) = (None, 0);
        for round in 0.. {
            let marked = self.owned && self.colours(&mark);
            if !marked {
                quiet(&mut ws, &mut raw)?;
            }
            let before = raw.bytes.len();
            let screen = self.terminal(
                "com.superlogical.terminal.format",
                json!({"format":"vt","extra_cursor":true,"extra_modes":true,"extra_style":true,
                "extra_scrolling_region":true,"extra_kitty_keyboard":true,"extra_charsets":true,
                "max_bytes":PART}),
            )?;
            let (place, next, exact) = if marked && self.colours(&theme) {
                let pair = |raw: &Raw| {
                    let mut themes = raw.messages[seen..]
                        .iter()
                        .filter(|m| m.2["type"] == "theme");
                    let a = themes.find(|m| rows(&m.2["palette"]).iter().any(|c| c == MARK))?;
                    Some((a.0, a.1, themes.next()?.0))
                };
                collect(&mut ws, &mut raw, until, |raw| pair(raw).is_some())?;
                let (start, from, to) = pair(&raw).unwrap();
                seen = raw.messages.iter().position(|m| m.0 == to).unwrap() + 1;
                (start, from, from == to)
            } else {
                // Somebody else decides its colours. A terminal that is held and silent will do.
                quiet(&mut ws, &mut raw)?;
                let silent = before == raw.bytes.len();
                (before, before, frozen.is_some() && silent)
            };
            if !exact && round < 8 {
                frozen = frozen.or_else(|| {
                    let terminal = self.kept.as_ref().unwrap().terminal();
                    terminal.and_then(keep::Freeze::new)
                });
                continue;
            }
            drop(frozen);
            let first = raw.first("resize").map_or(0, |m| m.0);
            let about = vt::rows(&raw.bytes[..first]).filter(|_| raw.silent(place));
            let content = self.whole(&screen)?;
            self.out.painted = true;
            if let Some(hold) = hold {
                self.leave(hold)?;
            }
            self.out.filter = Some(Default::default());
            self.out.finish()?;
            self.out.write(CLEAN)?;
            self.forget()?;
            if let Ok(title) = title {
                let title = title["title"].as_str().unwrap_or("");
                if !title.is_empty() && !title.contains(char::is_control) {
                    self.out.write(format!("\x1b]2;{title}\x1b\\").as_bytes())?;
                }
            }
            let modes = &content.as_bytes()[..content.len().min(512)];
            self.blind = ["\x1b[?1049h", "\x1b[?1047h", "\x1b[?47h"]
                .iter()
                .any(|m| memchr::memmem::find(modes, m.as_bytes()).is_some());
            let marks = about.and_then(|rows| vt::marked(&content, &rows));
            self.out
                .program(marks.as_ref().unwrap_or(&content).as_bytes())?;
            self.stream = output::Stream::at(welcome.nonce, next as u64);
            self.welcome = Some(welcome);
            self.data = Some(ws);
            let exit = self.stream.feed(&raw.bytes[next..], &mut self.out)?;
            return Ok(exit.or(process.get("last_exit").filter(|v| !v.is_null()).cloned()));
        }
        unreachable!()
    }
    fn colours(&mut self, theme: &Value) -> bool {
        self.terminal("com.superlogical.terminal.set_theme", theme.clone())
            .is_ok()
    }
    /// All of a formatted screen.
    fn whole(&mut self, screen: &Value) -> Result<String> {
        let content = screen["content"].as_str();
        let mut all = content
            .ok_or(Error::Protocol("invalid terminal format"))?
            .to_owned();
        let Some(id) = screen.get("id").filter(|_| screen["eof"] != true) else {
            return Ok(all);
        };
        loop {
            let args = json!({"id":id,"offset":all.len(),"max_bytes":PART});
            let blob = self.terminal("com.superlogical.terminal.blob_read", args)?;
            let part = blob["data"]
                .as_str()
                .ok_or(Error::Protocol("invalid terminal part"))?;
            all.push_str(part);
            if blob["eof"] == true {
                return Ok(all);
            }
            if part.is_empty() {
                return Err(Error::Protocol(
                    "Rex terminal format returned an empty part",
                ));
            }
        }
    }
    fn fresh(&mut self, hold: Option<&mut Hold>) -> Result<Option<Value>> {
        if self.kept.is_some() {
            return self.picture(hold);
        }
        let mut args = self.target.clone();
        args["data_ref_id"] = json!("terminal");
        args["subprotocol"] = json!(DATA);
        let res = self.call("data.connect", args)?;
        let hello = ticket(&res)?;
        let process = self.terminal("com.superlogical.terminal.process", json!({}))?;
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
        let content = self.whole(&screen)?;
        self.out.write(content.as_bytes())?;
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
        let deadline = since + self.welcome.as_ref().map_or(Duration::ZERO, |w| w.keep);
        if let Some(view) = &mut self.kept {
            view.look();
        }
        let mut hold = Hold::new(&self.endpoint, self.keys.paste, self.out.painted);
        let result = loop {
            if self.kept.is_some() {
                HURRY.set(Some(Instant::now() + hold.patience()));
            }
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
        HURRY.set(None);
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
        if let Some(filter) = &mut self.out.filter {
            self.keys.copies += std::mem::take(&mut filter.copies);
        }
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
        self.connect(Some(query), None)?;
        let exit = self.fresh(None)?;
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
                if std::mem::take(&mut filter.left) && std::mem::take(&mut self.blind) {
                    exit = self.picture(None)?; // the screen under the program, which Rex could not tell us before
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
                    self.control = None;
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
                    off = self.kept.is_some() && self.out.painted && Instant::now() < young;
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
                Ok(false) if off => self.picture(None).map(|over| {
                    exit = over;
                    false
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
        Ok(exit)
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
