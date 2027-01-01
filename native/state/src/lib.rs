//! State files live in an already private directory. Readers never create it.
use std::{
    env, fs,
    io::{self, Write},
    os::unix::fs::OpenOptionsExt,
    path::{Path, PathBuf},
};

pub fn directory() -> Option<PathBuf> {
    let var = |name| {
        env::var_os(name)
            .filter(|v| !v.is_empty())
            .map(PathBuf::from)
    };
    var("KITTYMUX_STATE").or_else(|| {
        var("XDG_STATE_HOME")
            .or_else(|| var("HOME").map(|home| home.join(".local/state")))
            .map(|base| base.join("kittymux"))
    })
}

pub fn snapshot(path: &Path) -> io::Result<Vec<u8>> {
    if !path.is_file() {
        return Ok(Vec::new());
    }
    fs::read(path)
}

/// Single-writer replacement, like kittymux_agentsnap._write. Callers merging
/// multiple publishers still need their lock around the entire read/modify/write.
pub fn replace(path: &Path, data: &[u8]) -> io::Result<()> {
    let mut tmp = path.as_os_str().to_owned();
    tmp.push(format!(".{}.tmp", std::process::id()));
    let mut file = fs::OpenOptions::new()
        .write(true)
        .create_new(true)
        .mode(0o600)
        .open(&tmp)?;
    let result = file
        .write_all(data)
        .and_then(|_| file.sync_all())
        .and_then(|_| fs::rename(&tmp, path));
    if result.is_err() {
        let _ = fs::remove_file(tmp);
    }
    result
}

#[cfg(test)]
mod tests {
    use super::*;
    use std::os::unix::fs::{symlink, PermissionsExt};

    #[test]
    fn private_replacement_never_follows_staged_symlink() {
        let root = env::temp_dir().join(format!("kirx-state-{}", std::process::id()));
        fs::create_dir(&root).unwrap();
        let dest = root.join("tabs.json");
        replace(&dest, b"old").unwrap();
        let tmp = root.join(format!("tabs.json.{}.tmp", std::process::id()));
        symlink(&dest, &tmp).unwrap();
        assert!(replace(&dest, b"wrong").is_err());
        assert_eq!(snapshot(&dest).unwrap(), b"old");
        fs::remove_file(tmp).unwrap();
        replace(&dest, b"new").unwrap();
        assert_eq!(snapshot(&dest).unwrap(), b"new");
        assert_eq!(
            fs::metadata(&dest).unwrap().permissions().mode() & 0o777,
            0o600
        );
        fs::remove_file(dest).unwrap();
        fs::remove_dir(root).unwrap();
    }
}
