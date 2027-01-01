//! A tab that lives in Rex: make a terminal on this computer's server, then become its viewer.
//!
//! kitty starts `kirx rex keep [--] COMMAND` where it would have started the command. Nothing here may be slower or
//! louder than that: a server that is missing, broken or too different gets a moment, and then the command simply
//! runs here as in any tab. The environment crosses in a file only this account can read, which the terminal removes
//! as its first act. Given to Rex as an option, it would be written to disk with the session.
use crate::{
    control::{matches, rows, Control, Heard, TERM},
    deadline, default_socket,
    wire::Endpoint,
    Error, Result, HURRY,
};
use serde_json::{json, Value};
use std::{
    env,
    ffi::{OsStr, OsString},
    fs,
    io::{Read, Write},
    os::unix::{
        ffi::{OsStrExt, OsStringExt},
        fs::{DirBuilderExt, MetadataExt, OpenOptionsExt},
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, Instant},
};

/// The session every kept tab goes to. A full one gets a second with the same name.
pub const SESSION: &str = "kirX";
/// Set for the viewer: the session its block is in. Also how the viewer knows it stands in for an ordinary tab.
pub const KEPT: &str = "KIRX_KEPT";
/// Everything up to the new terminal. A server on this computer needs about 10 ms.
const PATIENCE: Duration = Duration::from_millis(400);
/// After a failure nobody waits again for this long. `kirx` clears it when the server answers.
const REST: Duration = Duration::from_secs(60);
/// What Rex sets for its own terminals and a program should still see.
const REX: [&str; 5] = [
    "REX_BLOCK",
    "REX_SERVER",
    "REX_BIN_DIR",
    "OSC7577_TOKEN",
    "REX_AUTOSTART",
];

#[derive(Default)]
struct Keep {
    server: Option<String>,
    block: Option<String>,
    beside: Option<String>,
    down: bool,
    agent: String,
    label: String,
    command: Vec<OsString>,
}

fn options(args: impl Iterator<Item = OsString>) -> Option<Keep> {
    let mut args = args;
    let mut keep = Keep::default();
    while let Some(arg) = args.next() {
        let mut value = || args.next()?.into_string().ok();
        match arg.to_str()? {
            "--" => {
                keep.command = args.collect();
                break;
            }
            "-S" => keep.server = Some(value()?),
            "--block" => keep.block = Some(value()?),
            "--beside" => keep.beside = Some(value()?),
            "--down" => keep.down = true,
            "--agent" => keep.agent = value()?,
            "--label" => keep.label = value()?,
            _ => return None,
        }
    }
    Some(keep)
}

/// A private folder of this account in memory, or nothing.
pub fn runtime_dir(name: &str) -> Option<PathBuf> {
    let base = PathBuf::from(env::var_os("XDG_RUNTIME_DIR").filter(|v| !v.is_empty())?);
    let dir = base.join("kirx").join(name);
    fs::DirBuilder::new()
        .recursive(true)
        .mode(0o700)
        .create(&dir)
        .ok()?;
    let info = fs::symlink_metadata(&dir).ok()?;
    // SAFETY: getuid only reads an id of this process.
    (info.is_dir() && info.uid() == unsafe { libc::getuid() } && info.mode() & 0o077 == 0)
        .then_some(dir)
}

pub fn write_private(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    file.write_all(bytes)
}

/// The folder, the command and this tab's environment, each ended by a zero byte.
fn hand_over(command: &[OsString]) -> Option<PathBuf> {
    let mut body = Vec::new();
    let mut put = |parts: &[&OsStr]| {
        for part in parts {
            body.extend(part.as_bytes());
        }
        body.push(0);
    };
    put(&[env::current_dir().ok()?.as_os_str()]);
    put(&[OsStr::new(&command.len().to_string())]);
    for arg in command {
        put(&[arg]);
    }
    for (name, value) in env::vars_os() {
        put(&[&name, OsStr::new("="), &value]);
    }
    let mut raw = [0; 12];
    fs::File::open("/dev/urandom")
        .ok()?
        .read_exact(&mut raw)
        .ok()?;
    let name: String = raw.iter().map(|b| format!("{b:02x}")).collect();
    let path = runtime_dir("start")?.join(name);
    write_private(&path, &body).ok()?;
    Some(path)
}

