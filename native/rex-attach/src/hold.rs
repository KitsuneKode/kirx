//! A lost connection keeps its pane: the last screen, dimmed, one quiet line, and growing pauses between tries.
//! Keys typed meanwhile are refused in plain sight, never kept for later. kittymux_rexhold.py says the same words.
use crate::{
    input,
    keep::PATIENCE,
    link::{self, Found},
    output::Output,
    tty,
    wire::{Endpoint, Ws},
    Error, Result, Revision, TIMEOUT,
};
use regex_lite::Regex;
use std::{
    fs::File,
    io,
    os::{
        fd::{AsRawFd, RawFd},
        unix::net::UnixStream,
    },
    sync::{mpsc, OnceLock},
    thread,
    time::{Duration, Instant},
};

const QUIET: Duration = Duration::from_secs(1); // a shorter gap is never mentioned, unless keys were on their way
const READ: Duration = Duration::from_secs(2); // then the line stays at least this long
const DOUBT: &str = "Your last keys may not have arrived.";
const PAUSES: [u64; 9] = [250, 500, 1000, 2000, 4000, 8000, 15000, 30000, 60000];
const LOCAL: usize = 7; // a socket on this computer costs nothing to try: every 15 s
const SLOW: usize = 8; // a server that answers and says no is not asked every second
const LOST: &str = "Connection lost.";
const CONNECTING: &str = "Connecting…";
const ENTER: &[u8] = b"\x1b[?2026l\x1b[>0u\x1b[?25;6;7;1004l\x1b[r\x1b[?1000;1006;2004h";
const LEAVE: &[u8] = b"\r\x1b[0m\x1b[2K\x1b[<u\x1b[?1000;1006;2004l\x1b[?7;25h";

#[derive(Debug, Copy, Clone, PartialEq)]
enum Action {
    Retry,
    Pause,
    Close,
}
type Spot = (usize, usize, Action);

/// The state name of kittymux_rexlink, and one sentence, for a failed try.
fn reason(err: &Error) -> (String, String) {
    let (state, why) = match err {
        Error::Link(found) => (found.state.as_str(), found.why.as_str()),
        Error::Io(io::ErrorKind::ConnectionRefused | io::ErrorKind::NotFound) => {
            ("refused", "The Rex server is not running.")
        }
        Error::Io(
            io::ErrorKind::StorageFull | io::ErrorKind::QuotaExceeded | io::ErrorKind::FileTooLarge,
        ) => ("lost", "The runtime folder is full."),
        Error::Closed(1013) => ("lost", CONNECTING), // in the middle of a character: no picture yet
        Error::Io(_) | Error::Closed(_) => ("lost", LOST),
        Error::Revision(Revision::Newer) => ("refused", "Rex there is newer. Update kirX."),
        Error::Revision(Revision::Older) => ("refused", "Rex there is too old. Update it."),
        Error::Revision(Revision::Unknown) => ("refused", "Update kirX and Rex."),
        _ => ("refused", "The server did not accept kirX."),
    };
    (state.into(), why.into())
}

