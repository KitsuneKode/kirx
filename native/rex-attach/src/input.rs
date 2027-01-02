//! Bracketed paste, doubled detach, and terminal replies split across reads.
use memchr::memmem::find;
use regex_lite::Regex;
use std::{
    sync::OnceLock,
    time::{Duration, Instant},
};

pub const START: &[u8] = b"\x1b[200~";
pub const END: &[u8] = b"\x1b[201~";
const MARKERS: &[&[u8]] = &[START, END, b"\x1c", b"\x1b[92;5u", b"\x1b[92;5:1u"];

/// What a terminal sends by itself. The same grammar as kittymux_rexattach.
fn replies() -> &'static Regex {
    static REPLIES: OnceLock<Regex> = OnceLock::new();
    REPLIES.get_or_init(||Regex::new(r"\x1b(?:\[(?:[IO]|\d+;\d+R|[?>=][\d;:]*[cRnu]|\??[\d;]*\$y|[\d;]+[nt])|[\]P_][^\x07\x1b]*(?:\x07|\x1b\\))").unwrap())
}
/// Is there a key, a paste or a click in this input, or only the terminal's own answers?
pub fn from_a_person(text: &str) -> bool {
    !replies().replace_all(text, "").is_empty()
}

/// Asks kitty for the colours the server needs to answer for it. The answer never reaches the program.
pub const COLORS: &str = "\x1b]21;foreground=?;background=?;cursor=?;0=?;1=?;2=?;3=?;4=?;5=?;6=?;7=?;8=?;9=?;10=?;11=?;12=?;13=?;14=?;15=?\x1b\\";

/// Rex's theme from kitty's answer to COLORS, or nothing when it is the answer to somebody else's question.
fn theme(answer: &str) -> Option<serde_json::Value> {
    let body = answer
        .strip_prefix("\x1b]21;")?
        .trim_end_matches(['\x07', '\x1b', '\\']);
    let mut theme = serde_json::json!({});
    let mut palette = Vec::new();
    for (name, value) in body.split(';').filter_map(|p| p.split_once('=')) {
        let Some(hex) = value.strip_prefix("rgb:").map(|v| v.replace('/', "")) else {
            continue; // the cursor may have no colour of its own
        };
        if hex.len() != 6 || !hex.bytes().all(|b| b.is_ascii_hexdigit()) {
            return None;
        }
        match name {
            "foreground" | "background" | "cursor" => theme[name] = format!("#{hex}").into(),
            _ => palette.push(format!("{}=#{hex}", name.parse::<u8>().ok()?)),
        }
    }
    if palette.len() != 16 || theme["background"].is_null() {
        return None;
    }
    theme["palette"] = palette.into();
    Some(theme)
}

#[derive(Default)]
pub struct Input {
    /// Ctrl+backslash is the program's own, as in an ordinary tab, and no byte waits.
    pub plain: bool,
    /// Kitty's colours, once it has said them.
    pub theme: Option<serde_json::Value>,
    /// How long its answer to COLORS is waited for.
    pub asked: Option<Instant>,
    /// Clipboard writes of the program that Rex has confirmed already, and kitty will too.
    pub copies: u32,
    paste: bool,
    discard: bool,
    tail: Vec<u8>,
    passed: usize, // prefix already sent as an Escape key, or refused offline
    pub cut: bool, // part of a paste was discarded, and nobody has been told
    utf: Vec<u8>,
    pending: Vec<u8>,
    flush: Option<Instant>,
    detach: Option<Instant>,
    answer: Option<Instant>,
    held: String,
    pub unsent: Option<String>,
}

