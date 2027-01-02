//! A server behind ssh. kittymux_rexssh.py opens and keeps the way there; this only asks it for the socket.
use crate::{tty, Error, Result};
use serde_json::{json, Value};
use std::{
    env,
    fs::File,
    path::Path,
    process::{Command, Stdio},
};

/// Why there is no link: a state of kittymux_rexlink, what only the person can do about it, and one sentence.
#[derive(Debug, Clone, Default)]
pub struct Found {
    pub state: String,
    pub act: String,
    pub why: String,
}
impl Found {
    pub fn lost(why: &str) -> Self {
        Self {
            state: "lost".into(),
            act: String::new(),
            why: why.into(),
        }
    }
    /// Trying again without the person is useless, or would wake a machine that may sleep.
    pub fn waits(&self) -> bool {
        !self.act.is_empty()
    }
    pub fn sleeps(&self) -> bool {
        self.state == "asleep"
    }
}

/// Hold this for as long as the link is needed. The last one to let go lets the machine sleep, some minutes later.
pub fn hold(path: &str) -> Result<File> {
    let file = File::create(Path::new(path).with_extension("use"))?;
    file.lock_shared()?;
    Ok(file)
}

/// The path of the local socket. `ask`: the person is at this terminal, and ssh may put its questions there.
pub fn open(address: &str, ask: bool) -> Result<String> {
    find(address, ask, "").map(|found| found.0)
}

/// The same, and the session and block of this name when the link knows them: that saves asking the far machine.
pub fn find(address: &str, ask: bool, name: &str) -> Result<(String, Option<Value>)> {
    let cli = env::args().nth(1).unwrap_or_default();
    let helper = Path::new(&cli).with_file_name("../python/kittymux_rexssh.py");
    let mut command = Command::new("python3");
    command.arg(helper).arg(address);
    command
        .arg(if ask { "ask" } else { "quiet" })
        .arg(name)
        .arg("partial");
    if ask {
        command.stdin(Stdio::inherit());
    }
    let out = command.stderr(Stdio::null()).output()?;
    let said = String::from_utf8_lossy(&out.stdout);
    let said = said.trim_end_matches('\n');
    if out.status.success() {
        let mut parts = said.split('\t');
        let path = parts.next().unwrap_or_default().into();
        let target = parts
            .next()
            .zip(parts.next())
            .filter(|(s, _)| !s.is_empty());
        let target = target.map(|(s, b)| json!({"session_id":s,"block_id":b}));
        return Ok((path, target));
    }
    let mut parts = said.splitn(3, '\t').map(tty::plain);
    match (parts.next(), parts.next(), parts.next()) {
        (Some(state), Some(act), Some(why)) => Err(Error::Link(Found { state, act, why })),
        _ => Err(Error::Link(Found::lost("The link did not start."))),
    }
}
