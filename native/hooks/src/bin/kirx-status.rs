use kirx_json::{Deserializer, Value};
use std::{
    io::{self, IsTerminal, Read, Write},
    os::unix::ffi::OsStringExt,
    process::{Command, ExitCode, Stdio},
    sync::{mpsc, Arc, Mutex},
    thread,
    time::Duration,
};

#[path = "../question.rs"]
mod question;

fn stdin_payload() -> Vec<u8> {
    if io::stdin().is_terminal() {
        return Vec::new();
    }
    // Closing the process also closes a reader left waiting for EOF. Keep what
    // arrived before the deadline: an agent may leave the pipe open.
    let data = Arc::new(Mutex::new(Vec::new()));
    let (tx, rx) = mpsc::channel::<()>();
    let shared = data.clone();
    thread::spawn(move || {
        let _done = tx;
        let mut input = io::stdin().take(1_000_000);
        let mut chunk = [0; 65536];
        loop {
            match input.read(&mut chunk) {
                Ok(0) => break,
                Ok(n) => shared.lock().unwrap().extend_from_slice(&chunk[..n]),
                Err(e) if e.kind() == io::ErrorKind::Interrupted => {}
                Err(_) => break,
            }
        }
    });
    // Nothing is ever sent: this returns when the reader ends, or at the deadline.
    let _ = rx.recv_timeout(Duration::from_millis(400));
    let received = std::mem::take(&mut *data.lock().unwrap());
    received
}

fn field(doc: &Value, names: [&str; 2]) -> String {
    for name in names {
        match &doc[name] {
            Value::Null | Value::Bool(false) => continue,
            Value::String(s) => return s.replace('\0', ""),
            other => return other.to_string(),
        }
    }
    String::new()
}

/// An agent inside the turn ended, not the turn: its parent still works.
fn child(doc: &Value) -> bool {
    doc["hook_event_name"] == "SubagentStop"
        || ["agent_id", "parent_session_id"]
            .iter()
            .any(|k| !matches!(&doc[*k], Value::Null | Value::Bool(false)) && doc[*k] != "")
}

/// The payload's own word for a turn that was stopped, not finished.
fn cancelled(doc: &Value) -> bool {
    matches!(
        field(doc, ["status", "stop_reason"]).as_str(),
        "cancelled" | "canceled" | "interrupted" | "aborted"
    )
}

fn clean(msg: &[u8]) -> Vec<u8> {
    let mut text: Vec<u8> = msg
        .iter()
        .copied()
        .filter_map(|c| match c {
            b'\n' | b'\r' | b'\t' => Some(b' '),
            b'\0'..=b'\x1f' => None,
            _ => Some(c),
        })
        .take(4 * 120)
        .collect();
    if text.len() <= 120 || text[..120].is_ascii() {
        text.truncate(120);
        return text;
    }
    // Older coreutils count bytes for -c. Use the installed cut only when
    // the choice could change the output.
    if let Ok(mut proc) = Command::new("cut")
        .arg("-c1-120")
        .stdin(Stdio::piped())
        .stdout(Stdio::piped())
        .spawn()
    {
        let _ = proc.stdin.take().unwrap().write_all(&text);
        if let Ok(out) = proc.wait_with_output() {
            let mut bytes = out.stdout;
            if bytes.last() == Some(&b'\n') {
                bytes.pop();
            }
            return bytes;
        }
    }
    text.truncate(120);
    text
}

fn main() -> ExitCode {
    let mut args = std::env::args_os()
        .skip(1)
        .map(OsStringExt::into_vec)
        .peekable();
    if args.peek().is_some_and(|s| s == b"--kirx-abi") {
        println!("status-3");
        return ExitCode::SUCCESS;
    }
    if args.peek().is_some_and(|s| s == b"--run") {
        args.next();
    }
    let mut print = false;
    let mut explicit = None;
    let mut state = loop {
        match args.next().as_deref() {
            Some(b"--print") => print = true,
            Some(b"--msg") => explicit = args.next(),
            Some(b"working") => break "working",
            Some(b"idle") => break "idle",
            Some(b"waiting") => break "waiting",
            Some(b"done") => break "done",
            Some(b"error") => break "error",
            _ => return ExitCode::from(2),
        }
    };
    let mut msg = Vec::new();
    if matches!(state, "waiting" | "done" | "error") {
        if let Some(text) = explicit {
            msg = text;
        } else {
            let payload = args
                .last()
                .filter(|s| s.starts_with(b"{"))
                .unwrap_or_else(stdin_payload);
            let bytes = payload.strip_prefix(b"\xef\xbb\xbf").unwrap_or(&payload);
            if let Some(Ok(doc)) = Deserializer::from_slice(bytes).into_iter::<Value>().next() {
                if state == "done" && child(&doc) {
                    return ExitCode::SUCCESS;
                }
                if state == "done" && cancelled(&doc) {
                    state = "idle";
                }
                if state != "idle" {
                    msg = field(&doc, ["message", "last-assistant-message"]).into_bytes();
                    msg.truncate(msg.iter().position(|&b| b == b'\n').unwrap_or(msg.len()));
                }
                if state == "done" {
                    let reply = field(&doc, ["last_assistant_message", "last-assistant-message"]);
                    if let Some(q) = question::closing(&reply) {
                        state = "waiting";
                        msg = q.into_bytes();
                    }
                }
            }
        }
    }
    kirx_kitty::deliver(
        &[
            ("kittymux_msg", &clean(&msg)),
            ("kittymux_status", state.as_bytes()),
        ],
        print,
    );
    ExitCode::SUCCESS
}
