use crate::{
    deadline, tty,
    wire::{Endpoint, Ws, CONTROL},
    Client, Error, Result, Revision,
};
use serde_json::{json, Value};
use std::time::Instant;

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

pub const TERM: &str = "com.superlogical.terminal";
pub fn rows(v: &Value) -> &[Value] {
    v.as_array().map_or(&[], Vec::as_slice)
}
pub fn matches(row: &Value, key: &str, query: &str) -> bool {
    row["label"] == query
        || row[key]
            .as_str()
            .is_some_and(|s| s == query || s.split_once(':').is_some_and(|(_, id)| id == query))
}

pub struct Control {
    pub ws: Ws,
    id: Value,
    next: u64,
}
pub enum Heard {
    Event(Value),
    Answer(Value),
}
impl Control {
    /// A control connection in a revision both sides speak, and the token that continues it.
    pub fn open(endpoint: &Endpoint, ws: Option<Ws>, token: &Value) -> Result<(Self, Value)> {
        let mut ctrl = Control {
            ws: match ws {
                Some(ws) => ws,
                None => Ws::open(endpoint, CONTROL)?,
            },
            id: Value::Null,
            next: 0,
        };
        let mut hello = json!({"type":"hello","api_revision":API.end(),"api_min_revision":API.start(),"client":{"kind":"cli","name":"kirx"}});
        if !token.is_null() {
            hello["reconnect_token"] = token.clone();
        }
        ctrl.ws.send(1, hello.to_string().as_bytes())?;
        let msg = match ctrl.receive(deadline()) {
            Err(Error::Closed(1008)) => return Err(told(&ctrl.ws.reason)),
            msg => msg?,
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
        ctrl.id = msg["client"]["id"].clone();
        Ok((ctrl, msg["client"]["reconnect_token"].clone()))
    }
    fn receive(&mut self, deadline: Instant) -> Result<Value> {
        let (op, body) = self.ws.receive(deadline)?;
        if op == 1 {
            if let Ok(msg @ Value::Object(_)) = serde_json::from_slice(&body) {
                return Ok(msg);
            }
        }
        Err(Error::Protocol("invalid Rex control message"))
    }
    pub fn ask(&mut self, method: &str, payload: Value) -> Result<String> {
        self.next += 1;
        let id = self.next.to_string();
        let req = json!({"type":"request","id":id,"method":method,"payload":payload});
        self.ws.send(1, req.to_string().as_bytes())?;
        Ok(id)
    }
    /// The next event, or the answer to what was asked.
    pub fn hear(&mut self, id: &str, method: &'static str, deadline: Instant) -> Result<Heard> {
        loop {
            let mut msg = self.receive(deadline)?;
            if msg["type"] == "event" {
                return Ok(Heard::Event(msg));
            }
            if msg["type"] == "response" && msg["id"] == id {
                if !msg["error"].is_null() && msg["error"] != false {
                    // Asked about a block that left its session, own_block answers 400 where the others answer 404.
                    let status = msg["error"]["status"].as_u64();
                    let gone =
                        status == Some(404) || status == Some(400) && method == "session.own_block";
                    return Err(Error::Declined(method, gone));
                }
                if !msg["payload"].is_object() {
                    return Err(Error::Protocol("invalid Rex result"));
                }
                return Ok(Heard::Answer(msg["payload"].take()));
            }
        }
    }
}

impl Client {
    pub fn connect(&mut self, query: Option<&str>, ws: Option<Ws>) -> Result<()> {
        let (ctrl, token) = Control::open(&self.endpoint, ws, &self.token)?;
        self.control = Some(ctrl);
        self.token = token;
        self.adopt(query)
    }
    /// The terminal at the other end of a new control connection: size, ports and status.
    pub fn adopt(&mut self, query: Option<&str>) -> Result<()> {
        if let Some(query) = query {
            let (sid, bid) = self.resolve(query)?;
            if !sid.is_string() || !bid.is_string() {
                return Err(Error::Protocol("invalid terminal target"));
            }
            self._claim = crate::keep::claim(bid.as_str().unwrap())?;
            self.target = json!({"session_id":sid,"block_id":bid});
        } else {
            self.call(
                "session.attach",
                json!({"session_id":self.target["session_id"]}),
            )?;
        }
        self.own("request")?;
        self.size = Default::default();
        self.resize()?;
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
        self.out.publish()
    }

    fn read_ports(&mut self) -> Result<()> {
        match self.terminal("com.superlogical.terminal.ports", json!({})) {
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
            let sid = &session["session_id"];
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
            return Err(Error::Protocol(
                "Rex session has no focused terminal. Use a terminal block ID.",
            ));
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
        let id = self.control.as_mut().unwrap().ask(method, payload)?;
        let deadline = deadline();
        loop {
            match self.control.as_mut().unwrap().hear(&id, method, deadline)? {
                Heard::Event(event) => self.event(&event)?,
                Heard::Answer(answer) => return Ok(answer),
            }
        }
    }

    pub fn terminal(&mut self, name: &'static str, args: Value) -> Result<Value> {
        let mut payload = self.target.clone();
        payload["args"] = args;
        self.call(name, payload)
    }
    pub fn resize(&mut self) -> Result<()> {
        let size = tty::size()?;
        if size.columns != 0 && size.rows != 0 && size != self.size {
            self.terminal("com.superlogical.terminal.resize", size.json())?;
            self.size = size;
        }
        Ok(())
    }
    pub fn own(&mut self, mode: &str) -> Result<()> {
        let res=self.call("session.own_block",json!({"session_id":self.target["session_id"],"block_ids":[self.target["block_id"]],"mode":mode}))?;
        for b in rows(&res["blocks"]) {
            if b["block_id"] == self.target["block_id"] {
                self.owner(&b["owner"]);
            }
        }
        Ok(())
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
                    self.event(&msg)?;
                }
            }
        }
        Ok(())
    }
}
