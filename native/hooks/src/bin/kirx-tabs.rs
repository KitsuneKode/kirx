//! Mirror kittymux_skill.load_live_tabs, including rows without a positive integer PID.
use kirx_json::{from_slice, json, pretty, Value};
use kirx_state::{directory, snapshot};
use std::{
    io::{self, Write},
    path::Path,
    process::ExitCode,
};

fn live(win: &Value) -> bool {
    // Python bool is an int: True checks the nonexistent /proc/True, False stays.
    if !win.is_object() || win["kitty_pid"] == true {
        return false;
    }
    match win["kitty_pid"].as_u64() {
        Some(pid) if pid > 0 => Path::new(&format!("/proc/{pid}")).exists(),
        _ => true,
    }
}

fn main() -> ExitCode {
    if std::env::args_os()
        .nth(1)
        .is_some_and(|a| a == "--kirx-abi")
    {
        println!("tabs-1");
        return ExitCode::SUCCESS;
    }
    // No output before fallback. Python can also handle e.g. unpaired surrogate escapes.
    let Some(root) = directory() else {
        return ExitCode::from(75);
    };
    let bytes = snapshot(&root.join("tabs.json")).unwrap_or_default();
    // Python preserves arbitrary-size integers and parses integer -0 as 0.
    // serde_json may convert either to floats. Defer those uncommon documents.
    if bytes
        .split(|b| b.is_ascii_whitespace() || b"[]{}:,".contains(b))
        .any(|token| {
            token == b"-0"
                || (token.len() >= 19 && token.iter().all(|b| b.is_ascii_digit() || *b == b'-'))
        })
    {
        return ExitCode::from(75);
    }
    let mut doc = if bytes.is_empty() {
        Value::Null
    } else if let Ok(value) = from_slice(&bytes) {
        value
    } else {
        return ExitCode::from(75);
    };
    let mut result = json!({"version": 1, "windows": []});
    if let Some(windows) = doc.get_mut("windows").and_then(Value::as_array_mut) {
        windows.retain(live);
        result["windows"] = Value::Array(std::mem::take(windows));
    }
    // 75 asks for Python and means nothing was printed. This one may have printed a part.
    let mut out = io::stdout().lock();
    match out
        .write_all(pretty(&result).as_bytes())
        .and_then(|()| out.flush())
    {
        Ok(()) => ExitCode::SUCCESS,
        Err(_) => ExitCode::from(74),
    }
}
