//! Bracketed paste, doubled detach, and terminal replies split across reads.
use regex_lite::Regex;
use std::{
    sync::OnceLock,
    time::{Duration, Instant},
};

pub const START: &[u8] = b"\x1b[200~";
pub const END: &[u8] = b"\x1b[201~";
const MARKERS: &[&[u8]] = &[START, b"\x1c", b"\x1b[92;5u", b"\x1b[92;5:1u"];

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
    pub paste: bool,
    pub tail: Vec<u8>,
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
    fn keys(&mut self, bytes: &[u8], now: Instant) -> bool {
        if self.detach.is_some_and(|t| now >= t) {
            self.release()
        }
        if self.flush.is_some_and(|t| now >= t) {
            self.release();
            self.utf.append(&mut self.tail);
        }
        self.tail.extend_from_slice(bytes);
        let mut pos = 0;
        while pos < self.tail.len() {
            let markers = if self.paste { &[END][..] } else { MARKERS };
            let rest = &self.tail[pos..];
            if let Some(&marker) = markers.iter().find(|m| rest.starts_with(m)) {
                pos += marker.len();
                if marker == START || marker == END {
                    self.release();
                    self.utf.extend(marker);
                    self.paste = marker == START;
                } else if self.detach.is_some() {
                    return true;
                } else {
                    self.pending.extend(marker);
                    self.detach = Some(now + Duration::from_millis(750));
                }
            } else if markers.iter().any(|m| m.starts_with(rest)) {
                break;
            } else {
                self.release();
                self.utf.push(self.tail[pos]);
                pos += 1;
            }
        }
        self.tail.drain(..pos);
        if self.tail.is_empty() || self.paste {
            self.flush = None
        } else if !bytes.is_empty() {
            self.flush = Some(now + Duration::from_millis(50))
        }
        false
    }
    pub fn feed(&mut self, bytes: &[u8], owned: bool) -> (String, bool, bool) {
        let now = Instant::now();
        let detach = self.keys(bytes, now);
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
