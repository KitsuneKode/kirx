//! The drawing kirX's Python asks for (python/kittymux_paintrust.py), where kitty's Python has no Cairo: shapes, text and marks on a
//! picture in memory. Layout, sizes, colours and wording all stay in Python; nothing here decides how kirX looks.
//!
//! Every function of the C interface checks what it is given, takes the one lock, and catches a panic: none may cross into kitty.
//! A function that fails says so and leaves its reason in `kp_error`. Change `ABI` with any change to the interface.
mod canvas;
mod fonts;
mod glyph;
mod svg;
mod text;

#[cfg(test)]
mod tests;

pub use cards_encode::encode; // one library draws the picture and packs it as a PNG

use canvas::{Canvas, Clip, Ink, Layer, Pen};
use glyph::Glyph;
use std::{
    cell::RefCell,
    collections::HashMap,
    os::raw::c_int,
    panic::{catch_unwind, AssertUnwindSafe},
    sync::{Mutex, MutexGuard, Once},
};
use text::{Line, Shape, Style};

pub const ABI: u32 = 4;
const GLYPHS_MAX: usize = 4096;
const FLOATS_MAX: usize = 1 << 16;
const TEXT_MAX: usize = 1 << 20;

pub struct Error(&'static str);
type Result<T> = std::result::Result<T, Error>;

type GlyphKey = (Shape, u32, u8);

/// Everything remembered between calls. One lock: the card draws from a worker thread as well.
#[derive(Default)]
struct State {
    fonts: Option<fonts::Fonts>,
    glyphs: HashMap<GlyphKey, Option<Glyph>>,
}
static STATE: Mutex<Option<State>> = Mutex::new(None);
static LAST: Mutex<String> = Mutex::new(String::new());
static HOOK: Once = Once::new();
thread_local!(static PANIC: RefCell<String> = const { RefCell::new(String::new()) });

fn locked<T>(m: &Mutex<T>) -> MutexGuard<'_, T> {
    m.lock().unwrap_or_else(|broken| broken.into_inner())
}

/// Run `f` with the state; on an error or a panic say why in `kp_error` and answer `failed`.
fn guard<T>(failed: T, f: impl FnOnce(&mut State) -> Result<T>) -> T {
    // This library's own hook: a panic's text must not land in the terminal the card is drawn in.
    HOOK.call_once(|| {
        std::panic::set_hook(Box::new(|info| {
            let _ = PANIC.try_with(|p| *p.borrow_mut() = info.to_string());
            #[cfg(test)]
            eprintln!("{info}");
        }));
    });
    let mut state = locked(&STATE);
    let why = match catch_unwind(AssertUnwindSafe(|| f(state.get_or_insert_default()))) {
        Ok(Ok(done)) => return done,
        Ok(Err(e)) => e.0.to_owned(),
        Err(_) => {
            // Fonts are only ever added, each one whole, and the lines already set point at them; a letter is drawn again.
            if let Some(s) = state.as_mut() {
                s.glyphs.clear();
            }
            PANIC.with(|p| p.borrow().clone())
        }
    };
    *locked(&LAST) = why;
    failed
}

/// # Safety
/// `p` is null or points at `n` values that live for the call.
unsafe fn given<'a, T>(p: *const T, n: usize, max: usize) -> Result<&'a [T]> {
    if n == 0 {
        return Ok(&[]);
    }
    if p.is_null() || n > max || !p.is_aligned() {
        return Err(Error(
            "arguments that are not there, not aligned or too long",
        ));
    }
    Ok(std::slice::from_raw_parts(p, n))
}

/// # Safety
/// `p` is null or a live object of this library that nothing else uses during the call.
unsafe fn live<'a, T>(p: *mut T) -> Result<&'a mut T> {
    p.as_mut().ok_or(Error("no object"))
}

/// # Safety
/// As `given`.
unsafe fn string<'a>(p: *const u8, n: usize) -> Result<&'a str> {
    std::str::from_utf8(given(p, n, TEXT_MAX)?).map_err(|_| Error("text that is not UTF-8"))
}

