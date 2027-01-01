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
    os::fd::AsRawFd,
    os::unix::{
        ffi::{OsStrExt, OsStringExt},
        fs::{DirBuilderExt, FileExt, MetadataExt, OpenOptionsExt},
        net::UnixStream,
        process::CommandExt,
    },
    path::{Path, PathBuf},
    process::Command,
    time::{Duration, Instant},
};

/// The session every kept tab goes to. A full one gets a second with the same name.
const SESSION: &str = "kirX";
/// One line for the person, printed by the new terminal before its shell.
const NOTE: &str = "KIRX_NOTE";
/// Everything up to the new terminal. A server on this computer needs about 10 ms, and a busy computer a few hundred.
const PATIENCE: Duration = Duration::from_millis(800);
/// The same for a program that already runs there: nothing that opens instead is as good.
const FAITH: Duration = Duration::from_secs(8);
/// For a server that is itself only starting, as after a login: it takes connections before it answers them.
const STARTING: Duration = Duration::from_secs(3);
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
    was: Option<Was>,
    /// The command is the person's shell.
    shell: bool,
    command: Vec<OsString>,
}
/// The terminal a pane showed before: its id, and its first program, which tells whether it is still the same one.
struct Was {
    block: String,
    pid: u32,
    start: u64,
}
impl Was {
    fn parse(s: &str) -> Option<Self> {
        let mut parts = s.split(':');
        let was = Was {
            block: parts.next().filter(|b| plain_id(b))?.into(),
            pid: parts.next()?.parse().ok()?,
            start: parts.next()?.parse().ok()?,
        };
        parts.next().is_none().then_some(was)
    }
    fn alive(&self) -> bool {
        started(self.pid) == Some(self.start)
    }
}
fn plain_id(s: &str) -> bool {
    !s.is_empty() && s.len() <= 64 && s.bytes().all(|b| b.is_ascii_alphanumeric() || b == b'-')
}

fn options(args: impl Iterator<Item = OsString>) -> Option<Keep> {
    let mut args = args;
    let mut keep = Keep::default();
    while let Some(arg) = args.next() {
        match arg.to_str()? {
            "--" => {
                keep.command = args.collect();
                break;
            }
            "-S" => keep.server = Some(args.next()?.into_string().ok()?),
            "--shell" => keep.shell = true,
            "--was" => keep.was = Some(Was::parse(args.next()?.to_str()?)?),
            _ => return None,
        }
    }
    keep.shell |= keep.command.is_empty();
    Some(keep)
}

