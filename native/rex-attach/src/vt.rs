//! What a kept tab's program prints, on its way to kitty. The Rex server is the program's terminal and has answered its
//! questions already, so kitty must not see them: a second answer would end up as text at the prompt. With the questions
//! gone, everything that comes from kitty is a person's and passes as it is. A sequence is written whole or not at all.
use memchr::{memchr, memchr2, memmem};
use serde_json::Value;

/// A sequence longer than this is no question of a kind we know.
const LONG: usize = 64 * 1024;

#[derive(Default)]
pub struct Filter {
    held: Vec<u8>,
    /// Inside a long string. True when a BEL ends it too.
    string: Option<bool>,
    /// The shell's own marks (OSC 133): is it at its prompt? None until it says.
    pub prompt: Option<bool>,
    /// The program left the alternate screen.
    pub left: bool,
    /// Writes to the clipboard that kitty will confirm, as Rex has done.
    pub copies: u32,
}
enum Verdict {
    Pass,
    Drop,
    Instead(Vec<u8>),
}
use Verdict::*;

impl Filter {
    pub fn feed(&mut self, data: &[u8], out: &mut impl FnMut(&[u8])) {
        if self.held.is_empty() {
            let used = self.scan(data, out);
            self.held.extend_from_slice(&data[used..]);
        } else {
            let mut all = std::mem::take(&mut self.held);
            all.extend_from_slice(data);
            let used = self.scan(&all, out);
            all.drain(..used);
            self.held = all;
        }
    }
    /// How much was dealt with. The rest is the start of a sequence.
    fn scan(&mut self, all: &[u8], out: &mut impl FnMut(&[u8])) -> usize {
        let (mut run, mut at) = (0, 0); // what was not written yet, and where we are
        let hold = |run: usize, at: usize, out: &mut dyn FnMut(&[u8])| {
            if run < at {
                out(&all[run..at]);
            }
            at
        };
        loop {
            if let Some(bell) = self.string {
                let end = if bell {
                    memchr2(7, 27, &all[at..])
                } else {
                    memchr(27, &all[at..])
                };
                let Some(i) = end.map(|i| at + i) else {
                    return hold(run, all.len(), out);
                };
                match (all[i], all.get(i + 1)) {
                    (7, _) => at = i + 1,
                    (_, Some(b'\\')) => at = i + 2,
                    (_, Some(_)) => at = i, // cut short by another sequence
                    (_, None) => return hold(run, i, out),
                }
                self.string = None;
                continue;
            }
            let Some(i) = memchr(27, &all[at..]).map(|i| at + i) else {
                return hold(run, all.len(), out);
            };
            let rest = &all[i..];
            let (verdict, length) = match rest.get(1) {
                None => return hold(run, i, out),
                Some(b'[') => {
                    let end = rest[2..].iter().position(|b| !(32..64).contains(b));
                    match end.map(|n| n + 2) {
                        None if rest.len() > 256 => (Pass, rest.len()),
                        None => return hold(run, i, out),
                        // A control character in the middle: kitty and Rex each do what they do with it.
                        Some(n) if !(64..127).contains(&rest[n]) => (Pass, n),
                        Some(n) if rest[n] == b'm' => (Pass, n + 1),
                        Some(n) => (self.csi(&rest[2..n], rest[n]), n + 1),
                    }
                }
                Some(&kind @ (b']' | b'P' | b'_' | b'^' | b'X')) => {
                    let bell = kind == b']';
                    let body = &rest[2..];
                    // As much as tells whether it is of interest at all.
                    let known = match kind {
                        b']' => body.iter().position(|b| !b.is_ascii_digit()).map(|n| {
                            matches!(
                                &body[..n],
                                b"4" | b"10" | b"11" | b"12" | b"21" | b"133" | b"5522"
                            )
                        }),
                        b'P' if body.len() < 2 && !body.contains(&27) => None,
                        b'P' => Some(body.starts_with(b"$q") || body.starts_with(b"+q")),
                        b'_' => body.first().map(|b| *b == b'G'),
                        _ => Some(false),
                    };
                    match known {
                        None if body.len() > 16 => (),
                        None => return hold(run, i, out),
                        Some(true) => {
                            let end = if kind == b'_' {
                                memchr2(b';', 27, body) // only its keys matter: the picture itself goes by
                            } else if bell {
                                memchr2(7, 27, body)
                            } else {
                                memchr(27, body)
                            };
                            match end.map(|n| (n, body[n], body.get(n + 1))) {
                                None | Some((_, 27, None)) if body.len() < LONG => {
                                    return hold(run, i, out)
                                }
                                Some((n, b';', _)) if kind == b'_' => {
                                    at = i + 2 + n;
                                    out(&all[run..at]);
                                    out(b",q=2");
                                    run = at;
                                }
                                Some((n, c, after)) if c == 7 || after == Some(&b'\\') => {
                                    let stop = n + 2 + if c == 7 { 1 } else { 2 };
                                    let verdict = self.string(kind, &body[..n], &rest[2 + n..stop]);
                                    (run, at) = settle(all, run, i, i + stop, verdict, out);
                                    continue;
                                }
                                _ => (),
                            }
                        }
                        Some(false) => (),
                    }
                    at = at.max(i + 2);
                    self.string = Some(bell);
                    continue;
                }
                Some(_) => (Pass, 2),
            };
            (run, at) = settle(all, run, i, i + length, verdict, out);
        }
    }

