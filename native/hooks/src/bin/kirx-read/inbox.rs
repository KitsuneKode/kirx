//! Replay inbox.jsonl in append order. The widget snapshot may lag a writer
//! and only has 60 events, so neither command can use it as the source.
use kirx_json::{document, dumps, json, Value};
use kirx_state::snapshot;
use std::{
    collections::{BTreeSet, HashMap, HashSet},
    path::Path,
    time::{SystemTime, UNIX_EPOCH},
};

fn timestamp(op: &Value) -> Option<f64> {
    let n = op["t"].as_f64()?;
    (n.abs() < (1u64 << 53) as f64).then_some(n)
}

fn flag(op: &Value, key: &str) -> Option<bool> {
    match op.get(key) {
        Some(v) => v.as_bool(),
        None => Some(false),
    }
}

fn merge(prev: &mut Value, op: &Value) -> Option<()> {
    // Python alone decides which prompt binding and generic message can
    // replace the words on a request. Never guess on a changed request.
    if prev.get("prompt_fp").is_some()
        || op.get("prompt_fp").is_some()
        || (prev["body"] != op["body"] && prev["body"] != "" && op["body"] != "")
    {
        return None;
    }
    let sources = |v: &Value| -> Option<Vec<String>> {
        v.get("sources").map_or(Some(Vec::new()), |s| {
            s.as_array()?
                .iter()
                .map(|item| Some(item.as_str()?.to_owned()))
                .collect()
        })
    };
    let mut all = BTreeSet::from_iter(sources(prev)?);
    all.extend(sources(op)?);
    prev["sources"] = json!(all);
    prev["count"] = json!(prev
        .get("count")
        .unwrap_or(&json!(1))
        .as_u64()?
        .checked_add(1)?);
    if timestamp(op)? < prev["t0"].as_f64()? {
        prev["t0"] = op["t"].clone();
    }
    if timestamp(op)? > timestamp(prev)? {
        prev["t"] = op["t"].clone();
    }
    if op["confidence"] == "high" {
        prev["confidence"] = json!("high");
    }
    for field in ["body", "title", "tab", "reset_at", "tag", "source", "agent"] {
        match &op[field] {
            Value::Null => (),
            Value::String(s) if s.is_empty() => (),
            Value::Number(n) if n.as_f64() == Some(0.0) => (),
            Value::Number(_) | Value::String(_) => prev[field] = op[field].clone(),
            _ => return None,
        }
    }
    Some(())
}

#[derive(Default)]
struct Log {
    events: Vec<Value>,
    recent: HashMap<(String, i64, String, i64), usize>,
    ids: HashSet<String>,
}

impl Log {
    fn add(&mut self, mut op: Value) -> Option<()> {
        let kind = op["kind"].as_str()?;
        if !matches!(
            kind,
            "permission" | "question" | "limit" | "done" | "error" | "info"
        ) {
            return Some(());
        }
        let id = op["id"].as_str()?.to_owned();
        if id.is_empty() || self.ids.contains(&id) {
            return None;
        }
        let pid = op["pid"].as_i64()?;
        let (name, hour) = if kind == "limit" {
            let reset = match op.get("reset_at") {
                None => 0,
                Some(t) => t.as_i64()?,
            };
            (op["agent"].as_str()?, reset.div_euclid(3600))
        } else {
            (op["w"].as_str()?, 0)
        };
        let key = (kind.to_owned(), pid, name.to_owned(), hour);
        let t = timestamp(&op)?;
        if let Some(&idx) = self.recent.get(&key) {
            let prev = &mut self.events[idx];
            if !flag(&op, "_folded")?
                && prev["status"] == "unread"
                && (timestamp(prev)? - t).abs() <= 45.0
            {
                return merge(prev, &op);
            }
        }
        let fields = op.as_object_mut()?;
        fields.remove("op");
        fields.remove("_folded");
        if !fields.contains_key("t0") {
            op["t0"] = op["t"].clone();
        }
        self.recent.insert(key, self.events.len());
        self.ids.insert(id);
        self.events.push(op);
        Some(())
    }

