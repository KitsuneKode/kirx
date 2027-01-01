//! Shared by Cargo and the bounded ABI probe. This fingerprint detects
//! stale builds after a source edit. Both sides use the same toolchain.
use std::{
    fs,
    hash::{DefaultHasher, Hash, Hasher},
    io,
    path::Path,
};

const SHARED: &[&str] = &[
    "native/hooks/contract.rs",
    "native/hooks/src/lib.rs",
    "native/Cargo.toml",
    "native/Cargo.lock",
    "native/hooks/build.rs",
    "native/hooks/Cargo.toml",
    "native/json/Cargo.toml",
    "native/json/src/lib.rs",
];

pub const STATUS: &[&str] = &[
    "bin/mux-status",
    "lib/mux-status.sh",
    "native/hooks/src/bin/kirx-status.rs",
    "native/hooks/src/question.rs",
    "native/kitty/Cargo.toml",
    "native/kitty/src/lib.rs",
];
pub const READ: &[&str] = &[
    "bin/kirx",
    "bin/kittymux",
    "native/hooks/src/bin/kirx-read/main.rs",
    "native/hooks/src/bin/kirx-read/target.rs",
    "native/hooks/src/bin/kirx-read/tabs.rs",
    "native/hooks/src/bin/kirx-read/inbox.rs",
    "native/hooks/src/bin/kirx-read/activity.rs",
    "native/state/Cargo.toml",
    "native/state/src/lib.rs",
    "python/kirx_cli/dispatch.py",
    "python/kirx_cli/common.py",
    "python/kittymux_retired.py",
    "python/kittymux_cliargs.py",
    "python/kittymux_launcher.py",
    "python/kirx_cli/target.py",
    "python/kirx_cli/tabs.py",
    "python/kirx_cli/inbox.py",
    "python/kirx_cli/pick.py",
    "python/kirx_cli/sockets.py",
    "python/kittymux_target.py",
    "python/kittymux_tabsnap.py",
    "python/kittymux_skill.py",
    "python/kittymux_inbox.py",
    "python/kittymux_pick.py",
    "python/kittymux_sockets.py",
    "python/kittymux_journal.py",
    "python/kittymux_layout.py",
    "python/kittymux_switches.py",
];

pub fn paths<'a>(inputs: &'a [&'a str]) -> impl Iterator<Item = &'a str> {
    SHARED.iter().chain(inputs).copied()
}

pub fn fingerprint(root: &Path, inputs: &[&str], packaged: bool) -> io::Result<String> {
    let mut hash = DefaultHasher::new();
    for path in paths(inputs) {
        if packaged && path.starts_with("native/") {
            continue;
        }
        path.hash(&mut hash);
        fs::read(root.join(path))?.hash(&mut hash);
    }
    Ok(format!("{:016x}", hash.finish()))
}
