//! A tab that lives in Rex: make a terminal on this computer's server, then become its viewer.
//!
//! kitty starts `kirx rex keep [--] COMMAND` where it would have started the command. Nothing here may be slower or
//! louder than that: a server that is missing, broken or too different gets a moment, and then the command simply
//! runs here as in any tab.
//!
//! Who starts the command is settled by one connection. The new terminal runs `kirx rex shell SOCKET`, which connects to
//! us and waits. Until then nothing has started, and everything that can fail has its turn: the stream is open and the
//! terminal is written down. Then it gets the folder, the command and this tab's environment in one piece and becomes the
//! command. If it does not get all of it, it ends, and the command runs here. Nothing of this is ever in a file.
use crate::{
    control::rows, deadline, default_socket, patience, tty, wire::Endpoint, Client, Error, Result,
    HURRY,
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
        net::{UnixListener, UnixStream},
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
/// Set for the program of a kept terminal: its Rex session. Whoever finds such a program without a file knows it is ours.
const MARK: &str = "KIRX_KEPT";
/// Everything up to the start of the command, whatever goes wrong. A server on this computer needs about 10 ms.
pub const PATIENCE: Duration = Duration::from_millis(800);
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
    /// Show what still runs, and make nothing new: the person turned this off.
    only: bool,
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
            "--only" => keep.only = true,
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

/// Where the new terminal finds us. The file is gone with this.
struct Door {
    socket: UnixListener,
    path: PathBuf,
}
impl Door {
    fn open() -> Option<Self> {
        let mut raw = [0; 12];
        let mut random = fs::File::open("/dev/urandom").ok()?;
        random.read_exact(&mut raw).ok()?;
        let name: String = raw.iter().map(|b| format!("{b:02x}")).collect();
        let path = runtime_dir("start")?.join(name);
        let socket = UnixListener::bind(&path).ok()?;
        Some(Door { socket, path })
    }
    /// The first program of the new terminal, which waits for its command.
    fn answer(&self) -> Result<(UnixStream, u32)> {
        loop {
            tty::readable(self.socket.as_raw_fd(), deadline())?;
            let (guest, _) = self.socket.accept()?;
            // SAFETY: getuid only reads an id of this process.
            if let Some(peer) = peer(&guest).filter(|p| p.uid == unsafe { libc::getuid() }) {
                guest.set_write_timeout(Some(patience()))?;
                return Ok((guest, peer.pid as u32));
            }
        }
    }
}
impl Drop for Door {
    fn drop(&mut self) {
        let _ = fs::remove_file(&self.path);
    }
}
fn peer(socket: &UnixStream) -> Option<libc::ucred> {
    // SAFETY: a plain structure, its true size, and a descriptor that lives until the end of this function.
    let mut peer: libc::ucred = unsafe { std::mem::zeroed() };
    let mut size = size_of::<libc::ucred>() as libc::socklen_t;
    let (level, option) = (libc::SOL_SOCKET, libc::SO_PEERCRED);
    let to = (&raw mut peer).cast();
    (unsafe { libc::getsockopt(socket.as_raw_fd(), level, option, to, &mut size) } == 0)
        .then_some(peer)
}

/// The folder, the command and this tab's environment, each ended by a zero byte, after the length of it all.
fn orders(command: &[OsString], note: &str, session: &str) -> Result<Vec<u8>> {
    let mut body = vec![0; 8];
    let mut put = |parts: &[&OsStr]| {
        for part in parts {
            body.extend(part.as_bytes());
        }
        body.push(0);
    };
    put(&[env::current_dir()?.as_os_str()]);
    put(&[OsStr::new(&command.len().to_string())]);
    for arg in command {
        put(&[arg]);
    }
    for (name, value) in env::vars_os() {
        put(&[&name, OsStr::new("="), &value]);
    }
    put(&[OsStr::new(MARK), OsStr::new("="), OsStr::new(session)]);
    if !note.is_empty() {
        put(&[OsStr::new(NOTE), OsStr::new("="), OsStr::new(note)]);
    }
    let size = (body.len() as u64 - 8).to_le_bytes();
    body[..8].copy_from_slice(&size);
    Ok(body)
}
/// All of it, or nothing.
fn hear_orders(path: &Path) -> Option<Vec<u8>> {
    let mut host = UnixStream::connect(path).ok()?;
    // SAFETY: getuid only reads an id of this process.
    peer(&host).filter(|p| p.uid == unsafe { libc::getuid() })?;
    host.set_read_timeout(Some(Duration::from_secs(5))).ok()?;
    let mut size = [0; 8];
    host.read_exact(&mut size).ok()?;
    let size = u64::from_le_bytes(size);
    let mut body = Vec::new();
    host.take(size).read_to_end(&mut body).ok()?;
    (body.len() as u64 == size).then_some(body)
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
    tty::unblock();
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
    let Some(body) = path.and_then(|path| hear_orders(Path::new(&path))) else {
        std::process::exit(0) // whoever asked for this terminal gave up, and runs the command itself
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
        if let Some(note) = bytes
            .strip_prefix(NOTE.as_bytes())
            .and_then(|b| b.strip_prefix(b"="))
        {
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

/// The file `views/<block>`: who shows a kept terminal, and what runs in it. The viewer holds a lock on it as long as it
/// lives, however it ends, so an unlocked file is a terminal that runs without a window. kittymux_kept.py reads it.
pub struct View {
    file: fs::File,
    path: PathBuf,
    pub server: String,
    session: String,
    block: String,
    pid: u32,
    start: u64,
    cwd: Option<PathBuf>,
}
impl View {
    /// The file when nobody else shows this block.
    fn take(block: &str, new: bool) -> Result<(fs::File, PathBuf)> {
        let none = Error::Protocol("no private runtime folder");
        let id = block.rsplit(':').next().filter(|b| plain_id(b));
        let path = id.and_then(|id| Some(runtime_dir("views")?.join(id)));
        let path = path.ok_or(none)?;
        let file = fs::OpenOptions::new()
            .read(true)
            .write(true)
            .create(new)
            .truncate(false)
            .mode(0o600)
            .custom_flags(libc::O_NOFOLLOW)
            .open(&path)?;
        // A record lock, because others can ask for it without taking it for a moment (kittymux_kept.py does).
        let mut lock: libc::flock = unsafe { std::mem::zeroed() };
        lock.l_type = libc::F_WRLCK as _;
        lock.l_whence = libc::SEEK_SET as _;
        // SAFETY: the descriptor is ours and open, and the structure is complete: the whole file.
        (unsafe { libc::fcntl(file.as_raw_fd(), libc::F_SETLK, &lock) } == 0)
            .then_some((file, path))
            .ok_or(TAKEN)
    }
    fn new(made: Made, server: &str, pid: u32) -> Result<Self> {
        let (file, path) = Self::take(&made.block, true)?;
        let mut view = View {
            file,
            path,
            server: server.into(),
            session: made.session,
            block: made.block,
            pid,
            start: started(pid).ok_or(Error::Gone)?,
            cwd: None,
        };
        view.write()?;
        Ok(view)
    }
    pub fn write(&mut self) -> Result<()> {
        let mut text = format!(
            "BLOCK={}\nSESSION={}\nSERVER={}\nPID={}\nSTART={}\nVIEWER={}\n",
            self.block,
            self.session,
            self.server,
            self.pid,
            self.start,
            std::process::id(),
        );
        // Programs in the terminal know the kitty they were started in. This says which pane shows them now.
        text.push_str(&pane());
        self.file.write_all_at(text.as_bytes(), 0)?;
        Ok(self.file.set_len(text.len() as u64)?)
    }
    /// Is this still the program we showed?
    pub fn shows(&self, process: &Value) -> bool {
        process["child"]["pid"]
            .as_u64()
            .is_some_and(|pid| self.is(pid))
            && self.alive()
    }
    pub fn is(&self, pid: u64) -> bool {
        pid == u64::from(self.pid)
    }
    /// Tells kitty what this pane shows.
    pub fn name(&self) -> String {
        let id = self.block.rsplit(':').next().unwrap_or_default();
        let value = format!("{id}:{}:{}", self.pid, self.start);
        kirx_kitty::user_var("kittymux_kept", value.as_bytes())
    }
    pub fn alive(&self) -> bool {
        started(self.pid) == Some(self.start)
    }
    /// The terminal its program writes to.
    pub fn terminal(&self) -> Option<fs::File> {
        let path = (0..3).find_map(|n| {
            let to = fs::read_link(format!("/proc/{}/fd/{n}", self.pid)).ok()?;
            to.starts_with("/dev/pts").then_some(to)
        })?;
        fs::OpenOptions::new()
            .read(true)
            .write(true)
            .custom_flags(libc::O_NOCTTY | libc::O_NONBLOCK)
            .open(path)
            .ok()
            .filter(|_| self.alive())
    }
    /// Where the program is, as long as it can be asked.
    pub fn look(&mut self) {
        let cwd = fs::read_link(format!("/proc/{}/cwd", self.pid)).ok();
        self.cwd = cwd.filter(|_| self.alive()).or(self.cwd.take());
    }
    pub fn target(&self) -> Value {
        json!({"session_id":self.session,"block_id":self.block})
    }
}

/// The file of a terminal that is shown by hand now: its programs look up where to ask, and that is this pane, or none outside kitty.
/// LAST_KITTY_PID keeps which kitty had it, and opens it again when that one is gone.
fn shown_here(old: &str) -> String {
    let of = |name: &str| {
        old.lines()
            .find_map(|l| l.strip_prefix(name)?.strip_prefix('='))
    };
    let stays = |l: &&str| {
        !["VIEWER=", "KITTY_", "LAST_"]
            .iter()
            .any(|n| l.starts_with(n))
    };
    let mut text: String = old.lines().filter(stays).flat_map(|l| [l, "\n"]).collect();
    text.push_str(&format!("VIEWER={}\n", std::process::id()));
    let pane = pane();
    if let Some(kitty) = of("KITTY_PID")
        .or(of("LAST_KITTY_PID"))
        .filter(|_| pane.is_empty())
    {
        text.push_str(&format!("LAST_KITTY_PID={kitty}\n"));
    }
    text + &pane
}
/// The pane we are in, as lines of a view file: nothing outside kitty.
fn pane() -> String {
    let names = [
        "KITTY_WINDOW_ID",
        "KITTY_PID",
        "KITTY_LISTEN_ON",
        "KITTY_PUBLIC_KEY",
    ];
    let line = |name| Some(format!("{name}={}\n", env::var(name).ok()?));
    names.into_iter().filter_map(line).collect()
}

/// `rex attach` of a terminal that is a tab of kitty: for as long as the file is open no window shows it. An error when one does.
pub fn claim(block: &str) -> Result<Option<fs::File>> {
    let id = block.rsplit(':').next().filter(|b| plain_id(b));
    let Some(path) = id.and_then(|id| Some(runtime_dir("views")?.join(id))) else {
        return Ok(None);
    };
    match View::take(block, false) {
        Ok((mut file, _)) => {
            let mut old = String::new();
            file.read_to_string(&mut old)?;
            if old.starts_with("BLOCK=") {
                let text = shown_here(&old);
                file.write_all_at(text.as_bytes(), 0)?;
                file.set_len(text.len() as u64)?;
            }
            Ok(Some(file))
        }
        Err(_) if path.exists() => Err(Error::Protocol(
            "This terminal is open in another window already.",
        )),
        Err(_) => Ok(None),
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
/// The terminal that was here, which still runs: this pane's alone from now on, whether Rex answers or not.
fn again(was: &Was, server: &str) -> Result<View> {
    let session = env_of(was.pid, MARK);
    let (mut file, path) = View::take(&was.block, session.is_some())?;
    // Through this one descriptor: closing any other one of the same file would give up the lock.
    let mut text = String::new();
    file.read_to_string(&mut text)?;
    let line = |name: &str| {
        let value = text
            .lines()
            .find_map(|l| l.strip_prefix(name)?.strip_prefix('='));
        value.map(str::to_owned)
    };
    Ok(View {
        file,
        path,
        server: line("SERVER").unwrap_or(server.into()),
        // One that never was written down says itself where it is.
        session: line("SESSION").or(session).ok_or(Error::Gone)?,
        block: line("BLOCK").unwrap_or(format!("block:{}", was.block)),
        pid: was.pid,
        start: was.start,
        cwd: None,
    })
}
/// One variable a program was started with.
fn env_of(pid: u32, name: &str) -> Option<String> {
    let all = fs::read(format!("/proc/{pid}/environ")).ok()?;
    let found = all.split(|b| *b == 0).find_map(|v| {
        let value = v.strip_prefix(name.as_bytes())?.strip_prefix(b"=")?;
        String::from_utf8(value.to_vec()).ok()
    });
    found.filter(|v| !v.is_empty())
}

/// A new terminal, which waits at our door.
fn terminal(rex: &mut Client, layout: &Value, label: &str) -> Result<Made> {
    let list = rex.call("session.list", json!({}))?;
    let sessions = rows(&list["sessions"]);
    let ours = sessions.iter().filter(|s| s["label"] == SESSION);
    let mut ours: Vec<_> = ours.map(|s| s["session_id"].clone()).collect();
    ours.push(Value::Null);
    for id in ours {
        let id = if id.is_null() {
            // Two tabs that open at once make one session between them.
            let share = format!("kirx-session-{}", sessions.len());
            let new = json!({"label":SESSION,"idempotency_key":share});
            rex.call("session.create", new)?["session_id"].clone()
        } else {
            id
        };
        let made = rex
            .call("session.attach", json!({"session_id":id}))
            .and_then(|_| {
                let new =
                    json!({"session_id":id,"layout":layout,"focus":true,"window_label":label});
                rex.call("session.new_window", new)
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

/// The pane as the viewer of a new terminal. An error means that the command has not been started and never will be.
fn begin(keep: &Keep, server: &str, cli: &str, note: &str) -> Result<Client> {
    HURRY.set(Some(Instant::now() + PATIENCE));
    let endpoint = Endpoint::parse(server)?;
    let mut rex = Client::tab(endpoint)?;
    rex.greet(None, ("session.list", &json!({})))?;
    let none = Error::Protocol("no private runtime folder");
    let door = Door::open().ok_or(none)?;
    let exe = env::current_exe()?;
    let cwd = env::current_dir()?;
    let mut options = json!({
        "shell": "none",
        "command": [exe.to_string_lossy(), cli, "rex", "shell", door.path.to_string_lossy()],
        "cwd": cwd.to_string_lossy(),
        "exit": {"on_completion": true, "quick_exit_threshold_ms": 0},
    });
    let size = tty::size().unwrap_or_default();
    if size.columns > 0 && size.rows > 0 {
        options["size"] = size.json();
    }
    let layout = json!({"block":{"flavor":"com.superlogical.terminal.shell","options":options}});
    let label = cwd.file_name().unwrap_or(OsStr::new("/")).to_string_lossy();
    let label: String = label.chars().take(60).collect();
    let made = terminal(&mut rex, &layout, &label)?;
    let orders = orders(&keep.command, note, &made.session)?;
    let target = json!({"session_id":made.session,"block_id":made.block});
    rex.first(target, size)?;
    let (mut guest, pid) = door.answer()?;
    rex.show(View::new(made, server, pid)?)?;
    guest.write_all(&orders)?;
    HURRY.set(None);
    Ok(rex)
}

const RUNS: &str = "What ran here goes on, and is listed under Still running.";
const OVER: &str = "What ran here has ended.";
const TAKEN: Error = Error::Protocol("What ran here is open in another window.");

/// An ordinary pane after all.
fn without_rex(keep: &Keep, note: &str) -> ! {
    if !note.is_empty() {
        say(note);
    }
    ordinary(&keep.command)
}

/// `cli` is the path of bin/kittymux, which everything that reads a command line expects to see.
pub fn keep(cli: String, args: impl Iterator<Item = OsString>) -> ! {
    let Some(mut keep) = options(args) else {
        eprintln!(
            "usage: kirx rex keep [-S SERVER] [--was BLOCK:PID:START] [--only] [--shell] [-- COMMAND…]"
        );
        std::process::exit(2)
    };
    let server = keep.server.clone().unwrap_or_else(default_socket);
    let local = matches!(Endpoint::parse(&server), Ok(Endpoint::Unix(_)));
    loop {
        let mut note = "";
        if let Some(was) = keep.was.take() {
            let shown = match was.alive() {
                true => again(&was, &server).and_then(Client::watch),
                false => Err(Error::Gone),
            };
            match shown {
                Ok(client) => {
                    live(client, &mut keep);
                    continue;
                }
                Err(Error::Detach) => std::process::exit(0),
                Err(err) if was.alive() => {
                    // Another window shows it, or Rex has no terminal for it. Never the command: it would be there twice.
                    say(match err {
                        Error::Protocol(why) => why,
                        _ => RUNS,
                    });
                    ordinary(&[])
                }
                Err(_) => {
                    if let Ok((_, path)) = View::take(&was.block, false) {
                        let _ = fs::remove_file(path);
                    }
                    note = if keep.shell { OVER } else { "" }; // an agent's own prompt says it
                }
            }
        }
        let rest = resting(&server);
        let resting = rest
            .as_ref()
            .filter(|p| !fs::read_to_string(p).is_ok_and(|why| why.contains("ConnectionRefused")))
            .and_then(|p| fs::metadata(p).ok()?.modified().ok()?.elapsed().ok())
            .is_some_and(|since| since <= REST);
        if keep.only || !local || resting {
            without_rex(&keep, note)
        }
        match begin(&keep, &server, &cli, note) {
            Ok(client) => live(client, &mut keep),
            Err(err) => {
                if let Some(rest) = rest {
                    let _ = fs::remove_file(&rest);
                    let _ = write_private(&rest, format!("{err:?}").as_bytes());
                }
                without_rex(&keep, note)
            }
        }
    }
}
/// Until its program ends, and this pane with it. It comes back when the server took the program along: then the pane stays what
/// it was, a shell in the same folder.
fn live(mut client: Client, keep: &mut Keep) {
    let result = client.stay();
    client.close();
    let view = client.kept.take().unwrap();
    drop(client); // the terminal is as it was before
    match result {
        Err(Error::Gone) => (),
        Ok(code) => {
            let _ = fs::remove_file(&view.path);
            std::process::exit(code)
        }
        Err(_) => std::process::exit(0),
    }
    if !keep.shell {
        keep.shell = true;
        keep.command.clear();
    }
    if let Some(cwd) = &view.cwd {
        let _ = env::set_current_dir(cwd);
    }
    keep.was = Some(Was {
        block: view.block.rsplit(':').next().unwrap_or_default().into(),
        pid: view.pid,
        start: view.start,
    });
}

/// A program that prints without a pause leaves no gap to take a picture in. Its terminal holds it for these few
/// milliseconds, as Ctrl+S would. A second process lets it go if we do not live to do it.
pub struct Freeze {
    terminal: fs::File,
    line: Option<fs::File>,
    guard: libc::pid_t,
}
impl Freeze {
    pub fn new(terminal: fs::File) -> Option<Self> {
        let fd = terminal.as_raw_fd();
        let (read, write) = pipe()?;
        // SAFETY: the child calls nothing but async-signal-safe functions, and ends.
        let guard = unsafe { libc::fork() };
        if guard == 0 {
            unsafe {
                libc::close(write.as_raw_fd());
                while libc::read(read.as_raw_fd(), [0u8; 1].as_mut_ptr().cast(), 1) < 0 {}
                libc::tcflow(fd, libc::TCOON);
                libc::_exit(0)
            }
        }
        // SAFETY: both use a descriptor that is open.
        let held = guard > 0 && unsafe { libc::tcflow(fd, libc::TCOOFF) } == 0;
        let line = Some(write);
        let freeze = Freeze {
            terminal,
            line,
            guard,
        };
        held.then_some(freeze)
    }
}
impl Drop for Freeze {
    fn drop(&mut self) {
        self.line.take();
        // SAFETY: an open descriptor, and our own child.
        unsafe {
            libc::tcflow(self.terminal.as_raw_fd(), libc::TCOON);
            if self.guard > 0 {
                libc::waitpid(self.guard, std::ptr::null_mut(), 0);
            }
        }
    }
}
fn pipe() -> Option<(fs::File, fs::File)> {
    use std::os::fd::FromRawFd;
    let mut ends = [0; 2];
    // SAFETY: two new descriptors, each with one owner from here on.
    unsafe {
        (libc::pipe2(ends.as_mut_ptr(), libc::O_CLOEXEC) == 0).then(|| {
            (
                fs::File::from_raw_fd(ends[0]),
                fs::File::from_raw_fd(ends[1]),
            )
        })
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