impl Input {
    pub fn deadline(&self) -> Option<Instant> {
        [self.flush, self.detach, self.answer]
            .into_iter()
            .flatten()
            .min()
    }
    fn release(&mut self) {
        self.utf.append(&mut self.pending);
        self.detach = None;
    }
    pub fn forget_keys(&mut self) {
        self.pending.clear();
        self.detach = None;
        self.utf.clear();
        self.answer = None;
        self.held.clear();
    }
    pub fn interrupt(&mut self) {
        self.forget_keys();
        self.flush = None;
        self.discard = self.paste || !self.tail.is_empty();
        self.passed = self.tail.len();
        self.cut |= self.paste || self.tail.len() > 1; // one byte of it is the Escape key
    }
    pub fn sending_paste(&self) -> bool {
        self.paste && !self.discard
    }
    fn keys(&mut self, bytes: &[u8], now: Instant, offline: bool) -> bool {
        if self.detach.is_some_and(|t| now >= t) {
            self.release()
        }
        if bytes.is_empty() && self.flush.is_some_and(|t| now >= t) {
            // Release Escape once, but keep matching the prefix.
            self.release();
            self.utf.extend(&self.tail[self.passed..]);
            self.passed = self.tail.len();
            self.flush = None;
        }
        self.tail.extend_from_slice(bytes);
        let mut pos = 0;
        while pos < self.tail.len() {
            if self.paste {
                let stop =
                    memchr::memchr(27, &self.tail[pos..]).map_or(self.tail.len(), |i| pos + i);
                if !self.discard {
                    self.utf.extend(&self.tail[pos..stop]);
                }
                pos = stop;
                if pos == self.tail.len() {
                    break;
                }
            }
            let markers = match (self.paste, self.plain) {
                (true, _) => &[END][..],
                (_, true) => &[START][..],
                _ => MARKERS,
            };
            let rest = &self.tail[pos..];
            let marker = markers.iter().copied().find(|m| rest.starts_with(m));
            if marker.is_none() && markers.iter().any(|m| m.starts_with(rest)) {
                break;
            }
            let next = pos + marker.map_or(1, |m| m.len());
            match marker {
                Some(m) if m != START && m != END => {
                    if self.detach.is_some() {
                        return true;
                    }
                    self.pending.extend(m);
                    self.detach = Some(now + Duration::from_millis(750));
                }
                _ => {
                    self.release();
                    if marker == Some(START) {
                        self.paste = true;
                        self.discard |= offline;
                        self.cut |= self.discard;
                    }
                    if !self.discard && (marker != Some(END) || self.paste) && self.passed < next {
                        self.utf.extend(&self.tail[pos.max(self.passed)..next]);
                    }
                    if marker == Some(END) {
                        self.paste = false;
                    }
                }
            }
            pos = next;
            if !self.paste {
                self.discard = false;
            }
        }
        self.tail.drain(..pos);
        self.passed = self.passed.saturating_sub(pos);
        if self.tail.is_empty() || self.paste {
            self.flush = None;
        } else if offline {
            self.discard = true;
            self.cut |= self.tail.len() > 1;
            self.passed = self.tail.len();
        } else if self.plain && !self.discard {
            self.utf.extend(&self.tail[self.passed..]);
            self.passed = self.tail.len();
        } else if !self.discard && !bytes.is_empty() {
            self.flush = Some(now + Duration::from_millis(50));
        }
        false
    }
    pub fn offline(&mut self, bytes: &[u8]) -> Result<Vec<u8>, crate::Error> {
        if self.keys(bytes, Instant::now(), true) {
            return Err(crate::Error::Detach);
        }
        Ok(std::mem::take(&mut self.utf))
    }
    fn waits_for(&self, colours: bool) -> bool {
        match colours {
            true => self.asked.is_some(),
            false => self.copies > 0,
        }
    }
    /// An ordinary tab's input: every byte as it is, at once. Only kitty's answer to what we asked, and its word on a copy
    /// that Rex has confirmed, are ours. Rex takes text only, so a byte that is none becomes U+FFFD.
    fn every(&mut self, late: bool) -> String {
        self.flush = None;
        self.asked = self.asked.filter(|t| Instant::now() < *t);
        let mut open = 0; // the end of it, which may be the start of an answer
        for (head, colours) in [("\x1b]21;", true), ("\x1b]5522;", false)] {
            let mut from = 0;
            while self.waits_for(colours) {
                let Some(at) = find(&self.utf[from..], head.as_bytes()).map(|n| from + n) else {
                    let mut n = (1..head.len()).rev();
                    let part = n.find(|n| self.utf.ends_with(&head.as_bytes()[..*n]));
                    open = open.max(part.unwrap_or(0));
                    break;
                };
                let body = at + head.len();
                let end = memchr::memchr2(7, 27, &self.utf[body..]).map(|n| body + n);
                let Some(end) = end.filter(|n| self.utf[*n] == 7 || n + 1 < self.utf.len()) else {
                    open = open.max(self.utf.len() - at);
                    break;
                };
                let end = end + if self.utf[end] == 7 { 1 } else { 2 };
                let answer = String::from_utf8_lossy(&self.utf[at..end]).into_owned();
                let ours = if colours {
                    self.theme = theme(&answer).or(self.theme.take());
                    theme(&answer).is_some() && self.asked.take().is_some()
                } else {
                    answer.contains("type=write")
                };
                from = end;
                if ours {
                    self.copies -= u32::from(!colours);
                    self.utf.drain(at..end);
                    from = at;
                }
            }
        }
        let mut whole = self.utf.len() - if late { 0 } else { open };
        let mut from = 0;
        while let Err(e) = std::str::from_utf8(&self.utf[from..whole]) {
            from += e.valid_up_to();
            match e.error_len() {
                Some(n) => from += n,
                None => whole = from, // the rest of a character comes when it comes
            }
        }
        let text = String::from_utf8_lossy(&self.utf[..whole]).into_owned();
        self.utf.drain(..whole);
        if open > 0 && !late {
            self.flush = Some(Instant::now() + Duration::from_millis(50));
        }
        text
    }
    pub fn feed(&mut self, bytes: &[u8], owned: bool) -> (String, bool, bool) {
        let now = Instant::now();
        let detach = self.keys(bytes, now, false);
        if self.plain {
            let text = self.every(bytes.is_empty());
            let take = !owned && from_a_person(&text);
            return (text, take, false);
        }
        let mut text = std::mem::take(&mut self.held);
        let mut rest = self.utf.as_slice();
        while !rest.is_empty() {
            match std::str::from_utf8(rest) {
                Ok(s) => {
                    text.push_str(s);
                    rest = &[];
                }
                Err(e) => {
                    text.push_str(std::str::from_utf8(&rest[..e.valid_up_to()]).unwrap());
                    rest = &rest[e.valid_up_to()..];
                    let Some(n) = e.error_len() else { break };
                    text.push('\u{fffd}');
                    rest = &rest[n..];
                }
            }
        }
        self.utf.drain(..self.utf.len() - rest.len());
        let prior = self.answer.take();
        if owned || text.is_empty() {
            return (text, false, detach);
        }
        // Never take size for focus or a query response.
        static PART: OnceLock<Regex> = OnceLock::new();
        let part = PART.get_or_init(|| {
            Regex::new(r"^\x1b(?:\[[?>=]?[\d;:]*\$?|[\]P_][^\x07\x1b]*\x1b?)?$").unwrap()
        });
        let rest = replies().replace_all(&text, "");
        if rest.is_empty() {
            return (text, false, detach);
        }
        if !detach
            && text.len() <= 65536
            && text.ends_with(rest.as_ref())
            && part.is_match(&rest)
            && prior.map_or(!bytes.is_empty(), |t| t > now)
        {
            self.answer = Some(prior.unwrap_or(now + Duration::from_millis(100)));
            self.held = text.split_off(text.len() - rest.len());
            return (text, false, false);
        }
        (text, true, detach)
    }
}