    fn apply(&mut self, op: Value) -> Option<()> {
        let action = match op["op"].as_str() {
            Some("add") => return self.add(op),
            Some(a @ ("ack" | "clear" | "restore" | "away_seen")) => a,
            _ => return Some(()),
        };
        let t = op.get("t").cloned().unwrap_or(json!(0));
        let ids = match op.get("ids") {
            None => &[][..],
            Some(v) => v.as_array()?.as_slice(),
        };
        if ids.iter().any(|id| !id.is_string()) {
            return None;
        }
        let window = match &op["w"] {
            Value::Null => None,
            Value::String(w) => Some(w.clone()),
            v => Some(v.as_i64()?.to_string()),
        };
        let pid = match op.get("pid") {
            None => None,
            Some(Value::String(s)) => Some(s.parse::<i64>().ok().filter(|p| p.to_string() == *s)?),
            Some(n) => Some(n.as_i64()?),
        };
        for ev in &mut self.events {
            let named = ids.contains(&ev["id"]);
            let pane = window.is_some()
                && window.as_deref() == ev["w"].as_str()
                && (pid.is_none() || pid == ev["pid"].as_i64());
            let unread = ev["status"] == "unread";
            match action {
                "ack" if unread && (named || pane) => {
                    ev["status"] = json!(op["status"]
                        .as_str()
                        .filter(|s| matches!(*s, "read" | "unread" | "dismissed"))
                        .unwrap_or("read"));
                    ev["ack_t"] = t.clone();
                    if flag(&op, "auto")? {
                        ev["ack_auto"] = json!(true);
                    }
                }
                "away_seen" if named => ev["away_seen_t"] = t.clone(),
                "restore" if named && ev["status"] == "dismissed" => {
                    ev["status"] = json!("unread");
                    ev.as_object_mut()?.remove("ack_t");
                    ev.as_object_mut()?.remove("ack_auto");
                }
                "clear" if unread || flag(&op, "all")? => {
                    if unread {
                        ev["ack_t"] = t.clone();
                    }
                    ev["status"] = json!("dismissed");
                }
                _ => (),
            }
        }
        Some(())
    }
}

pub fn events(root: &Path) -> Option<Vec<Value>> {
    let bytes = snapshot(&root.join("inbox.jsonl")).ok()?;
    let mut log = Log::default();
    for line in bytes.split(|b| *b == b'\n' || *b == b'\r') {
        if !line.is_empty() {
            log.apply(document(line)?)?;
        }
    }
    Some(log.events)
}

fn rank(e: &Value) -> u8 {
    if e["status"] != "unread" {
        2
    } else if e["severity"] == "needs-you" {
        0
    } else {
        1
    }
}

pub fn list(root: &Path, args: &[&str]) -> Option<String> {
    let args = args.strip_prefix(&["list"]).unwrap_or(args);
    if !args.contains(&"--json") {
        return None;
    }
    let mut iter = args.iter();
    while let Some(s) = iter.next() {
        match *s {
            "--json" | "--all" => (),
            "--limit" => {
                iter.next()?.parse::<i64>().ok()?;
            }
            _ => return None,
        }
    }
    let now = SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .ok()?
        .as_secs_f64();
    let updated = format!("{now:.1}").parse::<f64>().ok()?;
    let events = events(root)?;
    let unread = events.iter().filter(|e| rank(e) < 2).count();
    let needs = events.iter().filter(|e| rank(e) == 0).count();
    // Newer append wins a retention tie. Presentation ties keep replay order.
    let mut rows = events
        .iter()
        .enumerate()
        .map(|(i, e)| Some((i, e, timestamp(e)?)))
        .collect::<Option<Vec<_>>>()?;
    rows.sort_by(|a, b| {
        rank(a.1)
            .cmp(&rank(b.1))
            .then_with(|| b.2.partial_cmp(&a.2).unwrap())
            .then(b.0.cmp(&a.0))
    });
    rows.truncate(60);
    rows.sort_by(|a, b| b.2.partial_cmp(&a.2).unwrap().then(a.0.cmp(&b.0)));
    let mut doc = json!({"version":1, "updated":updated, "unread":unread, "needs_you":needs,
        "events":rows.iter().map(|r| r.1).collect::<Vec<_>>()});
    doc.sort_all_objects();
    Some(dumps(&doc, 1))
}
