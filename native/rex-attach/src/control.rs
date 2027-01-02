use crate::{
    deadline, keep, tty,
    typed::{Typed, ACTION},
    wire::{Endpoint, Ws, CONTROL},
    Client, Error, Result, Revision,
};
use serde_json::{json, Value};
use std::{collections::HashMap, os::fd::RawFd, time::Instant};

/// The same range as kittymux_rexattach: every call was run at each of them, with the same answers.
const API: std::ops::RangeInclusive<u64> = 20..=76;

fn mismatch(lowest: u64, highest: u64) -> Error {
    Error::Revision(if lowest > *API.end() {
        Revision::Newer
    } else if highest < *API.start() {
        Revision::Older
    } else {
        Revision::Unknown
    })
}
/// Rex closes with a sentence: "no common API revision: server speaks 0 to 76, client needs ...".
fn told(reason: &[u8]) -> Error {
    let reason = String::from_utf8_lossy(reason);
    let range = reason.split_once("server speaks ").and_then(|(_, rest)| {
        let mut words = rest.split([' ', ',']);
        let lowest = words.next()?.parse().ok()?;
        let highest = words.nth(1)?.parse().ok()?;
        Some(mismatch(lowest, highest))
    });
    range.unwrap_or(Error::Revision(Revision::Unknown))
}