/// The line for this width, and the columns of its actions. Every letter is one column wide.
#[allow(clippy::too_many_arguments)]
fn notice(
    why: &str,
    step: &str,
    typed: bool,
    paused: bool,
    cols: usize,
    ask: &str,
    doubt: bool,
    cut: bool,
) -> (String, Vec<Spot>) {
    let mut left = why.to_owned();
    for part in [
        if cut { "Paste cut." } else { "" },
        if doubt { DOUBT } else { "" },
        if typed { "Typing is not sent." } else { "" },
        step,
    ] {
        if !part.is_empty() {
            left.push(' ');
            left.push_str(part);
        }
    }
    let middle = format!("{why}{}", if typed { " Not sent." } else { "" });
    let (middle, short) = match (cut, doubt, typed) {
        (true, true, _) => ("Paste cut. Check keys.".into(), "Paste cut."),
        (true, _, _) => ("Paste cut.".into(), "Paste cut."),
        (_, true, _) => (DOUBT.into(), "Check keys"),
        (_, _, true) => (middle, "Not sent."),
        _ => (middle, why),
    };
    let full = [
        (Action::Retry, ask, "Enter"),
        (Action::Pause, "Pause", "Ctrl+P"),
        (Action::Close, "Close", "Ctrl+Q"),
    ];
    let actions = |size: u8| -> Vec<(Action, &str, String)> {
        full.iter()
            .filter(|a| !(paused && a.0 == Action::Pause))
            .map(|&(action, name, key)| match size {
                0 => (action, name, key.to_owned()),
                1 => (
                    action,
                    name.split(' ').next().unwrap(),
                    key.replace("Ctrl+", "^"),
                ),
                _ => (action, name.split(' ').next().unwrap(), String::new()),
            })
            .collect()
    };
    let word = |a: &(Action, &str, String)| a.1.len() + usize::from(!a.2.is_empty()) + a.2.len();
    for (text, size, gap) in [
        (left.as_str(), 0, 3),
        (&left, 1, 2),
        (&middle, 1, 2),
        (short, 1, 2),
        (short, 2, 2),
        ("", 2, 2),
    ] {
        if (doubt || cut) && text.is_empty() {
            return (short.chars().take(cols.saturating_sub(1)).collect(), vec![]);
        }
        let row = actions(size);
        let width = row.iter().map(word).sum::<usize>() + gap * (row.len() - 1);
        let long = text.chars().count();
        if long + width + 4 > cols && !text.is_empty() {
            continue;
        }
        if cols <= width {
            break;
        }
        let mut col = cols - width; // one free column on the right, like the one on the left
        let mut line = if text.is_empty() {
            String::new()
        } else {
            format!(" {text}")
        };
        line.push_str(&" ".repeat(col - 1 - line.chars().count()));
        let mut spots = Vec::new();
        for (i, a) in row.iter().enumerate() {
            if i > 0 {
                line.push_str(&" ".repeat(gap));
            }
            if a.2.is_empty() {
                line.push_str(a.1);
            } else {
                // Not dim: on a light theme nobody could read that.
                line.push_str(&format!("\x1b[1m{}\x1b[22m {}", a.1, a.2));
            }
            spots.push((col, col + word(a) - 1, a.0));
            col += word(a) + gap;
        }
        return (line, spots);
    }
    (String::new(), Vec::new())
}

/// One lost connection, from the moment it drops to the moment the pane shows its program again.
pub struct Hold {
    pub shown: bool,
    since: Instant,
    paused: bool,
    typed: bool,
    asked: bool,
    changed: bool,
    local: bool,
    state: String,
    why: String,
    link: Option<String>,
    /// What ssh needs a person for.
    person: Option<Found>,
    /// The person has answered since the last try began.
    met: bool,
    tries: usize,
    /// Was there anything to lose, or does the pane only open?
    opens: bool,
    patience: Duration,
    at: Option<Instant>,
    tried: Instant,
    net: Option<File>,
    mouse: Vec<u8>,
    doubt: bool,
    line: Option<String>,
    spots: Vec<Spot>,
}

impl Hold {
    pub fn new(endpoint: &Endpoint, doubt: bool, painted: bool) -> Self {
        let now = Instant::now();
        let local = matches!(endpoint, Endpoint::Unix(_));
        Self {
            shown: false,
            since: now,
            paused: false,
            typed: false,
            asked: false,
            changed: false,
            local,
            state: "lost".into(),
            why: if painted { LOST } else { CONNECTING }.into(),
            link: match endpoint {
                Endpoint::Link(address, _) => Some(address.clone()),
                _ => None,
            },
            person: None,
            met: false,
            tries: 0,
            opens: !painted,
            patience: PATIENCE,
            at: Some(now),
            tried: now,
            net: if local { None } else { tty::network_events() },
            mouse: vec![],
            doubt,
            line: None,
            spots: Vec::new(),
        }
    }

    fn step(&self) -> String {
        let pause = PAUSES[self.tries.clamp(1, PAUSES.len()) - 1];
        match pause {
            _ if self.paused => "Not trying again.".into(),
            _ if self.asked => "Trying now.".into(),
            _ if self.person.is_some() => match &self.person {
                Some(found) if found.sleeps() => "Its work is paused too.".into(),
                _ => String::new(),
            },
            ..15000 => "Trying again.".into(),
            60000 => "Trying again every minute.".into(),
            _ => format!("Trying again every {} s.", pause / 1000),
        }
    }

