//! Strip Rex's snapshot and private APCs. Only insert a status between VT sequences.
use crate::{tty::Tty, vt, wire::MAX, Error, Result};
use memchr::{memchr, memmem::find};
use serde_json::{json, Value};

const APC: &[u8] = b"\x1b_rex1;";
const ST: &[u8] = b"\x1b\\";

#[derive(Default)]
pub struct Stream {
    pub received: u64,
    nonce: String,
    pub live: bool,
    tail: Vec<u8>,
    scanned: usize,
}
impl Stream {
    pub fn new(nonce: u64) -> Self {
        Self {
            nonce: nonce.to_string(),
            ..Self::default()
        }
    }
    /// The same, from a place where `received` bytes were read already.
    pub fn at(nonce: u64, received: u64) -> Self {
        Self {
            received,
            live: true,
            ..Self::new(nonce)
        }
    }
    pub fn feed(&mut self, data: &[u8], out: &mut Output) -> Result<Option<Value>> {
        self.received += data.len() as u64;
        if self.tail.is_empty() && memchr(27, data).is_none() {
            if self.live {
                out.program(data)?;
            }
            return Ok(None);
        }
        let mut exit = None;
        self.tail.extend(data);
        let mut bytes = self.tail.as_slice();
        loop {
            let Some(i) = find(bytes, APC) else {
                let partial = (1..APC.len())
                    .rev()
                    .find(|&n| bytes.ends_with(&APC[..n]))
                    .unwrap_or(0);
                if self.live {
                    out.program(&bytes[..bytes.len() - partial])?;
                }
                bytes = &bytes[bytes.len() - partial..];
                break;
            };
            if self.live {
                out.program(&bytes[..i])?;
            }
            bytes = &bytes[i..];
            let offset = self.scanned.max(APC.len());
            let end = find(&bytes[offset..], ST).map(|i| offset + i);
            self.scanned = 0;
            if let Some(next) = find(&bytes[offset..end.unwrap_or(bytes.len())], APC) {
                bytes = &bytes[offset + next..];
                continue;
            }
            let Some(end) = end else {
                if bytes.len() > MAX {
                    return Err(Error::Protocol("Rex terminal message is too large"));
                }
                self.scanned = bytes.len().saturating_sub(APC.len() - 1);
                break;
            };
            let body = &bytes[APC.len()..end];
            bytes = &bytes[end + ST.len()..];
            let Some(body) = body
                .strip_prefix(self.nonce.as_bytes())
                .and_then(|b| b.strip_prefix(b";"))
            else {
                continue;
            };
            let Ok(event) = serde_json::from_slice::<Value>(body) else {
                continue;
            };
            if event["type"] == "resize" {
                self.live = true
            }
            if self.live && event["type"] == "child_exited" && exit.is_none() {
                exit = Some(event)
            }
        }
        self.tail.drain(..self.tail.len() - bytes.len());
        Ok(exit)
    }
}

#[derive(Default, PartialEq)]
enum Boundary {
    #[default]
    Ground,
    Esc,
    Csi,
    String,
    StringEsc,
    One,
    Utf(u8),
}
impl Boundary {
    fn feed(&mut self, mut bytes: &[u8]) {
        use Boundary::*;
        while let Some((&c, rest)) = bytes.split_first() {
            *self = match *self {
                Ground if c == 27 => Esc,
                Ground => {
                    if let Some(i) = memchr(27, bytes) {
                        bytes = &bytes[i + 1..];
                        *self = Esc;
                        continue;
                    }
                    // Only the final codepoint can be incomplete.
                    let n = bytes
                        .iter()
                        .rev()
                        .take(3)
                        .take_while(|b| **b & 192 == 128)
                        .count();
                    let need = match bytes.get(bytes.len().wrapping_sub(n + 1)) {
                        Some(194..=223) => 1,
                        Some(224..=239) => 2,
                        Some(240..=244) => 3,
                        _ => 0,
                    };
                    if n < need {
                        *self = Utf((need - n) as u8)
                    }
                    break;
                }
                Utf(n) if c & 192 == 128 => {
                    if n == 1 {
                        Ground
                    } else {
                        Utf(n - 1)
                    }
                }
                Utf(_) => {
                    *self = Ground;
                    continue;
                }
                Esc => match c {
                    b'[' => Csi,
                    b']' | b'P' | b'_' | b'^' | b'X' => String,
                    _ if b"()*+-./#%".contains(&c) => One,
                    _ => Ground,
                },
                One => Ground,
                Csi => {
                    if (64..=126).contains(&c) {
                        Ground
                    } else {
                        Csi
                    }
                }
                StringEsc if c == 92 => Ground,
                StringEsc => {
                    *self = Esc;
                    continue;
                }
                String => match c {
                    7 => Ground,
                    27 => StringEsc,
                    _ => String,
                },
            };
            bytes = rest;
        }
    }
}

