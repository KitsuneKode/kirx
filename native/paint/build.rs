// Only the SVGs shipped with this build can enter resvg inside kitty.
use std::{env, fs, path::PathBuf};

fn main() {
    let mut marks = vec![];
    for dir in ["../../assets/icons", "../../assets/logos"] {
        println!("cargo:rerun-if-changed={dir}");
        for entry in fs::read_dir(dir).unwrap() {
            let path = entry.unwrap().path();
            if path.extension().is_some_and(|s| s == "svg") {
                marks.push(format!(
                    "include_bytes!({:?})",
                    path.canonicalize().unwrap()
                ));
            }
        }
    }
    marks.sort();
    let out = PathBuf::from(env::var_os("OUT_DIR").unwrap());
    fs::write(out.join("marks.rs"), format!("&[{}]", marks.join(","))).unwrap();
}
