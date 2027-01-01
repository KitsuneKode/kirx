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
    if args == ["--kirx-abi"] {
        return Some(Reply::Output(0, "read-1\n".into()));
    }
    let root = directory()?;
    Some(Reply::Output(
        0,
        match args.as_slice() {
            ["tabs", "--json"] => tabs::list(load_tabs(&root)?),
            ["target", rest @ ..] => return target::resolve(&root, rest),
            ["inbox", rest @ ..] => inbox::list(&root, rest)?,
            ["activity", "--json"] => activity::list(&root)?,
            _ => return None,
        },
    ))
}

fn main() -> ExitCode {
    match run() {
        None => ExitCode::from(75),
        Some(Reply::Output(code, out)) => {
            let _ = io::stdout().write_all(out.as_bytes());
            ExitCode::from(code)
        }
        Some(Reply::Error(code, err)) => {
            let _ = io::stderr().write_all(err.as_bytes());
            ExitCode::from(code)
        }
    }
}
