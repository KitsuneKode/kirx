#[path = "../contract.rs"]
mod contract;

/// Only a build matching the current checkout may answer the launcher.
/// No user arguments or stdin are needed to check the source files.
pub fn abi(name: &str) -> Option<String> {
    let (version, inputs, built, shipped) = match name {
        "read" => (
            3,
            contract::READ,
            env!("KIRX_READ_BUILD"),
            env!("KIRX_READ_SHIPPED"),
        ),
        "status" => (
            2,
            contract::STATUS,
            env!("KIRX_STATUS_BUILD"),
            env!("KIRX_STATUS_SHIPPED"),
        ),
        _ => return None,
    };
    // The launcher can be in a different tree when a helper is symlinked.
    let root = match std::env::args_os().nth(2) {
        Some(path) => std::path::PathBuf::from(path),
        None => std::env::current_exe().ok()?.ancestors().nth(4)?.to_owned(),
    };
    let identity = format!("{name}-{version}-{built}");
    // The archive carries the source build's ABI reply in place of Rust
    // sources. A sidecar must never relax checks in a source checkout.
    let packaged =
        root.join("RELEASE").is_file() && !root.join("native/Cargo.toml").try_exists().ok()?;
    if packaged {
        let manifest = root.join(format!("native/target/release/kirx-{name}.manifest"));
        if std::fs::read_to_string(manifest).ok()? != format!("{identity}\n") {
            return None;
        }
    }
    let current = contract::fingerprint(&root, inputs, packaged).ok()?;
    (current == if packaged { shipped } else { built }).then_some(identity)
}