/// A private folder of this account in memory, or nothing.
fn runtime_dir(name: &str) -> Option<PathBuf> {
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

fn write_private(path: &Path, bytes: &[u8]) -> std::io::Result<()> {
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(path)?;
    file.write_all(bytes)
}

/// The folder, the command and this tab's environment, each ended by a zero byte.
fn hand_over(command: &[OsString], note: &str) -> Option<PathBuf> {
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
    if !note.is_empty() {
        put(&[OsStr::new(NOTE), OsStr::new("="), OsStr::new(note)]);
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

fn say(note: &str) {
    println!("{note}");
}

/// Run the command here, as an ordinary tab does.
pub fn ordinary(command: &[OsString]) -> ! {
    let mut run = program(command);
    let error = run.exec();
    if command.is_empty() {
        let shell = env::var_os("SHELL")
            .filter(|s| !s.is_empty())
            .unwrap_or("/bin/sh".into());
        let _ = Command::new(shell).exec();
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
        if let Some(note) = bytes.strip_prefix(b"KIRX_NOTE=") {
            say(&String::from_utf8_lossy(note));
        } else if let Some(i) = memchr::memchr(b'=', bytes).filter(|&i| i > 0) {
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
    run.env("PWD", &cwd);
    let error = run.exec();
    eprintln!("kirx: {}: {error}", run.get_program().to_string_lossy());
    ordinary(&[])
}

/// When a process started: with its number, one process and never another.
fn started(pid: u32) -> Option<u64> {
    let stat = fs::read(format!("/proc/{pid}/stat")).ok()?;
    let tail = &stat[memchr::memrchr(b')', &stat)? + 2..];
    let mut fields = std::str::from_utf8(tail).ok()?.split(' ');
    let dead = matches!(fields.next()?, "Z" | "X");
    fields.nth(18)?.parse().ok().filter(|_| !dead)
}

/// Is this server only starting? It is when the process behind the socket is a Rex less than ten seconds old, or a
/// service manager that keeps the socket for one.
fn starting(endpoint: &Endpoint) -> bool {
    let Endpoint::Unix(path) = endpoint else {
        return false;
    };
    let Ok(socket) = UnixStream::connect(path) else {
        return false;
    };
    // SAFETY: a plain structure, its true size, and a descriptor that lives until the end of this function.
    let mut peer: libc::ucred = unsafe { std::mem::zeroed() };
    let mut size = size_of::<libc::ucred>() as libc::socklen_t;
    let (level, option) = (libc::SOL_SOCKET, libc::SO_PEERCRED);
    let to = (&raw mut peer).cast();
    if unsafe { libc::getsockopt(socket.as_raw_fd(), level, option, to, &mut size) } != 0 {
        return false;
    }
    let uptime = fs::read_to_string("/proc/uptime").unwrap_or_default();
    let Some(now) = uptime.split('.').next().and_then(|s| s.parse().ok()) else {
        return false;
    };
    // SAFETY: only reads a number.
    let ticks = unsafe { libc::sysconf(libc::_SC_CLK_TCK) } as u64;
    let young = |pid: u32| {
        let name = fs::read(format!("/proc/{pid}/comm")).unwrap_or_default();
        name == b"rex\n" && started(pid).is_some_and(|t| u64::saturating_sub(now, t / ticks) < 10)
    };
    let pid = peer.pid as u32;
    if fs::read(format!("/proc/{pid}/comm")).is_ok_and(|name| name == b"systemd\n") {
        let all = fs::read_to_string(format!("/proc/{pid}/task/{pid}/children"));
        let all = all.unwrap_or_default();
        return all.split(' ').filter_map(|p| p.parse().ok()).any(young);
    }
    young(pid)
}

/// The file `views/<block>`: who shows a kept terminal, and what runs in it. The viewer holds a lock on it as long as it
/// lives, however it ends, so an unlocked file is a terminal that runs without a window. kittymux_kept.py reads it.
pub struct View {
    file: fs::File,
    path: PathBuf,
    server: String,
    session: String,
    block: String,
    pid: u32,
    start: u64,
    cwd: Option<PathBuf>,
}
impl View {
    /// The file when nobody else shows this block.
    fn take(block: &str, new: bool) -> Option<(fs::File, PathBuf)> {
        let id = block.rsplit(':').next().filter(|b| plain_id(b))?;
        let path = runtime_dir("views")?.join(id);
        let file = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(new)
            .truncate(false)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&path)
            .ok()?;
        // A record lock, because others can ask for it without taking it for a moment (kittymux_kept.py does).
        let mut lock: libc::flock = unsafe { std::mem::zeroed() };
        lock.l_type = libc::F_WRLCK as _;
        lock.l_whence = libc::SEEK_SET as _;
        // SAFETY: the descriptor is ours and open, and the structure is complete: the whole file.
        (unsafe { libc::fcntl(file.as_raw_fd(), libc::F_SETLK, &lock) } == 0)
            .then_some((file, path))
    }
    fn new(made: &Made, server: &str) -> Option<Self> {
        let (file, path) = Self::take(&made.block, true)?;
        Some(View {
            file,
            path,
            server: server.into(),
            session: made.session.clone(),
            block: made.block.clone(),
            pid: 0,
            start: 0,
            cwd: None,
        })
    }
    /// The terminal's first program, each time a picture of it arrives. False when it is not the one we showed before.
    pub fn shows(&mut self, process: &Value, out: &mut crate::output::Output) -> Result<bool> {
        let pid = process["child"]["pid"].as_u64().unwrap_or(0) as u32;
        if self.pid != 0 && pid != self.pid && !self.alive() {
            return Ok(false);
        }
        self.pid = pid;
        self.start = started(pid).unwrap_or(0);
        let mut text = format!(
            "BLOCK={}\nSESSION={}\nSERVER={}\nPID={pid}\nSTART={}\nVIEWER={}\n",
            self.block,
            self.session,
            self.server,
            self.start,
            std::process::id()
        );
        // Programs in the terminal know the kitty they were started in. This says which pane shows them now.
        for name in [
            "KITTY_WINDOW_ID",
            "KITTY_PID",
            "KITTY_LISTEN_ON",
            "KITTY_PUBLIC_KEY",
        ] {
            if let Ok(value) = env::var(name) {
                text.push_str(&format!("{name}={value}\n"));
            }
        }
        let wrote = self.file.write_all_at(text.as_bytes(), 0);
        if wrote
            .and_then(|_| self.file.set_len(text.len() as u64))
            .is_err()
        {
            self.pid = 0;
        }
        let id = self.block.rsplit(':').next().unwrap_or_default();
        let value = format!("{id}:{pid}:{}", self.start);
        out.write(kirx_kitty::user_var("kittymux_kept", value.as_bytes()).as_bytes())?;
        Ok(true)
    }
    pub fn alive(&self) -> bool {
        self.pid != 0 && started(self.pid) == Some(self.start)
    }
    /// Where the program is, as long as it can be asked.
    pub fn look(&mut self) {
        let cwd = fs::read_link(format!("/proc/{}/cwd", self.pid)).ok();
        self.cwd = cwd.filter(|_| self.alive()).or(self.cwd.take());
    }
}

fn resting(endpoint: &str) -> Option<PathBuf> {
    let digest = sha1_smol::Sha1::from(endpoint).digest().to_string();
    Some(runtime_dir("unwell")?.join(&digest[..16]))
}

struct Made {
    session: String,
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
    /// The same terminal again, if it still runs and nobody shows it.
    /// Otherwise `note` is what to say about it.
    fn again(&mut self, was: &Was, note: &mut &str) -> Option<View> {
        let known = runtime_dir("views")?.join(&was.block).exists();
        if !known {
            *note = OVER; // closed on purpose, or the computer started again since
        }
        let (mut file, path) = View::take(&was.block, false)?;
        // Through this one descriptor: closing any other one of the same file would give up the lock.
        let mut text = String::new();
        file.read_to_string(&mut text).ok()?;
        let line = |name: &str| {
            let value = text
                .lines()
                .find_map(|l| l.strip_prefix(name)?.strip_prefix('='));
            value.map(str::to_owned)
        };
        let made = Made {
            session: line("SESSION")?,
            block: line("BLOCK")?,
        };
        if !was.alive() {
            let _ = fs::remove_file(&path);
            *note = ENDED;
            // Rex brings its terminals back after a restart, each with a new shell. This pane gets its own.
            let _ = self.call("session.attach", json!({"session_id":made.session}));
            let _ = self.call(
                "block.close",
                json!({"session_id":made.session,"block_id":made.block}),
            );
            return None;
        }
        let view = self
            .call("session.attach", json!({"session_id":made.session}))
            .ok()?;
        rows(&view["view"]["windows"])
            .iter()
            .flat_map(|w| rows(&w["layers"]))
            .flat_map(|l| rows(&l["blocks"]))
            .find(|b| b["creator_name"] == TERM && matches(b, "block_id", &made.block))?;
        let view = View {
            file,
            path,
            server: line("SERVER")?,
            session: made.session.clone(),
            block: made.block.clone(),
            pid: was.pid,
            start: was.start,
            cwd: None,
        };
        Some(view)
    }
    /// A new terminal. `key` makes the same request safe to send twice.
    fn terminal(&mut self, layout: &Value, label: &str, key: &str) -> Result<Made> {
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
                        "window_label":label,"idempotency_key":key}),
                    )
                });
            match made {
                Ok(made) => {
                    return Ok(Made {
                        session: text(&id)?,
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
fn make(keep: &Keep, endpoint: &Endpoint, server: &str, cli: &str, note: &str) -> Result<View> {
    let runs = keep.was.as_ref().is_some_and(Was::alive);
    HURRY.set(Some(Instant::now() + if runs { FAITH } else { PATIENCE }));
    let open = || Control::open(endpoint, None, &Value::Null).map(|(control, _)| Server(control));
    let mut rex = match open() {
        Err(Error::Io(_) | Error::Closed(_)) if starting(endpoint) => {
            HURRY.set(Some(Instant::now() + STARTING));
            open()?
        }
        rex => rex?,
    };
    let mut note = note;
    if let Some(was) = &keep.was {
        let mut over = "";
        if let Some(view) = rex.again(was, &mut over) {
            rex.0.ws.close();
            return Ok(view);
        }
        if keep.shell && note.is_empty() {
            note = over; // an agent's own prompt says it
        }
    }
    let start =
        hand_over(&keep.command, note).ok_or(Error::Protocol("no private runtime folder"))?;
    let exe = env::current_exe()?;
    let cwd = env::current_dir()?;
    let mut options = json!({
        "shell": "none",
        "command": [exe.to_string_lossy(), cli, "rex", "shell", start.to_string_lossy()],
        "cwd": cwd.to_string_lossy(),
        "exit": {"on_completion": true, "quick_exit_threshold_ms": 0},
    });
    if let Ok(size) = crate::tty::size() {
        if size.columns > 0 && size.rows > 0 {
            options["size"] = size.json();
        }
    }
    let layout = json!({"block":{"flavor":"com.superlogical.terminal.shell","options":options}});
    let label = cwd.file_name().unwrap_or(OsStr::new("/")).to_string_lossy();
    let label: String = label.chars().take(60).collect();
    let key = start.to_string_lossy();
    let key = key.rsplit('/').next().unwrap_or_default();
    let mut made = rex.terminal(&layout, &label, key);
    // Only the new terminal and we remove this file. Who finds it gone knows that the command runs there.
    if made.is_err() && fs::remove_file(&start).is_err() {
        HURRY.set(None);
        made = open().and_then(|mut rex| rex.terminal(&layout, &label, key));
        if made.is_err() {
            say("Rex started this and then stopped answering. Look for it under Still running.");
            ordinary(&[]);
        }
    }
    rex.0.ws.close();
    // It runs: a pane that cannot write its file is still that pane.
    let made = made?;
    View::new(&made, server).ok_or_else(|| {
        say("Rex started this, but kirX could not show it. Look for it under Still running.");
        ordinary(&[])
    })
}

const ENDED: &str = "Rex stopped. What ran here has ended.";
const RUNS: &str = "Rex does not answer. What ran here goes on, and is listed under Still running.";
const OVER: &str = "What ran here has ended.";

/// An ordinary pane after all, which says what became of the one it stands for.
fn without_rex(keep: &Keep, note: &str) -> ! {
    if keep.was.as_ref().is_some_and(Was::alive) {
        say(RUNS);
        ordinary(&[]) // never the command: it would be there twice
    }
    if !note.is_empty() {
        say(note);
    } else if keep.shell && keep.was.is_some() {
        say(OVER);
    }
    ordinary(&keep.command)
}

/// `cli` is the path of bin/kittymux, which everything that reads a command line expects to see.
pub fn keep(cli: String, args: impl Iterator<Item = OsString>) -> ! {
    let Some(mut keep) = options(args) else {
        eprintln!(
            "usage: kirx rex keep [-S SERVER] [--was BLOCK:PID:START] [--shell] [-- COMMAND…]"
        );
        std::process::exit(2)
    };
    let server = keep.server.clone().unwrap_or_else(default_socket);
    let rest = resting(&server);
    let recent = rest
        .as_ref()
        .filter(|p| !fs::read_to_string(p).is_ok_and(|why| why.contains("ConnectionRefused")))
        .and_then(|p| fs::metadata(p).ok()?.modified().ok()?.elapsed().ok());
    let endpoint = || match Endpoint::parse(&server) {
        Ok(e @ Endpoint::Unix(_)) => Some(e),
        _ => None,
    };
    let runs = keep.was.as_ref().is_some_and(Was::alive);
    let rested = recent.is_none_or(|t| t > REST);
    let Some(mut to) = endpoint().filter(|_| rested || runs) else {
        without_rex(&keep, "")
    };
    let mut note = "";
    loop {
        let view = match make(&keep, &to, &server, &cli, note) {
            Ok(view) => view,
            Err(err) => {
                if let Some(rest) = rest {
                    let _ = fs::remove_file(&rest);
                    let _ = write_private(&rest, format!("{err:?}").as_bytes());
                }
                without_rex(&keep, note)
            }
        };
        HURRY.set(None);
        let path = view.path.clone();
        let (view, result) = crate::show(to, view);
        let (Some(view), Err(Error::Gone)) = (view, &result) else {
            if result.is_ok() {
                let _ = fs::remove_file(path);
            }
            std::process::exit(0)
        };
        // The server went away and took the program with it. The pane stays what it was: a shell, in the same folder.
        note = ENDED;
        let cwd = view.cwd.clone();
        keep.was = Some(view.was()); // a server that is back has an empty one in its place: `again` closes it
        if !keep.shell {
            keep.command.clear();
        }
        if let Some(cwd) = cwd {
            let _ = env::set_current_dir(cwd);
        }
        to = endpoint().unwrap();
    }
}

/// What a view says of itself.
impl View {
    pub fn target(&self) -> Value {
        json!({"session_id":self.session,"block_id":self.block})
    }
    fn was(self) -> Was {
        Was {
            block: self.block,
            pid: self.pid,
            start: self.start,
        }
    }
}

#[test]
fn only_a_terminal_we_wrote_down() {
    let was = Was::parse("0a1b2c3d-0000-4000-8000-000000000001:12:345").unwrap();
    assert_eq!((was.pid, was.start), (12, 345));
    for bad in ["", "a:1", "a:b:1", "../x:1:2", "a:1:2:3", ":1:2"] {
        assert!(Was::parse(bad).is_none(), "{bad}");
    }
    let me = std::process::id();
    assert!(started(me).is_some() && started(u32::MAX).is_none());
}
