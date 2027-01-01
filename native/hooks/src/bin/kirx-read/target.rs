//! kittymux_target.members_of and resolve. Focus never breaks a tie.
use super::{load_tabs, Reply};
use kirx_json::{dumps, json, Value};
use std::{fmt::Write, path::Path};

fn kid(s: &str) -> bool {
    s.strip_prefix("kid:").is_some_and(|id| {
        id.len() == 16
            && id
                .bytes()
                .all(|b| b.is_ascii_hexdigit() && !b.is_ascii_uppercase())
    })
}

fn address(s: &str) -> bool {
    let positive =
        |n: &str| !n.is_empty() && !n.starts_with('0') && n.bytes().all(|b| b.is_ascii_digit());
    s.strip_prefix("kitty:")
        .and_then(|v| v.split_once(':'))
        .is_some_and(|(p, w)| positive(p) && positive(w))
}

fn number(v: &Value) -> Option<i64> {
    match v {
        Value::Null | Value::Bool(_) => Some(0),
        Value::String(s) => s.parse().ok(),
        _ => v.as_i64(),
    }
}

fn array(v: &Value) -> Option<&[Value]> {
    if v.is_null() {
        Some(&[])
    } else {
        Some(v.as_array()?)
    }
}

fn text(v: &Value) -> Option<&str> {
    if v.is_null() {
        Some("")
    } else {
        v.as_str()
    }
}

fn matches(doc: &Value, query: &str) -> Option<Vec<Value>> {
    if !doc.is_object() && !doc.is_null() {
        return None;
    }
    let mut rows = vec![];
    let by_id = kid(query);
    let by_addr = address(query);
    let numeric = !query.is_empty() && query.bytes().all(|b| b.is_ascii_digit());
    let by_number = if numeric {
        Some(query.parse::<i64>().ok()?)
    } else {
        None
    };
    for win in array(&doc["windows"])? {
        let pid = number(&win["kitty_pid"])?;
        if pid < 1 || (Path::new("/proc").is_dir() && !Path::new(&format!("/proc/{pid}")).is_dir())
        {
            continue;
        }
        for tab in array(&win["tabs"])? {
            let members = if tab["members"].is_array() {
                &tab["members"]
            } else {
                &tab["windows"]
            };
            for w in array(members)? {
                let wid = number(&w["window_id"])?;
                if wid < 1 || matches!(text(&w["kind"])?, "overlay" | "dock") {
                    continue;
                }
                let id = format!("kitty:{pid}:{wid}");
                let key = text(&w["kid"])?;
                let key = if kid(key) { key } else { "" };
                let title = [
                    text(&w["full_title"])?,
                    text(&w["title"])?,
                    text(&tab["title"])?,
                ]
                .into_iter()
                .find(|s| !s.is_empty())
                .unwrap_or("");
                let hit = if by_id {
                    query == key
                } else if by_addr {
                    query == id
                } else if let Some(n) = by_number {
                    n == wid
                } else {
                    !query.is_empty() && query == title
                };
                if hit {
                    let active = match &w["active"] {
                        Value::Null => false,
                        v => v.as_bool()?,
                    };
                    rows.push(json!({"id": id, "kid": key, "pid": pid, "window_id": wid,
                        "tab_id": tab["tab_id"], "title": title, "kind":"pane", "active":active}));
                }
            }
        }
    }
    Some(rows)
}

pub fn resolve(root: &Path, args: &[&str]) -> Option<Reply> {
    const USAGE: &str = "usage: kirx target QUERY\n";
    let raw = match args {
        [] => return Some(Reply::Output(2, USAGE.into())),
        ["-h" | "--help" | "help"] => return Some(Reply::Output(0, USAGE.into())),
        [q] => *q,
        _ => return Some(Reply::Error(2, USAGE.into())),
    };
    let query = raw.trim_matches(|c: char| c.is_whitespace() || ('\x1c'..='\x1f').contains(&c));
    let rows = matches(&load_tabs(root)?, query)?;
    Some(match rows.as_slice() {
        [row] => Reply::Output(0, dumps(row, 0)),
        // Leave Python repr's quoting and Unicode character categories to Python.
        [] if raw
            .bytes()
            .all(|b| (32..127).contains(&b) && !matches!(b, b'\'' | b'\\')) =>
        {
            Reply::Error(1, format!("no pane named '{raw}'\n"))
        }
        [] => return None,
        _ => {
            let mut err = format!("ambiguous: {} panes\n", rows.len());
            for row in rows {
                let key = if row["kid"] == "" {
                    &row["id"]
                } else {
                    &row["kid"]
                };
                writeln!(err, "  {}  {}", key.as_str()?, row["title"].as_str()?).ok()?;
            }
            Reply::Error(3, err)
        }
    })
}