#[test]
fn answers_at_every_split() {
    for reply in [
        "\x1b[I",
        "\x1b[O",
        "\x1b[12;40R",
        "\x1b[?62;c",
        "\x1b[>1;4000;50c",
        "\x1b[?2026;2$y",
        "\x1b[0n",
        "\x1b[?1u",
        "\x1b]11;rgb:0d0d/1111/1717\x1b\\",
        "\x1bP1+r544e=78\x1b\\",
        "\x1b[8;40;160t",
    ] {
        for i in 1..reply.len() {
            let mut input = Input::default();
            let (a, take, _) = input.feed(&reply.as_bytes()[..i], false);
            assert!(!take);
            let (b, take, _) = input.feed(&reply.as_bytes()[i..], false);
            assert!(!take);
            assert_eq!(a + &b, reply);
            assert_eq!(input.deadline(), None);
            assert!(input.feed(b"a", false).1);
        }
    }
}

#[test]
fn paste_at_every_split() {
    let paste = [START, &[b'x'; 4096], b"\x11\x1c\x1ctail\r", END].concat();
    for row in include_str!("../../../tests/rex_paste_cases.txt")
        .lines()
        .filter(|s| !s.starts_with('#'))
    {
        let fields: Vec<_> = row.split_whitespace().collect();
        let [left, change, right, expect] = fields[..] else {
            panic!("{row}")
        };
        for i in 0..=paste.len() {
            let mut keys = Input::default();
            let now = Instant::now();
            assert!(!keys.keys(&paste[..i], now, left == "down"));
            if change == "timer" {
                assert!(!keys.keys(&[], now + Duration::from_secs(1), false));
            }
            let mut sent = std::mem::take(&mut keys.utf);
            if matches!(change, "gap" | "drop") {
                keys.interrupt();
            }
            assert!(!keys.keys(&paste[i..], now + Duration::from_secs(10), right == "down"));
            sent.append(&mut keys.utf);
            let want = if i == 0 || i == paste.len() {
                if (if i == 0 { right } else { left }) == "live" {
                    &paste[..]
                } else {
                    &[]
                }
            } else if expect == "prefix" && i >= START.len() {
                &paste[..i.min(paste.len() - END.len())]
            } else if expect == "whole" {
                &paste[..]
            } else {
                &[]
            };
            assert!(sent == want, "{row} at {i}");
            assert_eq!(keys.feed(b"z", true), ("z".into(), false, false));
        }
    }
}