fn program(command: &[OsString]) -> Command {
    let (name, args) = match command.split_first() {
        Some((name, args)) => (name.clone(), args.to_vec()),
        // kitty adds its shell integration to a shell it starts itself. Here its own helper does that.
        None => (
            "kitten".into(),
            vec!["run-shell".into(), "--inject-self-onto-path=never".into()],
        ),
    };
    let mut program = Command::new(name);
    program.args(args);
    program
}

/// Run the command here, as an ordinary tab does.
pub fn ordinary(command: &[OsString]) -> ! {
    let mut run = program(command);
    let error = run.env_remove(KEPT).exec();
    if command.is_empty() {
        let shell = env::var_os("SHELL")
            .filter(|s| !s.is_empty())
            .unwrap_or("/bin/sh".into());
        let _ = Command::new(shell).env_remove(KEPT).exec();
    }
    eprintln!("kirx: {}: {error}", run.get_program().to_string_lossy());
    std::process::exit(127)
}

/// The first program of a kept terminal: take over the tab's folder and environment, and become its command.
pub fn shell(path: Option<OsString>) -> ! {
    let body = path.and_then(|path| {
        let body = fs::read(&path).ok()?;
        let _ = fs::remove_file(&path);
        Some(body)
    });
    let Some(body) = body else {
        std::process::exit(0) // whoever asked for this terminal gave up, and ran the command itself
    };
    let mut parts = body
        .split(|b| *b == 0)
        .map(|p| OsString::from_vec(p.to_vec()));
    let cwd = parts.next().unwrap_or_default();
    let count = parts
        .next()
        .and_then(|n| n.to_str()?.parse().ok())
        .unwrap_or(0);
    let command: Vec<_> = parts.by_ref().take(count).collect();
    let _ = env::set_current_dir(&cwd);
    let mut run = program(&command);
    run.env_clear();
    for pair in parts {
        let bytes = pair.as_bytes();
        if let Some(i) = memchr::memchr(b'=', bytes).filter(|&i| i > 0) {
            run.env(
                OsStr::from_bytes(&bytes[..i]),
                OsStr::from_bytes(&bytes[i + 1..]),
            );
        }
    }
    for name in REX {
        match env::var_os(name) {
            Some(value) => run.env(name, value),
            None => run.env_remove(name),
        };
    }
    run.env_remove(KEPT).env("PWD", &cwd);
    let error = run.exec();
    eprintln!("kirx: {}: {error}", run.get_program().to_string_lossy());
    ordinary(&[])
}

/// Programs in a kept terminal know the kitty they were started in. This says which pane shows them now.
pub fn viewed_here(block: &str) {
    let names = [
        "KITTY_WINDOW_ID",
        "KITTY_PID",
        "KITTY_LISTEN_ON",
        "KITTY_PUBLIC_KEY",
    ];
    let lines: String = names
        .iter()
        .filter_map(|n| Some(format!("{n}={}\n", env::var(n).ok()?)))
        .collect();
    let id = block.rsplit(':').next().unwrap_or_default();
    if let Some(dir) = runtime_dir("views").filter(|_| !id.is_empty() && !id.contains('/')) {
        let (path, new) = (
            dir.join(id),
            dir.join(format!(".{id}.{}", std::process::id())),
        );
        if write_private(&new, lines.as_bytes()).is_ok() {
            let _ = fs::rename(new, path);
        }
    }
}

fn resting(endpoint: &str) -> Option<PathBuf> {
    let digest = sha1_smol::Sha1::from(endpoint).digest().to_string();
    Some(runtime_dir("unwell")?.join(&digest[..16]))
}