    fn csi(&mut self, args: &[u8], end: u8) -> Verdict {
        let ask = match (args.first(), end) {
            (Some(b'?'), b'c') => false,
            (_, b'c') => true,
            (Some(b'?'), b'n') => true,
            (Some(b'0'..=b'9'), b'n') => matches!(args, b"5" | b"6"),
            (_, b'p') => args.ends_with(b"$"),
            (Some(b'>'), b'q') => !args.ends_with(b" "),
            (Some(b'?'), b'u') => true,
            (_, b't') => matches!(args, b"14" | b"14;2" | b"16" | b"18" | b"19"),
            (Some(b'?'), b'h' | b'l') => {
                let modes = args[1..].split(|b| *b == b';');
                // kitty would report its size and its colours itself. Rex hears of both from us, and tells the program.
                let keep: Vec<_> = modes
                    .clone()
                    .filter(|m| !matches!(*m, b"2031" | b"2048"))
                    .collect();
                let screen = |m: &[u8]| matches!(m, b"47" | b"1047" | b"1049");
                self.left |= end == b'l' && keep.iter().any(|m| screen(m));
                if keep.is_empty() {
                    return Drop;
                }
                if keep.len() < modes.count() {
                    return Instead([b"\x1b[?", &keep.join(&b';')[..], &[end]].concat());
                }
                false
            }
            _ => false,
        };
        if ask {
            Drop
        } else {
            Pass
        }
    }

