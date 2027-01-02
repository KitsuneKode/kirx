//! Keep the scanner's object order. CLI output is Python json.dumps(indent=2).
pub use serde_json::{from_slice, json, Deserializer, Value};
use std::fmt::Write;

fn indent(out: &mut String, depth: usize) {
    out.push('\n');
    for _ in 0..depth {
        out.push_str("  ");
    }
}

fn quoted(out: &mut String, s: &str) {
    for unit in serde_json::to_string(s).unwrap().encode_utf16() {
        if unit < 127 {
            out.push(unit as u8 as char);
        } else {
            write!(out, "\\u{unit:04x}").unwrap();
        }
    }
}

fn render(out: &mut String, v: &Value, depth: usize) {
    let (open, close, len) = match v {
        Value::Object(map) => ('{', '}', map.len()),
        Value::Array(items) => ('[', ']', items.len()),
        Value::String(s) => return quoted(out, s),
        Value::Number(n) if n.is_f64() => {
            let text = n.to_string();
            // serde_json uses fixed-point down to 1e-5, Python down to 1e-4.
            if let Some(digits) = text.trim_start_matches('-').strip_prefix("0.0000") {
                if text.starts_with('-') {
                    out.push('-');
                }
                out.push_str(&digits[..1]);
                if digits.len() > 1 {
                    out.push('.');
                    out.push_str(&digits[1..]);
                }
                out.push_str("e-05");
            } else if let Some((base, exp)) = text.split_once('e') {
                write!(out, "{base}e{:+03}", exp.parse::<i32>().unwrap()).unwrap();
            } else {
                out.push_str(&text);
            }
            return;
        }
        _ => return write!(out, "{v}").unwrap(),
    };
    out.push(open);
    let mut item = |i: usize, key: Option<&str>, value: &Value| {
        if i != 0 {
            out.push(',');
        }
        indent(out, depth + 1);
        if let Some(key) = key {
            quoted(out, key);
            out.push_str(": ");
        }
        render(out, value, depth + 1);
    };
    if let Some(map) = v.as_object() {
        for (i, (key, value)) in map.iter().enumerate() {
            item(i, Some(key), value);
        }
    } else if let Some(array) = v.as_array() {
        for (i, value) in array.iter().enumerate() {
            item(i, None, value);
        }
    }
    if len != 0 {
        indent(out, depth);
    }
    out.push(close);
}

pub fn pretty(value: &Value) -> String {
    let mut out = String::new();
    render(&mut out, value, 0);
    out.push('\n');
    out
}