/// Nothing: everywhere. Four numbers: a rectangle. More: a path inside that rectangle.
fn clip_of(v: &[f32], layer: &Layer) -> Result<Clip> {
    if v.is_empty() {
        return Ok(Clip {
            rect: layer.bounds(),
            shape: None,
        });
    }
    let Some((rect, path)) = v.split_first_chunk::<4>() else {
        return Err(Error("half a clip"));
    };
    if rect.iter().any(|v| !v.is_finite() || v.abs() > 1e6) {
        return Err(Error("a clip that leaves the picture"));
    }
    if path.is_empty() {
        return Ok(Clip {
            rect: *rect,
            shape: None,
        });
    }
    let b = layer.bounds();
    let limit = [
        b[0].max(rect[0]),
        b[1].max(rect[1]),
        b[2].min(rect[2]),
        b[3].min(rect[3]),
    ];
    let fill = Pen {
        width: -1.0,
        round_cap: false,
        round_join: false,
    };
    Ok(match canvas::cover(path, &fill, limit)? {
        Some(shape) => Clip {
            rect: *rect,
            shape: Some(shape),
        },
        None => Clip {
            rect: [0.0; 4],
            shape: None,
        },
    })
}

/// The path of one upright rectangle, as a rectangle.
fn upright(path: &[f32]) -> Option<[f32; 4]> {
    match *path {
        [m, x0, y0, a, x1, y1, b, x2, y2, c, x3, y3, z]
            if [m, a, b, c, z] == [0.0, 1.0, 1.0, 1.0, 2.0]
                && y0 == y1
                && x1 == x2
                && y2 == y3
                && x3 == x0
                && x0 <= x1
                && y0 <= y2 =>
        {
            Some([x0, y0, x2, y2])
        }
        _ => None,
    }
}

#[no_mangle]
pub extern "C" fn kp_abi() -> u32 {
    ABI
}

/// Why the last call that failed did, as UTF-8 cut to `cap`. Returns its length.
/// # Safety
/// `out` has room for `cap` bytes.
#[no_mangle]
pub unsafe extern "C" fn kp_error(out: *mut u8, cap: usize) -> usize {
    let why = locked(&LAST);
    let n = why.len().min(cap);
    if out.is_null() {
        return 0;
    }
    out.copy_from_nonoverlapping(why.as_ptr(), n);
    n
}

/// A clear picture (BGRA, premultiplied) or, with `coverage`, one byte a pixel. Null when the size is not one that can be drawn.
#[no_mangle]
pub extern "C" fn kp_canvas(w: u32, h: u32, coverage: c_int) -> *mut Canvas {
    guard(std::ptr::null_mut(), |_| {
        Ok(Box::into_raw(Box::new(Canvas::new(w, h, coverage != 0)?)))
    })
}

/// # Safety
/// `c` came from `kp_canvas` and is not used again, nor are its pixels.
#[no_mangle]
pub unsafe extern "C" fn kp_canvas_free(c: *mut Canvas) {
    if !c.is_null() {
        guard((), |_| {
            drop(Box::from_raw(c));
            Ok(())
        });
    }
}

/// The pixels, rows of `(w * bytes + 3) & !3` bytes; they stay where they are until the canvas is freed, and may be written between calls.
/// # Safety
/// `c` is a live canvas.
#[no_mangle]
pub unsafe extern "C" fn kp_pixels(c: *mut Canvas) -> *mut u8 {
    guard(std::ptr::null_mut(), |_| Ok(live(c)?.pixels().as_mut_ptr()))
}

/// Fill a path (`width` below 0) or draw its line; no path fills the whole clip. `ink` is seven numbers (`Ink::new`); `round` has 1 for
/// round ends and 2 for round corners. 1 when it drew.
/// # Safety
/// A live canvas and arrays of the given lengths.
#[no_mangle]
pub unsafe extern "C" fn kp_fill(
    c: *mut Canvas,
    path: *const f32,
    n: usize,
    ink: *const f32,
    width: f32,
    round: c_int,
    clip: *const f32,
    cn: usize,
) -> c_int {
    guard(0, |_| {
        let layer = live(c)?.top();
        let (path, mut clip) = (
            given(path, n, FLOATS_MAX)?,
            clip_of(given(clip, cn, FLOATS_MAX)?, layer)?,
        );
        let ink = ink_of(ink)?;
        if path.is_empty() {
            layer.ink(None, &ink, &clip);
        } else if let Some(r) = upright(path).filter(|_| width < 0.0) {
            if r.iter().any(|v| !v.is_finite() || v.abs() > 1e6) {
                return Err(Error("a path that leaves the picture"));
            }
            let c = clip.rect;
            clip.rect = [
                c[0].max(r[0]),
                c[1].max(r[1]),
                c[2].min(r[2]),
                c[3].min(r[3]),
            ];
            layer.ink(None, &ink, &clip);
        } else {
            let (b, c) = (layer.bounds(), clip.rect);
            let limit = [
                b[0].max(c[0]),
                b[1].max(c[1]),
                b[2].min(c[2]),
                b[3].min(c[3]),
            ];
            let pen = Pen {
                width,
                round_cap: round & 1 != 0,
                round_join: round & 2 != 0,
            };
            if let Some(cover) = canvas::cover(path, &pen, limit)? {
                layer.ink(Some(&cover), &ink, &clip);
            }
        }
        Ok(1)
    })
}