    fn string(&mut self, kind: u8, body: &[u8], end: &[u8]) -> Verdict {
        match kind {
            b'P' => return Drop,
            b'_' => return Instead([b"\x1b_", body, b",q=2", end].concat()),
            _ => (),
        }
        let (number, text) = body.split_at(memchr(b';', body).unwrap_or(body.len()));
        let mut words: Vec<_> = text.split(|b| *b == b';').skip(1).collect();
        let all = words.len();
        match number {
            b"133" => {
                match words.first().and_then(|w| w.first()) {
                    // The second line of a command: what is typed so far would be lost.
                    Some(b'A') if words.contains(&b"k=s".as_slice()) => self.prompt = Some(false),
                    Some(b'A' | b'B' | b'P') => self.prompt = Some(true),
                    Some(b'C') => self.prompt = Some(false),
                    _ => (),
                }
                return Pass;
            }
            b"5522" => {
                let about = words.first().copied().unwrap_or_default();
                if memmem::find(about, b"type=read").is_some() {
                    return Drop;
                }
                let asks = about.split(|b| *b == b':').any(|w| w == b"type=write");
                self.copies += u32::from(asks);
                return Pass;
            }
            b"4" => {
                let pairs = words.chunks(2).filter(|p| p.last() != Some(&&b"?"[..]));
                words = pairs.flatten().copied().collect();
            }
            b"21" => words.retain(|w| !w.ends_with(b"=?")),
            _ => words.retain(|w| *w != b"?"),
        }
        if words.len() == all {
            Pass
        } else if words.is_empty() {
            Drop
        } else {
            let body = words.join(&b';');
            Instead([b"\x1b]", number, b";", &body, end].concat())
        }
    }
}
/// Write what comes before a sequence, and what becomes of it. Returns where to go on, twice.
fn settle(
    all: &[u8],
    run: usize,
    from: usize,
    to: usize,
    verdict: Verdict,
    out: &mut impl FnMut(&[u8]),
) -> (usize, usize) {
    if matches!(verdict, Pass) {
        return (run, to);
    }
    if run < from {
        out(&all[run..from]);
    }
    if let Instead(other) = verdict {
        out(&other);
    }
    (to, to)
}

/// Rex's own messages with this nonce in a raw stream: where each starts and ends, and what it says.
pub fn messages<'a>(
    raw: &'a [u8],
    nonce: &str,
) -> impl Iterator<Item = (usize, usize, Value)> + 'a {
    let head = format!("\x1b_rex1;{nonce};").into_bytes();
    let mut at = 0;
    std::iter::from_fn(move || loop {
        let from = at + memmem::find(&raw[at..], &head)?;
        let body = from + head.len();
        let end = body + memmem::find(&raw[body..], b"\x1b\\")?;
        at = end + 2;
        if let Ok(value) = serde_json::from_slice(&raw[body..end]) {
            return Some((from, at, value));
        }
    })
}

/// What each row of the main screen is, from the top of its history, as the snapshot at the start of a Rex stream says:
/// `format` leaves that out. Ghostty calls this layout unfinished, so anything unexpected means None, and the picture goes
/// without marks.
#[derive(Copy, Clone, PartialEq, Debug)]
pub enum Row {
    Output,
    Prompt,
    More,
}
pub fn rows(raw: &[u8]) -> Option<Vec<Row>> {
    let mut rest = raw.strip_prefix(b"GHOSTSNP\x01\0")?;
    let (mut screen, mut history, mut into, mut ready) = (Vec::new(), Vec::new(), None, false);
    loop {
        let (head, body) = rest.split_at_checked(10)?;
        let size = u32::from_le_bytes(head[2..6].try_into().unwrap()) as usize;
        let (body, after) = body.split_at_checked(size)?;
        rest = after;
        match u16::from_le_bytes([head[0], head[1]]) {
            2 | 4 => into = Some(u16::from_le_bytes(body.get(..2)?.try_into().unwrap()) == 0),
            3 if into? => {
                let page = page(body)?;
                if ready {
                    history.push(page); // the newest comes first
                } else {
                    screen.extend(page);
                }
            }
            5 => ready = true,
            6 => break,
            _ => (),
        }
    }
    let mut all: Vec<Row> = history.into_iter().rev().flatten().collect();
    all.extend(screen);
    Some(all)
}
fn page(body: &[u8]) -> Option<Vec<Row>> {
    let word = |at: usize| {
        Some(u16::from_le_bytes(
            body.get(at..at + 2)?.try_into().unwrap(),
        ))
    };
    let long = |at: usize| {
        Some(u32::from_le_bytes(
            body.get(at..at + 4)?.try_into().unwrap(),
        ))
    };
    let (columns, rows) = (word(0)?, word(2)?);
    let mut at = 20 + word(4)? as usize * 18;
    for _ in 0..word(6)? {
        at += 2;
        if *body.get(at)? == 2 {
            at += 4 + long(at + 1)? as usize; // a name of its own
        }
        at += 9 + long(at + 5)? as usize;
    }
    let mut out = Vec::new();
    for _ in 0..rows {
        let (flags, count) = (*body.get(at)?, word(at + 1)?);
        if flags >> 6 != 0 || count > columns {
            return None;
        }
        at += 3 + ((count as usize) << (flags >> 4 & 3));
        out.push(match flags >> 2 & 3 {
            1 => Row::Prompt,
            2 => Row::More,
            _ => Row::Output,
        });
    }
    (at <= body.len()).then_some(out)
}