    fn draw(&mut self, out: &mut Output, resized: bool) -> Result<()> {
        let size = tty::size()?;
        let (line, spots) = notice(
            &self.why,
            &self.step(),
            self.typed,
            self.paused || self.person.is_some(),
            size.columns as usize,
            match &self.person {
                Some(found) if !found.act.is_empty() => &found.act,
                _ => "Retry now",
            },
            self.doubt,
            out.tty.keys.cut,
        );
        self.spots = spots;
        if resized || self.line.as_ref() != Some(&line) {
            // kitty kept the cursor on our line, wherever the new size put it.
            let place = if resized {
                format!("\r\x1b[J\x1b[{};1H", size.rows)
            } else {
                String::new()
            };
            out.write(format!("{place}\x1b[0m\r\x1b[2K{line}\r").as_bytes())?;
            self.line = Some(line);
        }
        Ok(())
    }

    pub fn show(&mut self, out: &mut Output) -> Result<()> {
        if !self.shown {
            self.shown = true;
            self.line = None;
            let size = tty::size()?;
            let (cols, rows) = (size.columns, size.rows);
            out.finish()?;
            out.write(
                format!(
                    "\x1b[2*x\x1b[1;1;{rows};{cols};2$r\x1b[*x{}\x1b[{rows};1H",
                    std::str::from_utf8(ENTER).unwrap()
                )
                .as_bytes(),
            )?;
        }
        self.draw(out, false)?;
        out.link(if self.paused { "paused" } else { &self.state })
    }

    /// The program is about to be painted again, or the pane closes. True if our line was on the screen.
    pub fn leave(&mut self, out: &mut Output) -> Result<bool> {
        out.tty.keys.forget_keys();
        if !self.shown {
            return Ok(false);
        }
        self.shown = false;
        out.tty.keys.cut = false;
        out.write(LEAVE)?;
        out.link("")?;
        Ok(true)
    }

    pub fn drain(&mut self, out: &mut Output) -> Result<()> {
        // Typed at a dead screen: it must not reach the live one.
        let mut buf = [0; 4096];
        while out.tty.ready([-1; 3], Some(Instant::now()))?[0] {
            match tty::read_keys(&mut buf) {
                0 => return Err(Error::Detach),
                n => self.keys(out, &buf[..n])?,
            }
            if self.paused {
                return Err(Error::Io(io::ErrorKind::Interrupted));
            }
        }
        Ok(())
    }

    fn keys(&mut self, out: &mut Output, bytes: &[u8]) -> Result<()> {
        static MOUSE: OnceLock<Regex> = OnceLock::new();
        static PART: OnceLock<Regex> = OnceLock::new();
        let mut data = std::mem::take(&mut self.mouse);
        data.extend(out.tty.keys.offline(bytes)?);
        if out.tty.keys.cut {
            self.show(out)?;
        }
        let data = String::from_utf8_lossy(&data);
        let part = PART.get_or_init(|| Regex::new(r"\x1b\[<[\d;]*$").unwrap());
        let (data, tail) = data.split_at(part.find(&data).map_or(data.len(), |m| m.start()));
        self.mouse = tail.into();
        let mouse = MOUSE.get_or_init(|| Regex::new(r"\x1b\[<(\d+);(\d+);(\d+)([Mm])").unwrap());
        let row = tty::size()?.rows as usize;
        for c in mouse.captures_iter(data) {
            let n = |i: usize| c[i].parse::<usize>().ok();
            let (Some(0), Some(x), Some(y), "M") = (n(1), n(2), n(3), &c[4]) else {
                continue;
            };
            let spot = self.spots.iter().find(|s| s.0 <= x && x <= s.1);
            if let Some(&(_, _, action)) = spot.filter(|_| self.shown && y == row) {
                self.act(out, action)?;
            }
        }
        let data = mouse.replace_all(data, "");
        let action = match &*data {
            "\r" | "\n" => Some(Action::Retry),
            "\x10" => Some(Action::Pause),
            "\x11" => Some(Action::Close),
            _ => None,
        };
        if let Some(action) = action.filter(|a| self.shown || *a != Action::Retry) {
            return self.act(out, action);
        }
        if !input::from_a_person(&data) {
            return Ok(());
        }
        self.typed = true;
        self.show(out)
    }

