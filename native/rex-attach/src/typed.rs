//! Keys go out at once and in order, and their answers are taken later: on a far machine every wait is felt.
//! Only `client.action` keeps the order of two requests on one connection. Two plain `terminal.write` overtake each
//! other. A server that does not say it has this line (`ordered_after`) gets one write at a time. Twin: kittymux_rextyped.py.
use crate::{control::terminal, tty, Client, Error, Result, TIMEOUT};
use serde_json::{json, Value};
use std::{collections::VecDeque, os::fd::RawFd, time::Instant};

pub const WRITE: &str = terminal!("write");
const RESIZE: &str = terminal!("resize");
pub const ACTION: &str = "client.action";
/// What may be without an answer. It fits the buffer of a local socket, so sending does not block, even when nobody reads.
const MANY: usize = 64;
const MUCH: usize = 32 << 10;
/// Closes a paste nobody knows the state of. A shell at its prompt takes an end alone for a key, and an empty paste for nothing.
const EITHER: &str = "\x1b[200~\x1b[201~";

struct Sent {
    id: String,
    method: &'static str,
    size: usize,
    /// What ends the paste the program is inside of after these keys. None: no keys.
    paste: Option<&'static str>,
}
#[derive(Default)]
pub struct Typed {
    /// The server has said that it keeps the order.
    pub ordered: bool,
    sent: VecDeque<Sent>,
    bytes: usize,
    /// The next answer comes by then, or the line is dead.
    pub due: Option<Instant>,
}
impl Typed {
    fn push(&mut self, sent: Sent) {
        self.bytes += sent.size;
        self.due = self.due.or_else(|| Some(Instant::now() + TIMEOUT));
        self.sent.push_back(sent);
    }
    fn take(&mut self, id: &str) -> Option<Sent> {
        let at = self.sent.iter().position(|s| s.id == id)?;
        let sent = self.sent.remove(at)?;
        self.bytes -= sent.size;
        self.due = (!self.sent.is_empty()).then(|| Instant::now() + TIMEOUT);
        Some(sent)
    }
    fn full(&self) -> bool {
        self.sent.len() >= MANY || self.bytes >= MUCH
    }
    pub fn has_keys(&self) -> bool {
        self.sent.iter().any(|s| s.paste.is_some())
    }
    /// The program is in the state `now`, or in one that the keys on their way bring.
    fn paste(&self, now: &'static str) -> &'static str {
        let same = self.sent.iter().filter_map(|s| s.paste).all(|p| p == now);
        if same {
            now
        } else {
            EITHER
        }
    }
}

impl Client {
    fn typed(&mut self) -> &mut Typed {
        &mut self.control.as_mut().unwrap().typed
    }
    pub fn action(&self, name: &str, args: Value) -> Value {
        let mut payload = self.target.clone();
        payload["action"] = name.into();
        payload["args"] = args;
        payload
    }
    /// A call that waits for its answer, but keeps its place behind the keys where the server can do that.
    pub fn call_in_line(&mut self, name: &'static str, args: Value) -> Result<Value> {
        match self.call(ACTION, self.action(name, args.clone())) {
            Ok(mut res) => {
                self.typed().ordered |= res["ordered_after"].is_string();
                Ok(res["result"].take())
            }
            Err(Error::Declined(..)) => self.terminal(name, args), // an older server, or this answer again
            Err(e) => Err(e),
        }
    }
    fn send(&mut self, name: &'static str, args: Value, paste: Option<&'static str>) -> Result<()> {
        let mut payload = self.action(name, args);
        let ctrl = self.control.as_mut().unwrap();
        let mut method = ACTION;
        if !ctrl.typed.ordered {
            payload.as_object_mut().unwrap().remove("action");
            method = name;
        }
        let (id, text) = ctrl.request(method, &payload);
        // From here on it counts as sent, also when sending fails.
        ctrl.typed.push(Sent {
            id,
            method: name,
            size: text.len(),
            paste,
        });
        ctrl.ws.send(1, text.as_bytes())?;
        if ctrl.typed.ordered {
            return Ok(());
        }
        self.settle()
    }
    /// True if this was the answer to something sent here. An error in it is an error now, though nobody waited.
    pub fn answered(&mut self, msg: &Value) -> Result<bool> {
        let sent = msg["id"].as_str().and_then(|id| self.typed().take(id));
        let Some(sent) = sent else { return Ok(false) };
        crate::control::refusal(msg, sent.method)?;
        if let Some(paste) = sent.paste {
            self.far_paste = self.typed().paste(paste);
        }
        Ok(true)
    }
    /// Take answers, and draw what the program prints, until there is `room` for more or nothing is open.
    fn wait_answers(&mut self, room: bool) -> Result<()> {
        loop {
            self.drain(false)?;
            let typed = self.typed();
            let Some(due) = typed.due.filter(|_| !room || typed.full()) else {
                return Ok(());
            };
            let fd = self.control.as_ref().unwrap().ws.fd();
            self.draw_meanwhile(fd, due)?;
            self.readable(fd, due)?;
            self.control.as_mut().unwrap().ws.read()?;
        }
    }
    pub fn room(&mut self) -> Result<()> {
        self.wait_answers(true)
    }
    pub fn settle(&mut self) -> Result<()> {
        match self.control {
            Some(_) => self.wait_answers(false),
            None => Ok(()),
        }
    }
    /// Rex forgets what it has not done yet when the connection closes. The terminal may be gone already, so draw nothing.
    pub fn settle_quietly(&mut self) -> Result<()> {
        let deadline = Instant::now() + TIMEOUT;
        while let Some(ctrl) = self.control.as_mut().filter(|c| c.typed.due.is_some()) {
            let ws = &mut ctrl.ws;
            match ws.message()? {
                Some((_, body)) => {
                    let msg = serde_json::from_slice(&body).unwrap_or_default();
                    let _ = self.answered(&msg);
                }
                None => {
                    tty::readable(ws.fd(), deadline)?;
                    ws.read()?;
                }
            }
        }
        Ok(())
    }
    /// The line is gone, and the answers with it: nobody knows whether those keys arrived. They are never sent again.
    pub fn lose_control(&mut self) {
        if let Some(ctrl) = self.control.take() {
            self.doubt |= ctrl.typed.has_keys();
        }
    }
    /// A key behind the end of the program finds no block. That answer can overtake the end itself, on the other connection.
    pub fn last_words(&mut self, err: Error) -> Result<()> {
        const NOBODY: RawFd = -1;
        match self.draw_meanwhile(NOBODY, Instant::now() + TIMEOUT) {
            Err(Error::Io(_)) => Err(err),
            heard => heard,
        }
    }