#[derive(Default)]
struct Ports {
    now: Option<String>,
    published: Option<String>,
    dropped: bool, // a lost connection kitty has not been told about: its forwards must stop
}
impl Ports {
    fn lost(&mut self) {
        self.now = None;
        self.dropped = true;
    }
    fn update(&mut self) -> String {
        let mut values = Vec::new();
        // The ports may be back already. Say "-" first, so the old forwards still stop.
        if std::mem::take(&mut self.dropped) && self.published.take().is_some() {
            values.push("-");
        }
        if self.now != self.published {
            values.push(self.now.as_deref().unwrap_or("-"));
            self.published.clone_from(&self.now);
        }
        values
            .iter()
            .map(|v| kirx_kitty::user_var("kittymux_rex_ports", v.as_bytes()))
            .collect()
    }
}

pub struct Output {
    pub tty: Tty,
    pub painted: bool,
    boundary: Boundary,
    pending: bool,
    ports: Ports,
    link: String,
    records: Vec<(String, usize, Value)>,
    /// Between a kept tab's program and kitty.
    pub filter: Option<vt::Filter>,
}

impl Output {
    pub fn new(tty: Tty) -> Self {
        Self {
            tty,
            painted: false,
            boundary: Boundary::Ground,
            pending: false,
            ports: Ports::default(),
            link: String::new(),
            records: Vec::new(),
            filter: None,
        }
    }
    /// What the program printed.
    pub fn program(&mut self, data: &[u8]) -> Result<()> {
        let Some(mut filter) = self.filter.take() else {
            return self.write(data);
        };
        let mut result = Ok(());
        filter.feed(data, &mut |bytes| {
            if result.is_ok() {
                result = self.write(bytes)
            }
        });
        self.filter = Some(filter);
        result
    }
    pub fn write(&mut self, data: &[u8]) -> Result<()> {
        if data.is_empty() {
            return Ok(());
        }
        self.boundary.feed(data);
        self.tty.write(data)?;
        if self.pending {
            self.publish()?;
        }
        Ok(())
    }
    /// End a sequence the line dropped in the middle of, so that ours is not read as the rest of it.
    pub fn finish(&mut self) -> Result<()> {
        let end: &[u8] = match self.boundary {
            Boundary::Ground | Boundary::Utf(_) => return Ok(()),
            Boundary::Esc | Boundary::StringEsc => b"\\",
            Boundary::Csi => b"\x18",
            Boundary::String => b"\x1b\\",
            Boundary::One => b"B",
        };
        self.boundary = Boundary::Ground;
        self.tty.write(end)
    }
    /// A state name of kittymux_rexlink, empty for linked. Call at a clean boundary.
    pub fn link(&mut self, state: &str) -> Result<()> {
        if state != self.link {
            self.link = state.to_owned();
            self.write(kirx_kitty::user_var("kittymux_rex_link", state.as_bytes()).as_bytes())?;
        }
        Ok(())
    }
    pub fn ports(&mut self, rows: &[Value]) {
        let mut ports: Vec<_> = rows
            .iter()
            .filter(|p| p.get("protocol").is_none_or(|v| v == "tcp"))
            .filter_map(|p| p["port"].as_u64())
            .filter(|n| (1..=65535).contains(n))
            .collect();
        ports.sort_unstable();
        ports.dedup();
        self.ports.now = Some(
            ports
                .iter()
                .take(32)
                .map(u64::to_string)
                .collect::<Vec<_>>()
                .join(","),
        );
    }
    pub fn disconnected(&mut self) -> Result<()> {
        self.ports.lost();
        self.publish()
    }
    pub fn clear(&mut self) {
        self.records.clear()
    }
    pub fn remove(&mut self, ids: &[Value]) {
        self.records
            .retain(|(id, _, _)| !ids.iter().any(|v| v == id));
    }
    pub fn record(&mut self, r: &Value) {
        let Some(rank) = ["clear", "idle", "done", "working", "error", "blocked"]
            .iter()
            .position(|s| r["state"] == *s)
        else {
            return;
        };
        if r.get("id").is_some() && !r["id"].is_string() {
            return;
        }
        // SAFETY: clock_gettime writes one timespec. The scanner uses the same Linux monotonic clock.
        let now = unsafe {
            let mut t = std::mem::zeroed();
            libc::clock_gettime(libc::CLOCK_MONOTONIC, &mut t);
            t.tv_sec as f64 + t.tv_nsec as f64 * 1e-9
        };
        let mut rec = json!({"state":r["state"],"t":now});
        for (name, limit) in [
            ("id", 128),
            ("app", 32),
            ("kind", 32),
            ("title", 192),
            ("msg", 2048),
        ] {
            if let Some(s) = r[name].as_str().filter(|s| {
                s.chars()
                    .all(|c| !c.is_control() && (c == ' ' || !c.is_whitespace()))
            }) {
                rec[name] = Value::String(s.chars().take(limit).collect());
            }
        }
        let id = rec["id"].as_str().unwrap_or("");
        self.records.retain(|(k, _, _)| {
            k != id
                && (rank != 0
                    || (!id.is_empty() && !k.strip_prefix(id).is_some_and(|s| s.starts_with('/'))))
        });
        if rank > 0 {
            if self.records.len() == 256 {
                self.records.remove(0);
            }
            self.records.push((id.to_owned(), rank, rec));
        }
    }
    pub fn publish(&mut self) -> Result<()> {
        self.pending = self.boundary != Boundary::Ground;
        if !self.pending {
            let value = self
                .records
                .iter()
                .max_by_key(|r| r.1)
                .map(|r| r.2.to_string())
                .unwrap_or_default();
            let mut update = kirx_kitty::user_var("kittymux_psp", value.as_bytes());
            update.push_str(&self.ports.update());
            self.tty.write(update.as_bytes())?;
        }
        Ok(())
    }
}