/// # Safety
/// As `given`, for seven numbers.
unsafe fn ink_of(ink: *const f32) -> Result<Ink> {
    let v: &[f32; 7] = given(ink, 7, 7)?
        .try_into()
        .map_err(|_| Error("no colour"))?;
    Ink::new(v)
}

/// Lay one picture on another with its corner at (x, y). 1 when it drew.
/// # Safety
/// Two different live canvases and an array of the given length.
#[no_mangle]
pub unsafe extern "C" fn kp_image(
    c: *mut Canvas,
    from: *mut Canvas,
    x: c_int,
    y: c_int,
    opacity: f32,
    clip: *const f32,
    cn: usize,
) -> c_int {
    guard(0, |_| {
        if std::ptr::eq(c, from) {
            return Err(Error("a picture laid on itself"));
        }
        let (layer, (px, w, h)) = (live(c)?.top(), live(from)?.picture()?);
        if x.abs() > 1 << 20 || y.abs() > 1 << 20 {
            return Ok(1); // far outside
        }
        let clip = clip_of(given(clip, cn, FLOATS_MAX)?, layer)?;
        layer.image(px, (x, y, w, h), opacity, None, &clip);
        Ok(1)
    })
}

/// What follows is drawn apart, until `kp_ungroup` lays it down with one opacity. 1 when it could.
/// # Safety
/// A live canvas and an array of the given length.
#[no_mangle]
pub unsafe extern "C" fn kp_group(c: *mut Canvas, clip: *const f32, cn: usize) -> c_int {
    guard(0, |_| {
        let c = live(c)?;
        let clip = clip_of(given(clip, cn, FLOATS_MAX)?, c.top())?;
        c.group(&clip).map(|()| 1)
    })
}

/// # Safety
/// As `kp_group`.
#[no_mangle]
pub unsafe extern "C" fn kp_ungroup(
    c: *mut Canvas,
    opacity: f32,
    clip: *const f32,
    cn: usize,
) -> c_int {
    guard(0, |_| {
        live(c)?
            .ungroup(opacity, given(clip, cn, FLOATS_MAX)?)
            .map(|()| 1)
    })
}

/// A mark from the bytes of its SVG file. Null when they are not one.
/// # Safety
/// `n` bytes at `data`.
#[no_mangle]
pub unsafe extern "C" fn kp_mark(data: *const u8, n: usize) -> *mut svg::Mark {
    guard(std::ptr::null_mut(), |_| {
        Ok(Box::into_raw(Box::new(svg::Mark::read(given(
            data,
            n,
            4 << 20,
        )?)?)))
    })
}

/// # Safety
/// `m` came from `kp_mark` and is not used again.
#[no_mangle]
pub unsafe extern "C" fn kp_mark_free(m: *mut svg::Mark) {
    if !m.is_null() {
        guard((), |_| {
            drop(Box::from_raw(m));
            Ok(())
        });
    }
}

/// Fit a mark into `frame` (x, y, w, h): in its own colours when `ink` is null, else its shape in that ink. 1 when it drew.
/// # Safety
/// A live canvas and mark, four numbers at `frame`, seven or none at `ink`, `cn` at `clip`.
#[no_mangle]
pub unsafe extern "C" fn kp_mark_draw(
    c: *mut Canvas,
    m: *mut svg::Mark,
    frame: *const f32,
    ink: *const f32,
    clip: *const f32,
    cn: usize,
) -> c_int {
    guard(0, |_| {
        let (layer, mark) = (live(c)?.top(), live(m)?);
        let clip = clip_of(given(clip, cn, FLOATS_MAX)?, layer)?;
        let frame = given(frame, 4, 4)?
            .try_into()
            .map_err(|_| Error("no frame"))?;
        if ink.is_null() {
            let (px, at) = mark.picture(frame)?;
            layer.image(&px, at, 1.0, None, &clip);
        } else {
            layer.ink(Some(&mark.cover(frame)?), &ink_of(ink)?, &clip);
        }
        Ok(1)
    })
}