/// A picture with the shell's marks put back, for kitty's jumps between prompts and its "last output". The text stays as
/// it is, and so does a picture that does not have the rows we were told about.
pub fn marked(picture: &str, rows: &[Row]) -> Option<String> {
    let lines = picture.split("\r\n");
    if lines.clone().count() != rows.len() || !rows.contains(&Row::Prompt) {
        return None;
    }
    let mut out = String::with_capacity(picture.len() + rows.len() * 2);
    let mut before = Row::Output;
    for (i, (line, &row)) in lines.zip(rows).enumerate() {
        if i > 0 {
            out.push_str("\r\n");
        }
        match row {
            Row::Prompt if before != Row::Prompt => out.push_str("\x1b]133;A\x1b\\"),
            Row::More if before == Row::Output => out.push_str("\x1b]133;A;k=s\x1b\\"),
            Row::Output if before != Row::Output => out.push_str("\x1b]133;C\x1b\\"),
            _ => (),
        }
        before = row;
        out.push_str(line);
    }
    Some(out)
}

#[cfg(test)]
mod tests {
    use super::*;

    fn all(filter: &mut Filter, parts: &[&[u8]]) -> Vec<u8> {
        let mut got = Vec::new();
        for part in parts {
            filter.feed(part, &mut |b| got.extend_from_slice(b));
        }
        got
    }

    #[test]
    fn kitty_hears_no_question_that_rex_answers() {
        for (said, heard) in [
            ("\x1b[c", ""),
            ("\x1b[>c", ""),
            ("\x1b[0c", ""),
            ("\x1b[6n", ""),
            ("\x1b[?996n", ""),
            ("\x1b[?2026$p", ""),
            ("\x1b[>0q", ""),
            ("\x1b[?u", ""),
            ("\x1b[14t", ""),
            ("\x1bP+q544e\x1b\\", ""),
            ("\x1bP$qm\x1b\\", ""),
            ("\x1b]11;?\x07", ""),
            ("\x1b]10;?;?\x1b\\", ""),
            ("\x1b]4;1;?;2;#fff\x07", "\x1b]4;2;#fff\x07"),
            (
                "\x1b]21;foreground=?;cursor=#fff\x1b\\",
                "\x1b]21;cursor=#fff\x1b\\",
            ),
            ("\x1b]5522;type=read;Lg==\x1b\\", ""),
            ("\x1b[?2048h", ""),
            ("\x1b[?1004;2031;2004h", "\x1b[?1004;2004h"),
            ("\x1b_Ga=q,i=1;AAAA\x1b\\", "\x1b_Ga=q,i=1,q=2;AAAA\x1b\\"),
            ("\x1b_Ga=d\x1b\\", "\x1b_Ga=d,q=2\x1b\\"),
        ] {
            for cut in 0..=said.len() {
                let (a, b) = said.as_bytes().split_at(cut);
                let got = all(&mut Filter::default(), &[b"x", a, b, b"y"]);
                let want = format!("x{heard}y");
                assert_eq!(got, want.as_bytes(), "{said:?} cut at {cut}");
            }
        }
    }

