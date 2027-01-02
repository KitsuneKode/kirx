//! Hooks know their caller. Never guess a target or enumerate other sockets.
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    env,
    ffi::OsString,
    fs::{self, OpenOptions},
    io::{self, Write},
    os::unix::{ffi::OsStringExt, fs::MetadataExt},
    path::Path,
    process::{Command, Stdio},
};

pub fn user_var(name: &str, value: &[u8]) -> String {
    format!("\x1b]1337;SetUserVar={name}={}\x07", STANDARD.encode(value))
}

fn osc(vars: &[(&str, &[u8])]) -> String {
    vars.iter().map(|(k, v)| user_var(k, v)).collect()
}

fn nonempty(key: &str) -> Option<String> {
    env::var(key).ok().filter(|v| !v.is_empty())
}

/// The pane to tell. A program kept in Rex outlives the one it was started in: then the one that shows it now, as its viewer
/// wrote it down (lib/kept.sh, with the reasons).
fn pane() -> Option<(String, String)> {
    kept().or_else(|| Some((nonempty("KITTY_LISTEN_ON")?, nonempty("KITTY_WINDOW_ID")?)))
}
fn kept() -> Option<(String, String)> {
    let block = nonempty("REX_BLOCK")?;
    let id = block.rsplit(':').next()?;
    let plain = |c: char| c.is_ascii_alphanumeric() || c == '-';
    if id.is_empty() || !id.chars().all(plain) {
        return None;
    }
    let path = Path::new(&nonempty("XDG_RUNTIME_DIR")?)
        .join("kirx/views")
        .join(id);
    let about = fs::symlink_metadata(&path).ok()?;
    if !about.is_file() || about.uid() != fs::metadata("/proc/self").ok()?.uid() {
        return None;
    }
    let text = fs::read_to_string(path).ok()?;
    let line = |name: &str| {
        text.lines()
            .find_map(|l| l.strip_prefix(name)?.strip_prefix('='))
    };
    let runs = |pid: &str| Path::new("/proc").join(pid).is_dir();
    let own = fs::read_to_string("/proc/self/stat").ok()?;
    let session = own.rsplit(')').next()?.split_whitespace().nth(3)?;
    let ours = line("PID") == Some(session) || !runs(&nonempty("KITTY_PID")?);
    (ours && runs(line("VIEWER")?)).then(|| {
        Some((
            line("KITTY_LISTEN_ON")?.into(),
            line("KITTY_WINDOW_ID")?.into(),
        ))
    })?
}

pub fn deliver(vars: &[(&str, &[u8])], print: bool) {
    if print {
        let _ = io::stdout().write_all(osc(vars).as_bytes());
        return;
    }
    if nonempty("TMUX").is_none()
        && OpenOptions::new()
            .write(true)
            .open("/dev/tty")
            .and_then(|mut tty| tty.write_all(osc(vars).as_bytes()))
            .is_ok()
    {
        return;
    }
    if let Some((socket, id)) = pane() {
        // Leave authenticated and version-specific remote control framing to kitty.
        let _ = Command::new("kitty")
            .args([
                "@",
                "--to",
                &socket,
                "set-user-vars",
                "--match",
                &format!("id:{id}"),
            ])
            .args(
                vars.iter()
                    .map(|(k, v)| OsString::from_vec([k.as_bytes(), b"=", v].concat())),
            )
            .stdin(Stdio::null())
            .stdout(Stdio::null())
            .stderr(Stdio::null())
            .status();
    }
}