/// A mark's coverage of a square `side` pixels wide, each the mean of four samples, into `out` (side * side bytes). 1 when it did.
/// # Safety
/// A live mark, four numbers at `frame`, `side * side` writable bytes at `out`.
#[no_mangle]
pub unsafe extern "C" fn kp_mark_cover(
    m: *mut svg::Mark,
    frame: *const f32,
    side: u32,
    out: *mut u8,
) -> c_int {
    guard(0, |_| {
        if out.is_null() || !(1..=1024).contains(&side) {
            return Err(Error("a mark of a size that cannot be drawn"));
        }
        let frame = given(frame, 4, 4)?
            .try_into()
            .map_err(|_| Error("no frame"))?;
        let side = side as usize;
        live(m)?
            .fine(
                frame,
                side,
                std::slice::from_raw_parts_mut(out, side * side),
            )
            .map(|()| 1)
    })
}

/// Set one line of text. `style` is size, CSS weight, width (below 0: as long as it is), 1 to cut in the middle, 1 for even figures and
/// the space between letters; `size` gets the line's width and height. Null when it cannot be set.
/// # Safety
/// UTF-8 of the given lengths, six numbers at `style`, room for two at `size`.
#[no_mangle]
pub unsafe extern "C" fn kp_line(
    text: *const u8,
    n: usize,
    families: *const u8,
    fn_: usize,
    style: *const f32,
    size: *mut f32,
) -> *mut Line {
    guard(std::ptr::null_mut(), |state| {
        let (text, families) = (string(text, n)?, string(families, fn_)?);
        let s = given(style, 6, 6)?;
        if size.is_null() || !size.is_aligned() {
            return Err(Error("nowhere to put the size"));
        }
        let style = Style {
            families,
            size: s[0],
            weight: s[1] as u16,
            width: (s[2] >= 0.0).then_some(s[2]),
            middle: s[3] != 0.0,
            tabular: s[4] != 0.0,
            plain: s[5] != 0.0,
        };
        if state.fonts.is_none() {
            state.fonts = Some(fonts::Fonts::open()?);
        }
        let fonts = state.fonts.as_mut().ok_or(Error("no fonts"))?;
        let line = text::line(fonts, text, &style)?;
        size.write(line.width);
        size.add(1).write(line.height);
        Ok(Box::into_raw(Box::new(line)))
    })
}

/// # Safety
/// `l` came from `kp_line` and is not used again.
#[no_mangle]
pub unsafe extern "C" fn kp_line_free(l: *mut Line) {
    if !l.is_null() {
        guard((), |_| {
            drop(Box::from_raw(l));
            Ok(())
        });
    }
}

/// Draw a line of text with its top left corner at (x, y). Letters go to the nearest quarter of a pixel across, so they stay evenly
/// spaced, and to whole pixels down, so that bars and baselines stay sharp. 1 when it drew.
/// # Safety
/// A live canvas and line, seven numbers at `ink`, `cn` at `clip`.
#[no_mangle]
pub unsafe extern "C" fn kp_text(
    c: *mut Canvas,
    l: *mut Line,
    x: f32,
    y: f32,
    ink: *const f32,
    clip: *const f32,
    cn: usize,
) -> c_int {
    guard(0, |state| {
        let (layer, line) = (live(c)?.top(), live(l)?);
        if !(x.abs() < 1e5 && y.abs() < 1e5) {
            return Err(Error("text that leaves the picture"));
        }
        let (clip, ink) = (clip_of(given(clip, cn, FLOATS_MAX)?, layer)?, ink_of(ink)?);
        let base = (y + line.ascent).round() as i32;
        let fonts = state.fonts.as_mut().ok_or(Error("no fonts"))?;
        for g in &line.glyphs {
            // The box of a letter that no font has is made of lines, and lines stand on whole pixels.
            let quarters = match g.shape {
                text::Shape::Missing { .. } => (x + g.x).round() as i32 * 4,
                text::Shape::Glyph { .. } => ((x + g.x) * 4.0).round() as i32,
            };
            let (left, quarter) = (quarters.div_euclid(4), quarters.rem_euclid(4) as u8);
            let key = (g.shape, line.size.to_bits(), quarter);
            if !state.glyphs.contains_key(&key) {
                if state.glyphs.len() >= GLYPHS_MAX {
                    state.glyphs.clear();
                }
                state
                    .glyphs
                    .insert(key, glyph::raster(fonts, g.shape, line.size, quarter)?);
            }
            let Some(Some(px)) = state.glyphs.get(&key) else {
                continue;
            };
            let at = (left + px.left, base + g.y - px.top, px.w, px.h);
            if px.colour {
                layer.image(&px.data, at, ink.opacity(), ink.fade, &clip);
            } else {
                layer.coverage(&px.data, at, &ink, &clip);
            }
        }
        Ok(1)
    })
}
