//! Read-only paths. Defer unsupported input before writing to either stream.
mod activity;
mod inbox;
mod tabs;
mod target;

use kirx_json::{document, Value};
use kirx_state::{directory, snapshot};
use std::{
    env,
    io::{self, Write},
    path::Path,
    process::ExitCode,
};

enum Reply {
    Output(u8, String),
    Error(u8, String),
}

fn load_tabs(root: &Path) -> Option<Value> {
    let bytes = snapshot(&root.join("tabs.json")).ok()?;
    if bytes.is_empty() {
        Some(Value::Null)
    } else {
        document(&bytes)
    }
}

fn run() -> Option<Reply> {
    let args = env::args_os()
        .skip(1)
        .map(|a| a.into_string().ok())
        .collect::<Option<Vec<_>>>()?;
    let args = args.iter().map(String::as_str).collect::<Vec<_>>();
    if args.first() == Some(&"--kirx-abi") {
        return Some(Reply::Output(0, kirx_hooks::abi("read")? + "\n"));
    }
    let buffered = args.first() == Some(&"--buffered");
    let args = args.strip_prefix(&["--buffered"]).unwrap_or(&args);
    let root = directory()?;
    Some(Reply::Output(
        0,
        match args {
            ["tabs", "--json"] => tabs::list(load_tabs(&root)?),
            ["target", rest @ ..] => {
                // Keep diagnostics from timeout and the runtime off the
                // launcher's pipe. It routes target errors by exit status.
                return match target::resolve(&root, rest)? {
                    Reply::Error(_, err) if err.contains('\0') => None,
                    Reply::Error(code, err) if buffered => Some(Reply::Output(code, err)),
                    reply => Some(reply),
                };
            }
            ["inbox", rest @ ..] => inbox::list(&root, rest)?,
            ["activity", "--json"] => activity::list(&root)?,
            _ => return None,
        },
    ))
}

fn main() -> ExitCode {
    let (code, result) = match run() {
        None => return ExitCode::from(75),
        Some(Reply::Output(code, out)) => {
            let mut stream = io::stdout().lock();
            (
                code,
                stream
                    .write_all(out.as_bytes())
                    .and_then(|_| stream.flush()),
            )
        }
        Some(Reply::Error(code, err)) => (code, io::stderr().write_all(err.as_bytes())),
    };
    ExitCode::from(if result.is_ok() { code } else { 120 })
}
