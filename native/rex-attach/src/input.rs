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

/// What kitty answers to a question that the Rex server has already answered itself. A program must not hear both: the second
/// answer would arrive after it stopped listening, and end up as text at the prompt. Focus is no answer, and what only
/// kitty knows (notifications, pointer shapes, several cursors, the clipboard by OSC 52) passes.
fn echoes() -> &'static Regex {
    static ECHOES: OnceLock<Regex> = OnceLock::new();
    ECHOES.get_or_init(|| {
        Regex::new(concat!(
            r"\x1b(?:\[(?:\d+;\d+R|[?>=][\d;:]*[cRnu]|\??[\d;]*\$y|[\d;]+[nt])",
            r"|(?:\](?:4|10|11|12|21|5522);|P|_)[^\x07\x1b]*(?:\x07|\x1b\\))"
        ))
        .unwrap()
    })
}
/// The start of a sequence whose end has not been read yet. A lone ESC is the key.
fn unfinished() -> &'static Regex {
    static UNFINISHED: OnceLock<Regex> = OnceLock::new();
    UNFINISHED
        .get_or_init(|| Regex::new(r"\x1b(?:\[[?>=]?[\d;:]*\$?|[\]P_][^\x07\x1b]*\x1b?)$").unwrap())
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
    pub paste: bool,
    /// Ctrl+backslash is the program's own, as in an ordinary tab.
    pub plain: bool,
    /// Kitty's colours, once it has said them.
    pub theme: Option<serde_json::Value>,
    tail: Vec<u8>,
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
            let markers = match (self.paste, self.plain) {
                (true, _) => &[END][..],
                (_, true) => &[START][..],
                _ => MARKERS,
            };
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
        if self.tail.is_empty() {
            self.flush = None
        } else if !bytes.is_empty() {
            self.flush = Some(now + Duration::from_millis(50))
        }
        false
    }
    /// An ordinary tab's input: everything a person does, at once.
    fn keep(&mut self, bytes: &[u8]) -> String {
        let late = bytes.is_empty();
        self.utf.extend_from_slice(bytes);
        let whole = match std::str::from_utf8(&self.utf) {
            Err(e) if e.error_len().is_none() && !late => e.valid_up_to(),
            _ => self.utf.len(),
        };
        self.held
            .push_str(&String::from_utf8_lossy(&self.utf[..whole]));
        self.utf.drain(..whole);
        let text = std::mem::take(&mut self.held);
        let mut out = String::with_capacity(text.len());
        let mut rest = text.as_str();
        loop {
            let (edge, next) = if self.paste {
                ("\x1b[201~", false)
            } else {
                ("\x1b[200~", true)
            };
            let (part, after) = match rest.find(edge) {
                Some(i) => (&rest[..i], Some(&rest[i..])),
                None => (rest, None),
            };
            if self.paste {
                out.push_str(part);
            } else {
                let found = echoes().find_iter(part).find_map(|m| theme(m.as_str()));
                self.theme = found.or(self.theme.take());
                out.push_str(&echoes().replace_all(part, ""));
            }
            let Some(after) = after else { break };
            out.push_str(edge);
            self.paste = next;
            rest = &after[edge.len()..];
        }
        if !late {
            if let Some(cut) = unfinished().find(&out).map(|m| m.start()) {
                self.held = out.split_off(cut);
            }
        }
        let waits = !self.held.is_empty() || !self.utf.is_empty();
        self.flush = waits.then(|| Instant::now() + Duration::from_millis(50));
        out
    }
    pub fn feed(&mut self, bytes: &[u8], owned: bool) -> (String, bool, bool) {
        if self.plain {
            let text = self.keep(bytes);
            let take = !owned && from_a_person(&text);
            return (text, take, false);
        }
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

#[test]
fn an_ordinary_tab_hears_one_answer_and_every_key() {
    let mut input = Input {
        plain: true,
        ..Input::default()
    };
    // A key waits for nothing.
    for key in [
        "a",
        "\x1b",
        "\x1c",
        "\x1b[A",
        "\x1bOP",
        "\x1b[97;5u",
        "\x1b[<0;3;4M",
        "\x1b[I",
        "é",
    ] {
        assert_eq!(input.feed(key.as_bytes(), true).0, key);
        assert_eq!(input.deadline(), None, "{key:?}");
    }
    for answer in [
        "\x1b[12;40R",
        "\x1b[?62;52;c",
        "\x1b[>1;4000;51c",
        "\x1b[?2026;2$y",
        "\x1b[6;15;9t",
        "\x1b]11;rgb:0d0d/1111/1717\x1b\\",
        "\x1bP1+r544e=78\x1b\\",
        "\x1b_Gi=31;OK\x1b\\",
    ] {
        for i in 2..answer.len() {
            let a = input.feed(&answer.as_bytes()[..i], true).0;
            let b = input.feed(format!("{}x", &answer[i..]).as_bytes(), true).0;
            assert_eq!(a + &b, "x", "{answer:?} cut at {i}");
        }
    }
    // What the server cannot answer, and what was pasted, goes through.
    for text in [
        "\x1b]99;i=1:p=?;a=focus\x1b\\",
        "\x1b]22;0\x1b\\",
        "\x1b]52;c;aGk=\x1b\\",
        "\x1b[200~\x1b[1;1R\x1b[201~",
    ] {
        assert_eq!(input.feed(text.as_bytes(), true).0, text);
    }
    // An unfinished sequence is given up after a moment, never lost.
    assert_eq!(input.feed(b"\x1b[", true).0, "");
    assert!(input.deadline().is_some());
    assert_eq!(input.feed(b"", true).0, "\x1b[");
    let mut answer = "\x1b]21;foreground=rgb:dd/dd/dd;background=rgb:00/01/02;cursor=".to_string();
    for i in 0..16 {
        answer += &format!(";{i}=rgb:0{i:x}/00/00");
    }
    assert_eq!(input.feed((answer + "\x1b\\").as_bytes(), true).0, "");
    assert_eq!(input.theme.take().unwrap()["background"], "#000102");
    input.feed(b"\x1b]21;foreground=rgb:dd/dd/dd\x1b\\", true);
    assert!(input.theme.is_none());
}