    #[test]
    fn everything_else_passes_as_it_is() {
        let text = concat!(
            "a\x1b[1;31mred\x1b[0m\r\n\x1b[?1049h\x1b[2J\x1b[3;4H\x1b[?25l\x1b(B\x1b[>1u\x1b[<u\x1b[3 q\x1b[!p",
            "\x1b]0;title\x07\x1b]2;t\x1b\\\x1b]8;;http://a.b/?c\x1b\\l\x1b]8;;\x1b\\\x1b]52;c;?\x07\x1b]99;i=1:p=?;\x1b\\",
            "\x1b]22;?__current__\x1b\\\x1b]133;A\x07$ \x1b]133;C\x07\x1b]1337;SetUserVar=a=b\x07\x1b]11;#fff\x07\x1b]104\x07",
            "\x1bPq#0;2;0;0;0\x1b\\\x1b[22;0t\x1b[>4;1m\x1b[>c\x08\x1b]cut\x1b[1mshort\x1b[1\x18;2m é 世 \x1b[1;2"
        )
        .replace("\x1b[>c", "");
        for size in [1, 2, 3, 7, 64, 4096] {
            let parts: Vec<_> = text.as_bytes().chunks(size).collect();
            let mut filter = Filter::default();
            let mut got = all(&mut filter, &parts);
            got.extend(&filter.held);
            assert_eq!(String::from_utf8_lossy(&got), text, "in pieces of {size}");
        }
        let long = format!("\x1b]52;c;{}\x1b\\", "QUJD".repeat(50_000));
        let parts: Vec<_> = long.as_bytes().chunks(4096).collect();
        assert_eq!(all(&mut Filter::default(), &parts), long.as_bytes());
    }

    #[test]
    fn it_knows_the_prompt_and_the_screen() {
        let mut filter = Filter::default();
        all(&mut filter, &[b"\x1b]133;A;cl=m\x07$ \x1b]133;B\x07"]);
        assert_eq!(filter.prompt, Some(true));
        all(&mut filter, &[b"\x1b]133;C\x07"]);
        assert_eq!(filter.prompt, Some(false));
        all(&mut filter, &[b"\x1b[?1049h"]);
        assert!(!filter.left);
        all(&mut filter, &[b"\x1b[?25;1049l"]);
        assert!(filter.left);
    }

    #[test]
    fn a_strange_snapshot_gives_no_marks() {
        let record = |tag: u16, body: &[u8]| {
            let size = (body.len() as u32).to_le_bytes();
            [&tag.to_le_bytes()[..], &size, &[0; 4], body].concat()
        };
        let page = |flags: &[u8]| {
            let mut body = vec![4, 0, flags.len() as u8, 0];
            body.extend([0; 16]);
            for flag in flags {
                body.extend([*flag, 1, 0]);
                body.extend(vec![b'x'; 1 << (flag >> 4 & 3)]);
            }
            body
        };
        let snapshot = [
            b"GHOSTSNP\x01\0".to_vec(),
            record(1, b"anything"),
            record(2, &[0, 0, 9]),
            record(3, &page(&[4, 0])),
            record(2, &[1, 0]),
            record(3, &page(&[4, 4])),
            record(5, b""),
            record(4, &[0, 0]),
            record(3, &page(&[0x34, 0])),
            record(3, &page(&[0, 0x28])),
            record(6, b""),
        ]
        .concat();
        use Row::*;
        let rows = rows(&snapshot).unwrap();
        assert_eq!(rows, [Output, More, Prompt, Output, Prompt, Output]);
        for cut in 0..snapshot.len() {
            assert!(super::rows(&snapshot[..cut]).is_none());
        }
        let picture = "a\r\n> b\r\n$ c\r\nd\r\n$ e\r\n\x1b[1;2H";
        let want = "a\r\n\x1b]133;A;k=s\x1b\\> b\r\n\x1b]133;A\x1b\\$ c\r\n\x1b]133;C\x1b\\d\r\n\x1b]133;A\x1b\\$ e\r\n\x1b]133;C\x1b\\\x1b[1;2H";
        assert_eq!(marked(picture, &rows).unwrap(), want);
        assert!(marked("a\r\nb", &rows).is_none());
    }
}
