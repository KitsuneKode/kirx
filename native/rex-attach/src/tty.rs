//! Linux terminal and signal syscalls. A blocked signal remains readable even
//! if it arrived between the last check and poll.
use crate::{Error, Result};
use std::{
    fs::{File, OpenOptions},
    io::{self, IsTerminal, Read, Write},
    os::{
        fd::{AsRawFd, FromRawFd, RawFd},
        unix::fs::OpenOptionsExt,
    },
    time::Instant,
};

fn check(n: i32) -> io::Result<i32> {
    if n < 0 {
        Err(io::Error::last_os_error())
    } else {
        Ok(n)
    }
}

pub fn nonblock(fd: RawFd) -> io::Result<()> {
    // SAFETY: these two fcntl operations use integer arguments only.
    unsafe {
        check(libc::fcntl(
            fd,
            libc::F_SETFL,
            check(libc::fcntl(fd, libc::F_GETFL))? | libc::O_NONBLOCK,
        ))?;
    }
    Ok(())
}

fn signal_fd(signals: &[i32]) -> io::Result<File> {
    // SAFETY: initialized mask, no callbacks. This single-threaded executable
    // owns the mask until exit. signalfd(-1, ...) returns a new descriptor.
    unsafe {
        let mut mask = std::mem::zeroed();
        check(libc::sigemptyset(&mut mask))?;
        for &s in signals {
            check(libc::sigaddset(&mut mask, s))?;
        }
        check(libc::sigprocmask(
            libc::SIG_BLOCK,
            &mask,
            std::ptr::null_mut(),
        ))?;
        Ok(File::from_raw_fd(check(libc::signalfd(
            -1,
            &mask,
            libc::SFD_NONBLOCK | libc::SFD_CLOEXEC,
        ))?))
    }
}

/// Another program takes over this process, and would inherit what is blocked. One that came already ends it here.
pub fn unblock() {
    // SAFETY: an initialized, empty set.
    unsafe {
        let mut mask = std::mem::zeroed();
        libc::sigemptyset(&mut mask);
        libc::sigprocmask(libc::SIG_SETMASK, &mask, std::ptr::null_mut());
    }
}

fn poll(fds: &mut [libc::pollfd], deadline: Option<Instant>) -> Result<()> {
    loop {
        let ms = deadline.map_or(-1, |t| {
            let left = t.saturating_duration_since(Instant::now());
            left.as_nanos().div_ceil(1_000_000).min(i32::MAX as u128) as i32
        });
        // SAFETY: poll has exclusive use of exactly this slice for the call.
        let n = unsafe { libc::poll(fds.as_mut_ptr(), fds.len() as _, ms) };
        if n >= 0 {
            return Ok(());
        }
        let e = io::Error::last_os_error();
        if e.kind() != io::ErrorKind::Interrupted {
            return Err(e.into());
        }
    }
}
fn watch(fd: RawFd) -> libc::pollfd {
    libc::pollfd {
        fd,
        events: libc::POLLIN,
        revents: 0,
    }
}
/// Which of the two can be read? At least one, or it is an error.
pub fn either(a: RawFd, b: RawFd, deadline: Instant) -> Result<[bool; 2]> {
    let mut fds = [watch(a), watch(b)];
    poll(&mut fds, Some(deadline))?;
    match fds.map(|p| p.revents != 0) {
        [false, false] => Err(Error::Io(io::ErrorKind::TimedOut)),
        ready => Ok(ready),
    }
}
pub fn readable(fd: RawFd, deadline: Instant) -> Result<()> {
    let mut fds = [watch(fd)];
    if deadline > Instant::now() {
        poll(&mut fds, Some(deadline))?;
        if fds[0].revents != 0 {
            return Ok(());
        }
    }
    Err(Error::Io(io::ErrorKind::TimedOut))
}

/// Readable after the computer slept: the kernel cancels this timer when the wall clock jumps. Nothing ticks.
fn wake_clock() -> Option<File> {
    // SAFETY: a new descriptor with one owner, and a fully initialized time that outlives the call.
    unsafe {
        let fd = libc::timerfd_create(libc::CLOCK_REALTIME, libc::TFD_NONBLOCK | libc::TFD_CLOEXEC);
        let file = check(fd).ok().map(|fd| File::from_raw_fd(fd))?;
        let mut when: libc::itimerspec = std::mem::zeroed();
        when.it_value.tv_sec = 1 << 32;
        let flags = libc::TFD_TIMER_ABSTIME | libc::TFD_TIMER_CANCEL_ON_SET;
        check(libc::timerfd_settime(
            fd,
            flags,
            &when,
            std::ptr::null_mut(),
        ))
        .ok()
        .map(|_| file)
    }
}

/// Readable when an IPv4 address or any route comes or goes. Open only while a remote pane is without its server.
pub fn network_events() -> Option<File> {
    // SAFETY: a new descriptor with one owner, and a zeroed address of the right type and size.
    unsafe {
        let fd = check(libc::socket(
            libc::AF_NETLINK,
            libc::SOCK_RAW | libc::SOCK_NONBLOCK | libc::SOCK_CLOEXEC,
            libc::NETLINK_ROUTE,
        ))
        .ok()?;
        let file = File::from_raw_fd(fd);
        let mut addr: libc::sockaddr_nl = std::mem::zeroed();
        addr.nl_family = libc::AF_NETLINK as _;
        addr.nl_groups =
            (libc::RTMGRP_IPV4_IFADDR | libc::RTMGRP_IPV4_ROUTE | libc::RTMGRP_IPV6_ROUTE) as _;
        let size = std::mem::size_of_val(&addr) as _;
        check(libc::bind(fd, std::ptr::addr_of!(addr).cast(), size))
            .ok()
            .map(|_| file)
    }
}

