//! Hooks know their caller. Never guess a target or enumerate other sockets.
use base64::{engine::general_purpose::STANDARD, Engine};
use std::{
    env,
    ffi::OsString,
    fs::OpenOptions,
    io::{self, Write},
    os::unix::ffi::OsStringExt,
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
    if let (Some(socket), Some(id)) = (nonempty("KITTY_LISTEN_ON"), nonempty("KITTY_WINDOW_ID")) {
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
