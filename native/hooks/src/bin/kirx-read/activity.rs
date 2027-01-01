//! All-kitty read, never a focus decision. A possible live listing belongs
//! to the Python picker, including socket ownership, titles and timeouts.
use super::inbox;
use kirx_json::{document, dumps, json, Value};
use kirx_state::snapshot;
use std::{
    env, fs,
    os::unix::fs::FileTypeExt,
    path::{Path, PathBuf},
};

fn idle(root: &Path, socket: &Path) -> Option<()> {
    if !socket.metadata().is_ok_and(|m| m.file_type().is_socket()) {
        return Some(());
    }
    let suffix = socket.to_str()?.rsplit('-').next()?;
    if !suffix.is_ascii() {
        return None;
    }
    let pid = if !suffix.is_empty() && suffix.bytes().all(|b| b.is_ascii_digit()) {
        suffix.parse::<u64>().ok()?.to_string()
    } else {
        "None".into()
    };
    let scan = snapshot(&root.join(format!("scan-{pid}.json"))).ok()?;
    if !scan.is_empty() && document(&scan)?.as_object().is_some_and(|v| !v.is_empty()) {
        return None;
    }
    Some(())
}

// The picker visits journal records even without live panes. Preserve
// Python diagnostics on malformed records, but never emit journal argv.
fn check_journal(root: &Path) -> Option<()> {
    let data = snapshot(&root.join("agent-sessions.json")).ok()?;
    if data.is_empty() {
        return Some(());
    }
    let journal = document(&data)?;
    for record in journal["records"].as_object()?.values() {
        if record.get("last").is_some_and(|v| !v.is_number())
            || record.get("cwd").is_some_and(|v| !v.is_string())
        {
            return None;
        }
    }
    Some(())
}

pub fn list(root: &Path) -> Option<String> {
    if let Some(hint) = env::var_os("KITTY_LISTEN_ON") {
        if let Some(path) = hint.to_str()?.strip_prefix("unix:") {
            idle(root, Path::new(path))?;
        }
    }
    let dirs = match env::var_os("KITTYMUX_SOCKET_DIRS").filter(|s| !s.is_empty()) {
        Some(d) => env::split_paths(&d).collect(),
        None => {
            let mut dirs = vec![PathBuf::from("/tmp")];
            if let Some(rt) = env::var_os("XDG_RUNTIME_DIR") {
                dirs.push(rt.into());
            }
            dirs
        }
    };
    for dir in dirs {
        if !dir.is_dir() {
            continue;
        }
        if dir.to_str()?.contains(['*', '?', '[']) {
            return None;
        }
        for entry in fs::read_dir(dir).ok()? {
            let entry = entry.ok()?;
            if entry
                .file_name()
                .as_encoded_bytes()
                .starts_with(b"mykitty-")
            {
                idle(root, &entry.path())?;
            }
        }
    }
    check_journal(root)?;
    let events = inbox::events(root)?
        .into_iter()
        .filter(|e| e["status"] == "unread")
        .map(
            |e| json!({"id":e["id"],"pid":e["pid"],"w":e["w"],"severity":e["severity"],"t":e["t"]}),
        )
        .collect::<Vec<Value>>();
    Some(dumps(&json!({"windows":[], "events":events}), 0))
}