pub fn plain(text: &str) -> String {
    text.chars().filter(|c| matches!(c, ' '..='~')).collect()
}

pub fn discard(from: &mut File) {
    while from.read(&mut [0; 65536]).is_ok_and(|n| n > 0) {}
}

/// Stdin's buffered reader could retain bytes past the next poll, so read the descriptor itself. 0 is the end.
pub fn read_keys(buf: &mut [u8]) -> usize {
    // SAFETY: at most buf.len() bytes go into this writable slice.
    unsafe { libc::read(0, buf.as_mut_ptr().cast(), buf.len()) }.max(0) as usize
}

#[derive(Default, Copy, Clone, PartialEq)]
pub struct Size {
    pub columns: u16,
    pub rows: u16,
    cell: (u16, u16),
}
impl Size {
    /// As Rex takes it. Programs that draw pictures need the size of a cell, when the terminal says it.
    pub fn json(&self) -> serde_json::Value {
        let mut size = serde_json::json!({"columns":self.columns,"rows":self.rows});
        if self.cell.0 != 0 && self.cell.1 != 0 {
            size["cell_width_px"] = self.cell.0.into();
            size["cell_height_px"] = self.cell.1.into();
        }
        size
    }
}
pub fn size() -> Result<Size> {
    // SAFETY: TIOCGWINSZ fills one winsize on success.
    let size = unsafe {
        let mut size: libc::winsize = std::mem::zeroed();
        check(libc::ioctl(0, libc::TIOCGWINSZ, &mut size))?;
        size
    };
    let cell = |pixels: u16, cells: u16| pixels.checked_div(cells).unwrap_or(0);
    Ok(Size {
        columns: size.ws_col,
        rows: size.ws_row,
        cell: (
            cell(size.ws_xpixel, size.ws_col),
            cell(size.ws_ypixel, size.ws_row),
        ),
    })
}

pub struct Tty {
    pub keys: crate::input::Input,
    clock: Option<File>,
    original: libc::termios,
    resize: File,
    stop: File,
    output: File,
}
impl Tty {
    pub fn open() -> Result<Self> {
        if !io::stdin().is_terminal() || !io::stdout().is_terminal() {
            return Err(Error::Protocol("run rex attach in a terminal pane"));
        }
        let resize = signal_fd(&[libc::SIGWINCH])?;
        let stop = signal_fd(&[libc::SIGTERM, libc::SIGHUP, libc::SIGINT])?;
        // Own a separate open file description. O_NONBLOCK must not leak to the shell.
        let output = OpenOptions::new()
            .write(true)
            .custom_flags(libc::O_NOCTTY | libc::O_NONBLOCK)
            .open("/proc/self/fd/1")?;
        // SAFETY: both termios values have the correct layout and live through each call.
        unsafe {
            let mut original = std::mem::zeroed();
            check(libc::tcgetattr(0, &mut original))?;
            let mut raw = original;
            libc::cfmakeraw(&mut raw);
            check(libc::tcsetattr(0, libc::TCSANOW, &raw))?;
            Ok(Self {
                keys: Default::default(),
                clock: wake_clock(),
                original,
                resize,
                stop,
                output,
            })
        }
    }
    /// Readable after the computer slept, or -1.
    pub fn clock(&self) -> RawFd {
        self.clock.as_ref().map_or(-1, |f| f.as_raw_fd())
    }
    pub fn read_clock(&mut self) {
        if let Some(clock) = &mut self.clock {
            let _ = clock.read(&mut [0; 8]); // ECANCELED is the answer we wait for
        }
    }
    /// Input, the three given descriptors (-1 is none), and a new size. A stop signal is Detach.
    pub fn ready(&mut self, fds: [RawFd; 3], deadline: Option<Instant>) -> Result<[bool; 5]> {
        let mut fds = [
            watch(0),
            watch(fds[0]),
            watch(fds[1]),
            watch(fds[2]),
            watch(self.resize.as_raw_fd()),
            watch(self.stop.as_raw_fd()),
        ];
        poll(&mut fds, deadline)?;
        let [input, a, b, c, resize, stop] = fds.map(|p| p.revents != 0);
        if stop {
            return Err(Error::Detach);
        }
        if resize {
            self.resize
                .read_exact(&mut [0; std::mem::size_of::<libc::signalfd_siginfo>()])?;
        }
        Ok([input, a, b, c, resize])
    }
    pub fn write(&mut self, mut bytes: &[u8]) -> Result<()> {
        while !bytes.is_empty() {
            match self.output.write(bytes) {
                Ok(0) => return Err(Error::Detach),
                Ok(n) => bytes = &bytes[n..],
                Err(e) if e.kind() == io::ErrorKind::WouldBlock => {
                    let mut fds = [watch(self.stop.as_raw_fd()), watch(self.output.as_raw_fd())];
                    fds[1].events = libc::POLLOUT;
                    poll(&mut fds, None)?;
                    if fds[0].revents != 0 {
                        return Err(Error::Detach);
                    }
                }
                Err(_) => return Err(Error::Detach),
            }
        }
        Ok(())
    }
}
impl Drop for Tty {
    fn drop(&mut self) {
        // SAFETY: restore exactly what tcgetattr supplied, even on protocol errors.
        unsafe {
            libc::tcsetattr(0, libc::TCSANOW, &self.original);
        }
    }
}