    pub fn write_keys(&mut self, mut data: String) -> Result<()> {
        data.insert_str(0, std::mem::take(&mut self.close_paste));
        let after = if self.out.tty.keys.sending_paste() {
            "\x1b[201~"
        } else {
            ""
        };
        if after != self.far_paste {
            self.far_paste = EITHER; // until the answer, either may be true
        }
        self.send(WRITE, json!({"data":data}), Some(after))
    }
    fn new_size(&self) -> Result<Option<((u16, u16), Value)>> {
        let (columns, rows) = self.out.tty.size()?;
        let new = columns != 0 && rows != 0 && (columns, rows) != self.size;
        Ok(new.then(|| ((columns, rows), json!({"columns":columns,"rows":rows}))))
    }
    /// The size in `ask_ahead`, and its answer.
    pub fn first_size(&self) -> Result<Option<(&'static str, Value)>> {
        let size = self.new_size()?;
        Ok(size.map(|(_, args)| (ACTION, self.action(RESIZE, args))))
    }
    pub fn size_now(&mut self) -> Result<()> {
        if let Some((size, args)) = self.new_size()? {
            self.call_in_line(RESIZE, args)?;
            self.size = size;
        }
        Ok(())
    }
    pub fn resize(&mut self) -> Result<()> {
        if let Some((size, args)) = self.new_size()? {
            self.room()?;
            self.send(RESIZE, args, None)?;
            self.size = size;
        }
        Ok(())
    }
}

#[test]
fn what_is_open_is_counted_and_the_paste_state_is_exact() {
    let end = "\x1b[201~";
    let mut typed = Typed::default();
    let push = |typed: &mut Typed, id: usize, size, paste| {
        typed.push(Sent {
            id: id.to_string(),
            method: WRITE,
            size,
            paste,
        })
    };
    push(&mut typed, 0, 9, None);
    assert!(!typed.has_keys() && typed.due.is_some());
    push(&mut typed, 1, 9, Some(end));
    push(&mut typed, 2, 9, Some(end));
    assert!(typed.has_keys() && !typed.full());
    assert_eq!(typed.paste(""), EITHER);
    assert_eq!(typed.take("1").unwrap().paste, Some(end));
    assert_eq!(typed.paste(end), end); // the one still open changes nothing
    assert!(typed.take("1").is_none());
    push(&mut typed, 3, MUCH, Some(""));
    assert!(typed.full());
    assert_eq!(typed.paste(end), EITHER);
    for id in ["3", "0", "2"] {
        assert!(typed.due.is_some() && typed.take(id).is_some());
    }
    assert!(typed.due.is_none() && typed.bytes == 0 && typed.paste("").is_empty());
    for id in 0..MANY {
        assert!(!typed.full());
        push(&mut typed, id, 1, Some(""));
    }
    assert!(typed.full());
}
