//! The screen of a kept program, taken at one exact place in its stream.
use crate::{
    control::rows, deadline, first_part, keep, output, vt, wire::Ws, Client, Error, Result,
};
use serde_json::{json, Value};
use std::{
    io,
    time::{Duration, Instant},
};

/// As much of a picture as Rex puts into one answer.
const PART: u32 = 900_000;
/// A colour nobody uses, by a shade: the mark in a stream that says where a picture was taken.
const MARK: &str = "254=#e4e4e3";
/// A screen as a new pane has it.
const CLEAN: &[u8] =
    b"\x1b[?1049l\x1b[!p\x1b[?1000;1002;1003;1004;1006;2004l\x1b[=0u\x1b[0m\x1b[2J\x1b[H";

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
    /// What came from a stream, until there is enough of it.
    fn collect(
        &mut self,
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
            self.readable(ws.fd(), until)?;
            ws.read()?;
        }
    }
    /// Everything that is on its way.
    fn quiet(&mut self, ws: &mut Ws, raw: &mut Raw) -> Result<()> {
        let until = deadline();
        loop {
            let was = raw.bytes.len();
            let pause = Instant::now() + Duration::from_millis(15);
            match self.collect(ws, raw, pause.min(until), |raw| raw.bytes.len() > was) {
                Ok(()) if Instant::now() < until => (),
                Ok(()) | Err(Error::Io(io::ErrorKind::TimedOut)) => return Ok(()),
                Err(err) => return Err(err),
            }
        }
    }
    /// What a program that runs has on its screen, and its history, painted as it was at one place in its stream. The stream
    /// goes on from exactly that place. Rex does not say where a picture belongs, so it is taken between two marks: a change
    /// of colours leaves one in the stream, and a program does not notice. With nothing between them, the picture belongs there.
    pub fn picture(&mut self) -> Result<Option<Value>> {
        let process = match self.terminal("com.superlogical.terminal.process", json!({})) {
            Err(err @ Error::Declined(..)) => {
                return self.ended_as(&Value::Null).map(Some).ok_or(err); // its terminal went with it
            }
            process => process?,
        };
        if !self.kept.as_ref().unwrap().shows(&process) {
            return self.ended_as(&process).map(Some).ok_or(Error::Gone);
        }
        self.kept.as_mut().unwrap().write()?;
        if let Some(mut old) = self.data.take() {
            old.close();
        }
        let until = deadline();
        let (mut ws, welcome) = loop {
            match self.stream() {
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
        let next = match self.taken(&mut ws, &mut raw, until) {
            Ok(next) => next,
            // It ended in the middle of this, and its terminal went with it.
            Err(err) => {
                let _ = self.quiet(&mut ws, &mut raw);
                return raw
                    .first("child_exited")
                    .map(|m| Some(m.2.clone()))
                    .ok_or(err);
            }
        };
        self.stream = output::Stream::at(welcome.nonce, next as u64);
        self.welcome = Some(welcome);
        self.data = Some(ws);
        let exit = self.stream.feed(&raw.bytes[next..], &mut self.out)?;
        Ok(exit.or(process.get("last_exit").filter(|v| !v.is_null()).cloned()))
    }
    /// The picture itself. Where the stream goes on.
    fn taken(&mut self, ws: &mut Ws, raw: &mut Raw, until: Instant) -> Result<usize> {
        // The picture has no title in it, and the program will not send it again.
        let title = self.terminal("com.superlogical.terminal.title", json!({}));
        self.collect(ws, raw, until, |raw| raw.first("resize").is_some())?;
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
                self.quiet(ws, raw)?;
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
                self.collect(ws, raw, until, |raw| pair(raw).is_some())?;
                let (start, from, to) = pair(raw).unwrap();
                seen = raw.messages.iter().position(|m| m.0 == to).unwrap() + 1;
                (start, from, from == to)
            } else {
                // Somebody else decides its colours. A terminal that is held and silent will do.
                self.quiet(ws, raw)?;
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
            let mut content = first_part(&screen)?.to_owned();
            self.rest(&screen, PART, |_, part| {
                content.push_str(part);
                Ok(())
            })?;
            self.out.painted = true;
            self.return_to()?;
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
            return Ok(next);
        }
        unreachable!()
    }
    /// How our program ended, when it only just did: the stream we have tells it, or Rex does. Nothing when Rex itself started again,
    /// with another program in its place.
    fn ended_as(&mut self, process: &Value) -> Option<Value> {
        let pid = process["child"]["pid"].as_u64();
        if pid.is_some_and(|pid| !self.kept.as_ref().unwrap().is(pid)) {
            return None;
        }
        let until = Instant::now() + Duration::from_millis(300);
        while self.data.is_some() {
            match self.output() {
                Ok(Some(exit)) => return Some(exit),
                Ok(None) => (),
                Err(_) => break,
            }
            let fd = self.data.as_ref()?.fd();
            if self.readable(fd, until).is_err() || self.data.as_mut()?.read().is_err() {
                break;
            }
        }
        process.get("last_exit").filter(|v| !v.is_null()).cloned()
    }
    fn colours(&mut self, theme: &Value) -> bool {
        self.terminal("com.superlogical.terminal.set_theme", theme.clone())
            .is_ok()
    }
}