struct Made {
    session: String,
    window: String,
    block: String,
}
fn text(value: &Value) -> Result<String> {
    value
        .as_str()
        .map(str::to_owned)
        .ok_or(Error::Protocol("invalid Rex result"))
}

struct Server(Control);
impl Server {
    fn call(&mut self, method: &'static str, payload: Value) -> Result<Value> {
        let id = self.0.ask(method, payload)?;
        loop {
            if let Heard::Answer(answer) = self.0.hear(&id, method, deadline())? {
                return Ok(answer);
            }
        }
    }
    /// The window a block is in, when the block is alive.
    fn find(&mut self, block: &str) -> Result<Option<Made>> {
        let list = self.call("session.list", json!({}))?;
        for session in rows(&list["sessions"]) {
            let view = self.call(
                "session.attach",
                json!({"session_id":session["session_id"]}),
            )?;
            for window in rows(&view["view"]["windows"]) {
                let mut blocks = rows(&window["layers"])
                    .iter()
                    .flat_map(|l| rows(&l["blocks"]));
                if blocks.any(|b| b["creator_name"] == TERM && matches(b, "block_id", block)) {
                    return Ok(Some(Made {
                        session: text(&session["session_id"])?,
                        window: text(&window["window_id"])?,
                        block: block.into(),
                    }));
                }
            }
        }
        Ok(None)
    }
    /// A new terminal. `key` makes the same request safe to send twice.
    fn terminal(&mut self, keep: &Keep, layout: &Value, key: &str) -> Result<Made> {
        let anchor = match &keep.beside {
            Some(block) => self.find(block)?,
            None => None,
        };
        if let Some(Made {
            session,
            window,
            block,
        }) = anchor
        {
            let direction = if keep.down { "vertical" } else { "horizontal" };
            let made = self.call(
                "session.new_split",
                json!({"session_id":session,"anchor_id":block,"side":"after","layout":layout,
                    "direction":direction,"idempotency_key":key}),
            );
            match made {
                Ok(made) => {
                    return Ok(Made {
                        session,
                        window,
                        block: text(&made["block_ids"][0])?,
                    })
                }
                Err(Error::Declined(..)) => (), // it is full: a window of its own looks the same here
                Err(err) => return Err(err),
            }
        }
        let list = self.call("session.list", json!({}))?;
        let sessions = rows(&list["sessions"]);
        let ours = sessions.iter().filter(|s| s["label"] == SESSION);
        let mut ours: Vec<_> = ours.map(|s| s["session_id"].clone()).collect();
        ours.push(Value::Null);
        for id in ours {
            let id = if id.is_null() {
                // Two tabs that open at once make one session between them.
                let share = format!("kirx-session-{}", sessions.len());
                let made = self.call(
                    "session.create",
                    json!({"label":SESSION,"idempotency_key":share}),
                )?;
                made["session_id"].clone()
            } else {
                id
            };
            let made = self
                .call("session.attach", json!({"session_id":id}))
                .and_then(|_| {
                    self.call(
                        "session.new_window",
                        json!({"session_id":id,"layout":layout,"focus":true,
                        "window_label":keep.label,"idempotency_key":key}),
                    )
                });
            match made {
                Ok(made) => {
                    return Ok(Made {
                        session: text(&id)?,
                        window: text(&made["window_id"])?,
                        block: text(&made["block_ids"][0])?,
                    })
                }
                Err(Error::Declined(..)) => continue, // full, or just closed
                Err(err) => return Err(err),
            }
        }
        Err(Error::Protocol("Rex has no room for another terminal"))
    }
}