    fn act(&mut self, out: &mut Output, action: Action) -> Result<()> {
        match action {
            Action::Close => return Err(Error::Detach),
            Action::Pause if self.person.is_some() => return Ok(()),
            Action::Pause if !self.paused => {
                self.paused = true;
                self.asked = false;
                self.at = None;
            }
            _ => {
                self.paused = false;
                self.asked = true;
                self.at = Some(Instant::now());
                self.tries = 0;
            }
        }
        self.typed = false;
        self.show(out)?;
        match (action, &self.person, &self.link) {
            (Action::Retry, Some(_), Some(address)) => self.ask(out, &address.clone()),
            _ => Ok(()),
        }
    }

    /// The person is here and wants it back: let ssh ask them, and wake the machine.
    fn ask(&mut self, out: &mut Output, address: &str) -> Result<()> {
        // A question from ssh gets a clean screen. Ours waits beneath.
        out.write(LEAVE)?;
        out.write(b"\x1b[?1049h\x1b[2J\x1b[H")?;
        let _ = link::open(address, true); // the next try says how it went
        self.met = true;
        out.write(b"\x1b[?1049l")?;
        out.write(ENTER)?;
        self.draw(out, true)
    }

    /// The computer woke, or its network changed: now is a better time than the one we picked.
    fn soon(&mut self) {
        if !self.paused && self.person.is_none() {
            self.changed = true;
            self.tries = self.tries.min(3);
            let soon = (Instant::now() + Duration::from_millis(300))
                .max(self.tried + Duration::from_secs(2));
            self.at = self.at.map(|t| t.min(soon));
        }
    }

    /// Until `done` is readable, or without one until the next try. Keys, resizes and signals work meanwhile.
    pub fn wait(
        &mut self,
        out: &mut Output,
        done: Option<RawFd>,
        deadline: Option<Instant>,
    ) -> Result<()> {
        loop {
            let now = Instant::now();
            let quiet = (!self.shown).then(|| self.since + QUIET);
            if quiet.is_some_and(|t| now >= t) {
                self.show(out)?;
                continue;
            }
            let at = if done.is_none() { self.at } else { None };
            if at.is_some_and(|t| now >= t) {
                return Ok(());
            }
            let fds = [
                done.unwrap_or(-1),
                self.net.as_ref().map_or(-1, |f| f.as_raw_fd()),
                out.tty.clock(),
            ];
            if deadline.is_some_and(|t| now >= t) {
                return Err(Error::Io(io::ErrorKind::TimedOut));
            }
            let first = [at, quiet, deadline].into_iter().flatten().min();
            let [input, ready, net, clock, resize] = out.tty.ready(fds, first)?;
            if resize && self.shown {
                self.draw(out, true)?;
            }
            if clock {
                out.tty.read_clock();
                self.soon();
            }
            if net {
                tty::discard(self.net.as_mut().unwrap());
                self.soon();
            }
            if input {
                let mut buf = [0; 4096];
                match tty::read_keys(&mut buf) {
                    0 => return Err(Error::Detach),
                    n => self.keys(out, &buf[..n])?,
                }
            }
            if deadline.is_some() && self.paused {
                return Err(Error::Io(io::ErrorKind::Interrupted));
            }
            if ready {
                return Ok(());
            }
        }
    }

    /// The server is back. Somebody who just lost keys reads that first.
    pub fn settle(&mut self, out: &mut Output) -> Result<()> {
        if (self.doubt || out.tty.keys.cut) && !self.paused {
            self.at = Some(self.since + READ);
            self.wait(out, None, None)?;
        }
        Ok(())
    }

