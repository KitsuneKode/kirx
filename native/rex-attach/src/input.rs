//! Bracketed paste, doubled detach, and terminal replies split across reads.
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

#[derive(Default)]
pub struct Input {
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
            let markers = if self.paste { &[END][..] } else { MARKERS };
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
    pub fn feed(&mut self, bytes: &[u8], owned: bool) -> (String, bool, bool) {
        let now = Instant::now();
        let detach = self.keys(bytes, now, false);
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