/// The terminal to show. An error means the command has not been started and never will be.
fn make(keep: &Keep, endpoint: &Endpoint, cli: &str) -> Result<Made> {
    HURRY.set(Some(Instant::now() + PATIENCE));
    let open = || Control::open(endpoint, None, &Value::Null).map(|(control, _)| Server(control));
    let mut server = open()?;
    if let Some(block) = &keep.block {
        if let Some(made) = server.find(block)? {
            return Ok(made);
        }
    }
    let start = hand_over(&keep.command).ok_or(Error::Protocol("no private runtime folder"))?;
    let exe = env::current_exe()?;
    let mut options = json!({
        "shell": "none",
        "command": [exe.to_string_lossy(), cli, "rex", "shell", start.to_string_lossy()],
        "cwd": env::current_dir()?.to_string_lossy(),
        "env": {"KIRX_TAB": "1"},
        "exit": {"on_completion": true, "quick_exit_threshold_ms": 0},
    });
    if let Ok(size) = crate::tty::size() {
        options["size"] = size.json();
    }
    let layout = json!({"block":{"flavor":"com.superlogical.terminal.shell","options":options}});
    let key = start.to_string_lossy();
    let key = key.rsplit('/').next().unwrap_or_default();
    let mut made = server.terminal(keep, &layout, key);
    // Only the new terminal and we remove this file. Who finds it gone knows that the command runs there.
    if made.is_err() && fs::remove_file(&start).is_err() {
        HURRY.set(None);
        made = open().and_then(|mut server| server.terminal(keep, &layout, key));
        if made.is_err() {
            eprintln!(
                "Rex started this and then stopped answering. Look for it under Still running."
            );
            ordinary(&[]);
        }
    }
    server.0.ws.close();
    made
}

/// `cli` is the path of bin/kittymux, which everything that reads a command line expects to see.
pub fn keep(cli: String, args: impl Iterator<Item = OsString>) -> ! {
    let Some(mut keep) = options(args) else {
        eprintln!("usage: kirx rex keep [-S SERVER] [--block ID] [--beside ID [--down]] [--agent NAME] [--label TEXT] [-- COMMAND…]");
        std::process::exit(2)
    };
    if keep.label.is_empty() {
        let cwd = env::current_dir().unwrap_or_default();
        keep.label = cwd
            .file_name()
            .unwrap_or(OsStr::new("/"))
            .to_string_lossy()
            .chars()
            .take(60)
            .collect();
    }
    let server = keep.server.clone().unwrap_or_else(default_socket);
    let rest = resting(&server);
    let recent = rest
        .as_ref()
        .and_then(|p| fs::metadata(p).ok()?.modified().ok()?.elapsed().ok());
    let endpoint = match Endpoint::parse(&server) {
        Ok(e @ Endpoint::Unix(_)) if recent.is_none_or(|t| t > REST) => e,
        _ => ordinary(&keep.command),
    };
    let made = match make(&keep, &endpoint, &cli) {
        Ok(made) => made,
        Err(err) => {
            if let Some(rest) = rest {
                let _ = fs::remove_file(&rest);
                let _ = write_private(&rest, format!("{err:?}").as_bytes());
            }
            ordinary(&keep.command)
        }
    };
    let mut told = String::new();
    for (name, value) in [
        ("kittymux_rex_session", made.session.as_str()),
        ("kittymux_rex_window", &made.window),
        ("kittymux_rex_server", &server),
        ("kittymux_rex_agent", &keep.agent),
        ("kittymux_rex_kept", "1"),
        ("kittymux_rex_block", &made.block),
    ] {
        told.push_str(&kirx_kitty::user_var(name, value.as_bytes()));
    }
    let _ = std::io::stdout().write_all(told.as_bytes());
    let _ = std::io::stdout().flush();
    // The viewer's own command line says what it shows, as with every other Rex pane.
    let exe =
        env::current_exe().unwrap_or_else(|_| env::args_os().next().unwrap_or_default().into());
    let _ = Command::new(exe)
        .args([
            cli.as_str(),
            "rex",
            "attach",
            "-S",
            &server,
            "--",
            &made.block,
        ])
        .env(KEPT, &made.session)
        .exec();
    ordinary(&keep.command)
}
