//! Mirror kittymux_skill.load_live_tabs, including rows without a positive integer PID.
use kirx_json::{json, pretty, Value};
use std::path::Path;

fn live(win: &Value) -> bool {
    // Python bool is an int: True checks the nonexistent /proc/True, False stays.
    if !win.is_object() || win["kitty_pid"] == true {
        return false;
    }
    match win["kitty_pid"].as_u64() {
        Some(pid) if pid > 0 => Path::new(&format!("/proc/{pid}")).exists(),
        _ => true,
    }
}

pub fn list(mut doc: Value) -> String {
    let mut result = json!({"version": 1, "windows": []});
    if let Some(windows) = doc.get_mut("windows").and_then(Value::as_array_mut) {
        windows.retain(live);
        result["windows"] = Value::Array(std::mem::take(windows));
    }
    pretty(&result)
}