#[test]
fn escape_before_a_drop_is_no_cut_paste() {
    for offline in [false, true] {
        let mut keys = Input::default();
        keys.keys(b"\x1b", Instant::now(), offline);
        keys.interrupt();
        assert!(!keys.cut);
        keys.keys(b"[200~rm", Instant::now(), false); // it was the start of a paste after all
        assert!(keys.cut);
    }
}

#[test]
fn an_ordinary_tab_sends_every_byte() {
    let mut input = Input {
        plain: true,
        ..Input::default()
    };
    // Nothing waits, and nothing that looks like an answer is taken away.
    for text in [
        "a",
        "\x1b",
        "\x1c",
        "\x1b[A",
        "\x1bOP",
        "\x1b[97;5u",
        "\x1b[<0;3;4M",
        "\x1b[I",
        "é",
        "\x1b[",
        "\x1b]",
        "\x1b[1;5R!",
        "\x1b[12;40R",
        "\x1b[?62;52;c",
        "\x1b]11;rgb:0d0d/1111/1717\x1b\\",
        "\x1bP text \x07!",
        "\x1b_Gi=31;OK\x1b\\",
        "\x1b]99;i=1:p=?;a=focus\x1b\\",
        "\x1b]5522;type=write:status=DONE\x1b\\",
        "\0",
    ] {
        assert_eq!(input.feed(text.as_bytes(), true).0, text);
        assert_eq!(input.deadline(), None, "{text:?}");
    }
    let (a, b) = "é".as_bytes().split_at(1);
    assert_eq!(input.feed(a, true).0, "");
    assert_eq!(
        (input.deadline(), input.feed(b"", true).0),
        (None, "".into())
    );
    assert_eq!(input.feed(b, true).0, "é");
    assert_eq!(input.feed(b"a\xffb", true).0, "a\u{fffd}b");
    // Our own question is answered to us, once.
    let mut answer = "\x1b]21;foreground=rgb:dd/dd/dd;background=rgb:00/01/02;cursor=".to_string();
    for i in 0..16 {
        answer += &format!(";{i}=rgb:0{i:x}/00/00");
    }
    answer += "\x1b\\";
    for cut in 1..answer.len() {
        input.asked = Some(Instant::now() + Duration::from_secs(9));
        let a = input
            .feed(format!("x{}", &answer[..cut]).as_bytes(), true)
            .0;
        let b = input
            .feed(format!("{}y", &answer[cut..]).as_bytes(), true)
            .0;
        assert_eq!(a + &b, "xy", "cut at {cut}");
        assert_eq!(input.theme.take().unwrap()["background"], "#000102");
    }
    assert_eq!(input.feed(answer.as_bytes(), true).0, answer);
    input.copies = 1;
    let done = "\x1b]5522;type=write:status=DONE\x1b\\";
    assert_eq!(
        input.feed(format!("a{done}b{done}").as_bytes(), true).0,
        format!("ab{done}")
    );
    // All that came in one piece, and not the one that came first only.
    input.copies = 2;
    input.asked = Some(Instant::now() + Duration::from_secs(9));
    let all = format!("a{done}b{answer}c{done}d");
    assert_eq!(input.feed(all.as_bytes(), true).0, "abcd");
    assert!(input.copies == 0 && input.theme.take().is_some());
    // The end of an answer that is not ours hides none that is, and Escape alone is sent when nothing follows it.
    input.copies = 1;
    let other = "\x1b]5522;type=read:status=DONE\x1b\\";
    let both = format!("{other}{}", &done[..9]);
    assert_eq!(input.feed(both.as_bytes(), true).0, other);
    assert_eq!(input.feed(done[9..].as_bytes(), true).0, "");
    input.copies = 1;
    assert_eq!(input.feed(b"\x1b", true).0, "");
    assert!(input.deadline().is_some());
    assert_eq!(input.feed(b"", true).0, "\x1b");
    // A byte that is no text costs itself only, not the character that is cut off after it.
    input.copies = 0;
    assert_eq!(input.feed(b"\xff\xc3", true).0, "\u{fffd}");
    assert_eq!(input.feed(b"\xa9", true).0, "é");
    input.copies = 1;
    assert_eq!(input.feed(b"\x1b]552", true).0, "");
    assert!(input.deadline().is_some());
    assert_eq!(input.feed(b"", true).0, "\x1b]552");
}

/// A kept tab sends the start of a paste at once, and still drops what comes after a break: the rest would be typed as commands.
#[test]
fn an_ordinary_tab_never_sends_half_a_paste_as_keys() {
    let paste = [START, b"one\rtwo\r", END].concat();
    for broken in [false, true] {
        for i in 1..paste.len() {
            let mut input = Input {
                plain: true,
                ..Input::default()
            };
            let mut sent = input.feed(&paste[..i], true).0;
            assert_eq!(input.deadline(), None);
            assert_eq!(input.sending_paste(), i >= START.len());
            if broken {
                input.interrupt();
                assert_eq!(input.cut, i > 1); // one byte is an Escape key, and no paste
            }
            sent += &input.feed(&paste[i..], true).0;
            let body = i.min(paste.len() - END.len());
            let want = if broken { &paste[..body] } else { &paste[..] };
            assert_eq!(sent.as_bytes(), want, "broken: {broken}, at {i}");
            assert_eq!(input.feed(b"z", true).0, "z");
        }
    }
}