macro_rules! terminal {
    ($name:literal) => {
        concat!("com.superlogical.terminal.", $name)
    };
}
pub(crate) use terminal;
const TERM: &str = "com.superlogical.terminal";
const PORTS: &str = terminal!("ports");
pub fn rows(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
fn matches(row: &Value, key: &str, query: &str) -> bool {
    row["label"] == query
        || row[key]
            .as_str()
            .is_some_and(|s| s == query || s.split_once(':').is_some_and(|(_, id)| id == query))
}

pub struct Control {
    pub ws: Ws,
    id: Value,
    next: u64,
    /// Requests sent before anybody waits for their answer, and answers nobody has taken yet.
    pub sent: Vec<(String, String)>,
    answers: HashMap<String, Value>,
    pub typed: Typed,
}
impl Control {
    pub fn request(&mut self, method: &str, payload: &Value) -> (String, String) {
        self.next += 1;
        let id = self.next.to_string();
        let text = json!({"type":"request","id":id,"method":method,"payload":payload}).to_string();
        (id, text)
    }

    /// Send these now. `call` with the same words takes the answer: one round trip for all of them.
    fn ahead(&mut self, requests: &[(&str, Value)]) -> Result<()> {
        for (method, payload) in requests {
            let (id, text) = self.request(method, payload);
            self.ws.send(1, text.as_bytes())?;
            self.sent.push((format!("{method} {payload}"), id));
        }
        Ok(())
    }
}
/// An answer that says no, or no answer at all.
pub fn refusal(msg: &Value, method: &'static str) -> Result<()> {
    if !msg["error"].is_null() && msg["error"] != false {
        // Asked about a block that left its session, own_block answers 400 where the others answer 404.
        let status = msg["error"]["status"].as_u64();
        let gone = status == Some(404) || status == Some(400) && method == "session.own_block";
        return Err(Error::Declined(method, gone));
    }
    if !msg["payload"].is_object() {
        return Err(Error::Protocol("invalid Rex result"));
    }
    Ok(())
}
fn parse((op, body): (u8, Vec<u8>)) -> Result<Value> {
    if op == 1 {
        if let Ok(msg @ Value::Object(_)) = serde_json::from_slice(&body) {
            return Ok(msg);
        }
    }
    Err(Error::Protocol("invalid Rex control message"))
}

impl Client {
    /// A control connection in a revision both sides speak. To a far machine the `first` request travels with the hello.
    pub fn greet(&mut self, ws: Option<Ws>, first: (&str, &Value)) -> Result<()> {
        let mut hello = json!({"type":"hello","api_revision":API.end(),"api_min_revision":API.start(),"client":{"kind":"cli","name":"kirx"}});
        if !self.token.is_null() {
            hello["reconnect_token"] = self.token.clone();
        }
        let hello = hello.to_string();
        let far = matches!(self.endpoint, Endpoint::Link(..));
        // Opening the SSH session can take longer than all the requests after the upgrade.
        if far && self.data.is_none() && self.hold.is_none() {
            self.open_ahead()?;
        }
        let (ws, said) = match ws {
            Some(ws) => (ws, false),
            None if far => {
                let text = json!({"type":"request","id":"1","method":first.0,"payload":first.1});
                let both = [hello.clone(), text.to_string()];
                (Ws::open_saying(&self.endpoint, CONTROL, &both)?, true)
            }
            None => (Ws::open(&self.endpoint, CONTROL)?, false),
        };
        let mut ctrl = Control {
            ws,
            id: Value::Null,
            next: said.into(),
            sent: Vec::new(),
            answers: HashMap::new(),
            typed: Typed::default(),
        };
        if said {
            ctrl.sent
                .push((format!("{} {}", first.0, first.1), "1".into()));
        } else {
            ctrl.ws.send(1, hello.as_bytes())?;
        }
        let msg = match self.receive(&mut ctrl.ws) {
            Err(Error::Closed(1008)) => return Err(told(&ctrl.ws.reason)),
            msg => parse(msg?)?,
        };
        if msg["type"] != "welcome" || msg["protocol"] != CONTROL {
            return Err(Error::Protocol("invalid Rex control welcome"));
        }
        // Rex leaves the revision out when it is 0.
        let revision = match msg.get("api_revision") {
            None => Some(0),
            Some(n) => n.as_u64(),
        };
        match revision {
            Some(n) if API.contains(&n) => (),
            Some(n) => return Err(mismatch(n, n)),
            None => return Err(Error::Revision(Revision::Unknown)),
        }
        self.token = msg["client"]["reconnect_token"].clone();
        ctrl.id = msg["client"]["id"].clone();
        self.control = Some(ctrl);
        Ok(())
    }
    pub fn connect(&mut self, query: Option<&str>, ws: Option<Ws>) -> Result<()> {
        let first = if self.target.is_null() {
            ("session.list", json!({}))
        } else {
            let session = json!({"session_id":self.target["session_id"]});
            ("session.attach", session)
        };
        self.greet(ws, (first.0, &first.1))?;
        if let Some(query) = query.filter(|_| self.target.is_null()) {
            let (sid, bid) = self.resolve(query)?;
            if !sid.is_string() || !bid.is_string() {
                return Err(Error::Protocol("invalid terminal target"));
            }
            self._claim = keep::claim(bid.as_str().unwrap())?;
            self.target = json!({"session_id":sid,"block_id":bid});
        } else if self.target["block_id"] == "" {
            let sid = self.target["session_id"].clone();
            let (_, bid) = self.focused(&sid)?;
            self.target["block_id"] = bid;
        } else {
            self.call(first.0, first.1)?;
        }
        self.size = Default::default();
        if !matches!(self.endpoint, Endpoint::Unix(_)) {
            self.ask_ahead()?;
        }
        self.own("request")?;
        self.size_now()?;
        self.out.clear();
        self.read_ports()?;
        match self.terminal("com.superlogical.terminal.program_status", json!({})) {
            Ok(res) => {
                for r in rows(&res["records"]) {
                    self.out.record(r)
                }
            }
            Err(Error::Declined(..)) => (), // Older servers can decline this optional method.
            Err(e) => return Err(e),
        }
        if self.data.is_some() {
            self.control.as_mut().unwrap().sent.clear();
        }
        self.out.publish()
    }

    /// What follows does not depend on each other's answers, so ask for all of it at once.
    fn ask_ahead(&mut self) -> Result<()> {
        let with = |args: Value| {
            let mut payload = self.target.clone();
            payload["args"] = args;
            payload
        };
        let mut all = vec![("session.own_block", self.own_request("request"))];
        all.extend(self.first_size()?);
        all.push((ACTION, self.action(PORTS, json!({}))));
        all.push((terminal!("program_status"), with(json!({}))));
        if self.data.is_none() {
            all.push(("data.connect", self.ticket_request()));
            all.push(("com.superlogical.terminal.process", with(json!({}))));
        }
        self.control.as_mut().unwrap().ahead(&all)
    }

    fn read_ports(&mut self) -> Result<()> {
        match self.call_in_line(PORTS, json!({})) {
            Ok(res) => self.out.ports(rows(&res["ports"])),
            Err(Error::Declined(..)) => self.out.ports(&[]),
            Err(e) => return Err(e),
        }
        Ok(())
    }

    pub fn restore_control(&mut self, ws: Option<Ws>) -> Result<()> {
        if self.control.is_none() {
            self.connect(None, ws)
        } else {
            self.read_ports()?;
            self.out.publish()
        }
    }

    fn focused(&mut self, sid: &Value) -> Result<(Value, Value)> {
        let result = self.call("session.attach", json!({"session_id":sid}))?;
        let view = &result["view"];
        let windows = rows(&view["windows"]);
        let focus = windows
            .iter()
            .find(|w| w["window_id"] == view["active_window_id"])
            .map(|w| &w["focused_block_id"]);
        let blocks: Vec<_> = windows
            .iter()
            .flat_map(|w| rows(&w["layers"]))
            .flat_map(|l| rows(&l["blocks"]))
            .filter(|b| b["creator_name"] == TERM)
            .map(|b| &b["block_id"])
            .collect();
        if let Some(id) = focus.filter(|id| blocks.contains(id)) {
            return Ok((sid.clone(), id.clone()));
        }
        if blocks.len() == 1 {
            return Ok((sid.clone(), blocks[0].clone()));
        }
        Err(Error::Protocol(
            "Rex session has no focused terminal. Use a terminal block ID.",
        ))
    }

    fn resolve(&mut self, query: &str) -> Result<(Value, Value)> {
        let list = self.call("session.list", json!({}))?;
        let sessions = rows(&list["sessions"]);
        let mut matching = sessions.iter().filter(|s| matches(s, "session_id", query));
        if let Some(session) = matching.next() {
            if matching.next().is_some() {
                return Err(Error::Protocol(
                    "Rex session name is ambiguous. Use its full session ID.",
                ));
            }
            return self.focused(&session["session_id"]);
        }
        self.call("session.attach_all", json!({"event_scope":"session"}))?;
        let mut target = None;
        for session in sessions {
            let sid = &session["session_id"];
            let blocks = self.call("session.list_blocks", json!({"session_id":sid}))?;
            for b in rows(&blocks["blocks"]) {
                if b["creator_name"] == TERM && matches(b, "block_id", query) {
                    if target.is_some() {
                        return Err(Error::Protocol(
                            "Rex terminal block name is ambiguous. Use its full block ID.",
                        ));
                    }
                    target = Some((sid.clone(), b["block_id"].clone()));
                }
            }
        }
        let target = target.ok_or(Error::Protocol(
            "No Rex session or terminal block matches that name or ID.",
        ))?;
        self.call("session.attach", json!({"session_id":target.0}))?;
        Ok(target)
    }

    pub fn call(&mut self, method: &'static str, payload: Value) -> Result<Value> {
        let ctrl = self.control.as_mut().unwrap();
        let words = format!("{method} {payload}");
        let id = match ctrl.sent.iter().position(|(sent, _)| *sent == words) {
            Some(at) => ctrl.sent.remove(at).1,
            None => {
                let (id, text) = ctrl.request(method, &payload);
                ctrl.ws.send(1, text.as_bytes())?;
                id
            }
        };
        let deadline = deadline();
        loop {
            let ctrl = self.control.as_mut().unwrap();
            let taken = ctrl.answers.remove(&id);
            if taken.is_none() {
                let Some(msg) = ctrl.ws.message()? else {
                    self.readable(self.control.as_ref().unwrap().ws.fd(), deadline)?;
                    self.control.as_mut().unwrap().ws.read()?;
                    continue;
                };
                let msg = parse(msg)?;
                if msg["type"] == "event" {
                    self.event(&msg)?;
                } else if !self.answered(&msg)? {
                    if let Some(id) = msg["id"].as_str().map(str::to_owned) {
                        let ctrl = self.control.as_mut().unwrap();
                        ctrl.answers.insert(id, msg);
                    }
                }
            }
            if let Some(mut msg) = taken {
                refusal(&msg, method)?;
                return Ok(msg["payload"].take());
            }
        }
    }

    /// Until the control connection has something, draw what the program prints.
    pub fn draw_meanwhile(&mut self, answer: RawFd, deadline: Instant) -> Result<()> {
        while self.broken.is_none() && self.ended.is_none() {
            let Some(data) = self.data.as_mut() else {
                break; // between two streams
            };
            let [answered, printed] = tty::either(answer, data.fd(), deadline)?;
            if printed {
                match data.read().and_then(|()| self.output()) {
                    Ok(ended) => self.ended = ended,
                    Err(err @ (Error::Io(_) | Error::Closed(_))) => self.broken = Some(err),
                    Err(err) => return Err(err),
                }
            }
            if answered {
                break;
            }
        }
        Ok(())
    }

    pub fn terminal(&mut self, name: &'static str, args: Value) -> Result<Value> {
        let mut payload = self.target.clone();
        payload["args"] = args;
        self.call(name, payload)
    }
    pub fn own(&mut self, mode: &str) -> Result<()> {
        let res = self.call("session.own_block", self.own_request(mode))?;
        for b in rows(&res["blocks"]) {
            if b["block_id"] == self.target["block_id"] {
                self.owner(&b["owner"]);
            }
        }
        Ok(())
    }
    fn own_request(&self, mode: &str) -> Value {
        json!({"session_id":self.target["session_id"],"block_ids":[self.target["block_id"]],"mode":mode})
    }
    fn owner(&mut self, id: &Value) {
        self.owned = id.is_null() || *id == self.control.as_ref().unwrap().id;
    }
    fn event(&mut self, event: &Value) -> Result<()> {
        let event = if event["type"] == "event" {
            &event["payload"]
        } else {
            event
        };
        let data = &event["payload"];
        let inner = &data["event"];
        let block = &inner["payload"];
        if self.target.is_null()
            || event["type"] != "session_event"
            || data["session_id"] != self.target["session_id"]
            || block["block_id"] != self.target["block_id"]
        {
            return Ok(());
        }
        if inner["type"] == "block_owner_changed" {
            self.owner(&block["owner"]);
        } else if inner["type"] == "block_event" && block["creator_name"] == TERM {
            let p = &block["payload"];
            match block["name"].as_str() {
                Some("ports_changed") if p.is_object() => self.out.ports(rows(&p["ports"])),
                Some("program_status_changed") => self.out.record(&p["record"]),
                Some("program_status_removed") => self.out.remove(rows(&p["ids"])),
                _ => return Ok(()),
            }
            self.out.publish()?;
        }
        Ok(())
    }

    pub fn drain(&mut self, readable: bool) -> Result<()> {
        if readable {
            self.control.as_mut().unwrap().ws.read()?;
        }
        while let Some((op, body)) = self.control.as_mut().unwrap().ws.message()? {
            if op == 1 {
                if let Ok(msg) = serde_json::from_slice(&body) {
                    if !self.answered(&msg)? {
                        self.event(&msg)?;
                    }
                }
            }
        }
        Ok(())
    }
}
