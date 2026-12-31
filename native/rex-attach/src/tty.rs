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

pub struct Tty {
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
                original,
                resize,
                stop,
                output,
            })
        }
    }
    pub fn size(&self) -> Result<(u16, u16)> {
        // SAFETY: TIOCGWINSZ fills one winsize on success.
        unsafe {
            let mut size: libc::winsize = std::mem::zeroed();
            check(libc::ioctl(0, libc::TIOCGWINSZ, &mut size))?;
            Ok((size.ws_col, size.ws_row))
        }
    }
    pub fn ready(
        &mut self,
        control: RawFd,
        data: RawFd,
        deadline: Option<Instant>,
    ) -> Result<[bool; 4]> {
        let mut fds = [
            watch(0),
            watch(control),
            watch(data),
            watch(self.resize.as_raw_fd()),
            watch(self.stop.as_raw_fd()),
        ];
        poll(&mut fds, deadline)?;
        let [input, ctrl, output, resize, stop] = fds.map(|p| p.revents != 0);
        if stop {
            return Err(Error::Detach);
        }
        if resize {
            self.resize
                .read_exact(&mut [0; std::mem::size_of::<libc::signalfd_siginfo>()])?;
        }
        Ok([input, ctrl, output, resize])
    }
    pub fn pause(&self, deadline: Instant) -> Result<()> {
        let mut fds = [watch(self.stop.as_raw_fd())];
        poll(&mut fds, Some(deadline))?;
        if fds[0].revents != 0 {
            return Err(Error::Detach);
        }
        Ok(())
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