    /// Connect in a thread: a name lookup or a silent network must not take the keys away.
    pub fn dial(&mut self, out: &mut Output, to: &Endpoint, protocol: &'static str) -> Result<Ws> {
        self.met = false;
        let (ours, theirs) = UnixStream::pair()?;
        let (send, result) = mpsc::channel();
        let target = to.clone();
        thread::Builder::new().spawn(move || {
            let _ = send.send(Ws::open(&target, protocol));
            drop(theirs);
        })?;
        self.wait(out, Some(ours.as_raw_fd()), None)?;
        let result = result
            .recv()
            .unwrap_or(Err(Error::Io(io::ErrorKind::Other)));
        if self.met && result.is_err() {
            return self.dial(out, to, protocol); // this try began before the person signed in
        }
        if self.paused && result.is_ok() {
            return Err(Error::Io(io::ErrorKind::Interrupted));
        }
        result
    }

    /// How long this try may take: the line comes soon, and a slow server gets more each time.
    pub fn patience(&mut self) -> Duration {
        let now = self.patience;
        self.patience = now.saturating_mul(2).min(TIMEOUT);
        now
    }

    /// Say why, and wait for the next try.
    pub fn failed(&mut self, out: &mut Output, err: &Error) -> Result<()> {
        self.plan(err, Instant::now());
        if self.shown {
            self.show(out)?;
        }
        self.wait(out, None, None)
    }
    /// When to try again. A pane may wait here for months: nothing may grow without an end.
    fn plan(&mut self, err: &Error, now: Instant) {
        (self.state, self.why) = reason(err);
        if self.opens && self.why == LOST {
            self.why = CONNECTING.into();
        }
        self.person = match err {
            Error::Link(found) if found.waits() => Some(found.clone()),
            _ => None,
        };
        self.tries += 1;
        if !matches!(err, Error::Io(_) | Error::Closed(_) | Error::Link(_)) {
            self.tries = self.tries.max(SLOW);
        }
        let soon = self.changed || matches!(err, Error::Closed(1013));
        self.tries = self.tries.min(match (soon, self.local) {
            (true, _) => 3,
            (_, true) => LOCAL,
            _ => PAUSES.len(),
        });
        if self.person.is_some() {
            self.tries = PAUSES.len(); // only looks whether another pane brought it back
        }
        self.asked = false;
        self.changed = false;
        self.tried = now;
        if !self.paused {
            // A tenth either way, so that many panes do not knock together.
            let pause = PAUSES[self.tries - 1];
            let part = self.tried.duration_since(self.since).subsec_nanos() as u64 % 200;
            self.at = Some(self.tried + Duration::from_micros(pause * (900 + part)));
        }
    }
}

#[test]
fn it_tries_for_years() {
    let server = Endpoint::Unix("/nowhere".into());
    for err in [
        Error::Closed(1013),
        Error::Io(io::ErrorKind::TimedOut),
        Error::Gone,
    ] {
        let mut hold = Hold::new(&server, false, false);
        let mut now = hold.since;
        for _ in 0..1_000_000 {
            let patience = hold.patience();
            assert!(patience >= PATIENCE && patience <= TIMEOUT);
            now += patience;
            hold.plan(&err, now);
            let wait = hold.at.unwrap() - now;
            assert!(wait >= Duration::from_millis(200) && wait < Duration::from_secs(70));
            now += wait;
        }
        assert!(now - hold.since > Duration::from_secs(50 * 86400));
    }
}

#[test]
fn the_line_fits_every_width() {
    for (paused, doubt) in [(false, false), (false, true), (true, false), (true, true)] {
        for typed in [false, true] {
            for cols in 1..200 {
                let (line, spots) = notice(
                    LOST,
                    "Trying again every 30 s.",
                    typed,
                    paused,
                    cols,
                    "Retry now",
                    doubt,
                    false,
                );
                let plain = line.replace("\x1b[1m", "").replace("\x1b[22m", "");
                assert!(plain.len() < cols || plain.is_empty(), "{cols}: {plain}");
                for (a, b, action) in &spots {
                    let word = &plain[a - 1..*b];
                    assert!(word.starts_with(&format!("{action:?}")), "{cols}: {word}");
                }
                assert!(cols < 33 || spots.len() == if paused { 2 } else { 3 });
            }
        }
    }
}