#[test]
fn never_splice_a_status() {
    for s in [
        "\x1b[31m",
        "\x1b]0;title\x07",
        "\x1b_Gi=7;abc\x1b\\",
        "é",
        "⚡",
        "😀",
    ] {
        for cut in 1..s.len() {
            let mut state = Boundary::default();
            state.feed(&s.as_bytes()[..cut]);
            assert!(state != Boundary::Ground);
            state.feed(&s.as_bytes()[cut..]);
            assert!(state == Boundary::Ground);
        }
    }
}

#[test]
fn a_lost_connection_is_reported_even_when_the_ports_are_back() {
    use base64::{engine::general_purpose::STANDARD, Engine};
    let port = |v: &str| {
        format!(
            "\x1b]1337;SetUserVar=kittymux_rex_ports={}\x07",
            STANDARD.encode(v)
        )
    };
    let mut ports = Ports {
        now: Some("5173".into()),
        ..Ports::default()
    };
    assert_eq!(ports.update(), port("5173"));
    assert_eq!(ports.update(), "");
    ports.lost();
    ports.now = Some("5173".into());
    assert_eq!(ports.update(), port("-") + &port("5173"));
    ports.lost();
    assert_eq!(ports.update(), port("-"));
    ports.lost();
    assert_eq!(ports.update(), "");
}
