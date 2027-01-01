#[path = "../contract.rs"]
mod contract;

/// Only a build matching the current checkout may answer the launcher.
/// No user arguments or stdin are needed to check the source files.
pub fn abi(name: &str) -> Option<String> {
    let (inputs, built) = match name {
        "read" => (contract::READ, env!("KIRX_READ_BUILD")),
        "status" => (contract::STATUS, env!("KIRX_STATUS_BUILD")),
        _ => return None,
    };
    // The launcher can be in a different tree when a helper is symlinked.
    let root = match std::env::args_os().nth(2) {
        Some(path) => std::path::PathBuf::from(path),
        None => std::env::current_exe().ok()?.ancestors().nth(4)?.to_owned(),
    };
    let current = contract::fingerprint(&root, inputs).ok()?;
    (current == built).then(|| format!("{name}-2-{current}"))
}
