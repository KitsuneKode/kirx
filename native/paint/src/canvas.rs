//! Pixels, and the few ways kirX puts ink on them. Colour is premultiplied BGRA (Cairo's ARGB32 on a little-endian machine), coverage is
//! one byte a pixel; both keep Cairo's row pitch, so the code that packs pictures and header masks reads either painter's the same way.
use crate::{Error, Result};
use zeno::{Cap, Command, Join, Mask, Stroke, Vector};

pub const SIDE_MAX: u32 = 10_000;
pub const PIXELS_MAX: usize = 16_777_216;
const FAR: f32 = 1e6; // nothing kirX draws is further out; past it a path is a mistake, not a shape

/// x, y, width and height in device pixels.
pub type Place = (i32, i32, i32, i32);

/// Coverage of a part of the picture.
pub struct Cover {
    pub at: Place,
    pub data: Vec<u8>,
}

/// What may be touched: a rectangle with soft edges, as Cairo cuts one between pixels, and perhaps a shape in it.
pub struct Clip {
    pub rect: [f32; 4],
    pub shape: Option<Cover>,
}

pub struct Ink {
    rgba: [f32; 4],
    over: bool,
    pub fade: Option<(f32, f32)>,
}

impl Ink {
    /// r, g, b, a, 1 to replace what is there instead of covering it, and where the colour starts to run out and has (the same: nowhere).
    pub fn new(v: &[f32; 7]) -> Result<Self> {
        if v.iter().any(|v| !v.is_finite()) {
            return Err(Error("a colour that is not a number"));
        }
        let unit = |i: usize| v[i].clamp(0.0, 1.0);
        Ok(Self {
            rgba: [unit(0), unit(1), unit(2), unit(3)],
            over: v[4] == 0.0,
            fade: (v[5] != v[6]).then_some((v[5], v[6])),
        })
    }

    pub fn opacity(&self) -> f32 {
        self.rgba[3]
    }

    /// Premultiplied BGRA. Cairo keeps 16 bits and then drops the low eight, and the two painters should not differ by one.
    fn bytes(&self) -> [u8; 4] {
        let [r, g, b, a] = self.rgba;
        [b * a, g * a, r * a, a].map(|v| ((v * 65535.0).round() as u32 >> 8) as u8)
    }
}

pub struct Layer {
    pub px: Vec<u8>,
    bpp: usize,
    pitch: usize,
    x: i32,
    y: i32,
    w: i32,
    h: i32,
}

pub struct Canvas {
    layers: Vec<Layer>, // never empty
}

fn mul(a: u8, b: u8) -> u8 {
    let t = u32::from(a) * u32::from(b) + 128;
    ((t + (t >> 8)) >> 8) as u8
}

/// How much of pixel `i` lies between `from` and `to`.
fn edge(from: f32, to: f32, i: i32) -> u8 {
    ((to.min(i as f32 + 1.0) - from.max(i as f32)).clamp(0.0, 1.0) * 255.0 + 0.5) as u8
}

fn blend<const N: usize>(row: &mut [u8], line: &[u8], ink: [u8; N], over: bool) {
    for (px, &m) in row.chunks_exact_mut(N).zip(line) {
        if m == 0 {
            continue;
        }
        let keep = 255 - if over { mul(ink[N - 1], m) } else { m };
        for (d, s) in px.iter_mut().zip(ink) {
            *d = mul(s, m).saturating_add(mul(*d, keep));
        }
    }
}

pub fn pixels(len: usize) -> Result<Vec<u8>> {
    let mut data = Vec::new();
    data.try_reserve_exact(len)
        .map_err(|_| Error("not enough memory for a picture"))?;
    data.resize(len, 0);
    Ok(data)
}

impl Layer {
    pub fn new(x: i32, y: i32, w: u32, h: u32, bpp: usize) -> Result<Self> {
        if w == 0 || h == 0 || w > SIDE_MAX || h > SIDE_MAX || w as usize * h as usize > PIXELS_MAX
        {
            return Err(Error("a picture of a size that cannot be drawn"));
        }
        let pitch = (w as usize * bpp + 3) & !3;
        Ok(Self {
            px: pixels(pitch * h as usize)?,
            bpp,
            pitch,
            x,
            y,
            w: w as i32,
            h: h as i32,
        })
    }

    pub fn row(&mut self, y: i32, x0: i32, x1: i32) -> &mut [u8] {
        let at = (y - self.y) as usize * self.pitch;
        &mut self.px[at + (x0 - self.x) as usize * self.bpp..at + (x1 - self.x) as usize * self.bpp]
    }

    /// The pixels both this layer and `clip` have, cut to `box`.
    fn common(&self, clip: &Clip, (x, y, w, h): Place) -> Option<(i32, i32, i32, i32)> {
        let r = clip.rect;
        let (mut x0, mut y0) = (
            self.x.max(x).max(r[0].floor() as i32),
            self.y.max(y).max(r[1].floor() as i32),
        );
        let (mut x1, mut y1) = (
            (self.x + self.w).min(x + w).min(r[2].ceil() as i32),
            (self.y + self.h).min(y + h).min(r[3].ceil() as i32),
        );
        if let Some(s) = &clip.shape {
            let (x, y, w, h) = s.at;
            (x0, y0, x1, y1) = (x0.max(x), y0.max(y), x1.min(x + w), y1.min(y + h));
        }
        (x0 < x1 && y0 < y1).then_some((x0, y0, x1, y1))
    }

    /// Lay `ink` down through `cover` (nothing: everywhere) and the clip.
    pub fn ink(&mut self, cover: Option<&Cover>, ink: &Ink, clip: &Clip) {
        match cover {
            Some(c) => self.coverage(&c.data, c.at, ink, clip),
            None => self.coverage(&[], (self.x, self.y, self.w, self.h), ink, clip),
        }
    }

    /// The same with borrowed coverage; none at all is full.
    pub fn coverage(&mut self, cover: &[u8], at: Place, ink: &Ink, clip: &Clip) {
        let Some(span) = self.common(clip, at) else {
            return;
        };
        let (x0, y0, x1, y1) = span;
        let across = across(span, ink.fade, 1.0, clip);
        let whole = across.iter().all(|&a| a == 255);
        let (bytes, mut line) = (ink.bytes(), vec![255u8; (x1 - x0) as usize]);
        for row in y0..y1 {
            if cover.is_empty() {
                line.fill(255);
            } else {
                line.copy_from_slice(part(cover, at, row, x0, x1));
            }
            if !whole {
                line.iter_mut()
                    .zip(&across)
                    .for_each(|(m, &a)| *m = mul(*m, a));
            }
            clip_row(&mut line, clip, row, x0, x1);
            if self.bpp == 4 {
                blend::<4>(self.row(row, x0, x1), &line, bytes, ink.over);
            } else {
                blend::<1>(self.row(row, x0, x1), &line, [bytes[3]], ink.over);
            }
        }
    }

    /// Lay a premultiplied BGRA picture over this layer, `opacity` of it.
    pub fn image(
        &mut self,
        src: &[u8],
        at: Place,
        opacity: f32,
        fade: Option<(f32, f32)>,
        clip: &Clip,
    ) {
        let Some(span) = self.common(clip, at) else {
            return;
        };
        let (x0, y0, x1, y1) = span;
        let across = across(span, fade, opacity, clip);
        let (bpp, mut line) = (self.bpp, vec![0u8; across.len()]);
        for row in y0..y1 {
            line.copy_from_slice(&across);
            clip_row(&mut line, clip, row, x0, x1);
            let from = &src[((row - at.1) * at.2 + x0 - at.0) as usize * 4..];
            for ((px, s), &m) in self
                .row(row, x0, x1)
                .chunks_exact_mut(bpp)
                .zip(from.chunks_exact(4))
                .zip(&line)
            {
                let keep = 255 - mul(s[3], m);
                for (d, &s) in px.iter_mut().zip(&s[4 - bpp..]) {
                    *d = mul(s, m).saturating_add(mul(*d, keep));
                }
            }
        }
    }
}

/// How much of each column is let through: the clip's sides, the fade and the opacity, which are the same for every row.
fn across((x0, _, x1, _): Place, fade: Option<(f32, f32)>, opacity: f32, clip: &Clip) -> Vec<u8> {
    (x0..x1)
        .map(|i| {
            let left = fade.map_or(1.0, |(from, to)| {
                1.0 - ((i as f32 + 0.5 - from) / (to - from)).clamp(0.0, 1.0)
            });
            mul(
                edge(clip.rect[0], clip.rect[2], i),
                (left * opacity.clamp(0.0, 1.0) * 255.0 + 0.5) as u8,
            )
        })
        .collect()
}

fn part(data: &[u8], (x, y, w, _): Place, row: i32, x0: i32, x1: i32) -> &[u8] {
    let at = ((row - y) * w + x0 - x) as usize;
    &data[at..at + (x1 - x0) as usize]
}

fn clip_row(line: &mut [u8], clip: &Clip, row: i32, x0: i32, x1: i32) {
    let down = edge(clip.rect[1], clip.rect[3], row);
    if down != 255 {
        line.iter_mut().for_each(|m| *m = mul(*m, down));
    }
    if let Some(s) = &clip.shape {
        line.iter_mut()
            .zip(part(&s.data, s.at, row, x0, x1))
            .for_each(|(m, &a)| *m = mul(*m, a));
    }
}

impl Canvas {
    pub fn new(w: u32, h: u32, coverage: bool) -> Result<Self> {
        Ok(Self {
            layers: vec![Layer::new(0, 0, w, h, if coverage { 1 } else { 4 })?],
        })
    }

    pub fn top(&mut self) -> &mut Layer {
        self.layers
            .last_mut()
            .expect("a canvas keeps its first layer")
    }

    pub fn pixels(&mut self) -> &mut [u8] {
        &mut self.layers[0].px
    }

    /// What was drawn, for laying it on another canvas.
    pub fn picture(&self) -> Result<(&[u8], i32, i32)> {
        let l = &self.layers[0];
        if l.bpp == 4 {
            Ok((&l.px, l.w, l.h))
        } else {
            Err(Error("coverage is not a picture"))
        }
    }

    /// Everything until `ungroup` is drawn apart, over the part the clip lets through.
    pub fn group(&mut self, clip: &Clip) -> Result<()> {
        if self.layers.len() > 8 {
            return Err(Error("too many groups in groups"));
        }
        let top = self.top();
        let (x, y, w, h, bpp) = (top.x, top.y, top.w, top.h, top.bpp);
        let (x0, y0, x1, y1) = top
            .common(clip, (x, y, w, h))
            .unwrap_or((x, y, x + 1, y + 1));
        self.layers
            .push(Layer::new(x0, y0, (x1 - x0) as u32, (y1 - y0) as u32, bpp)?);
        Ok(())
    }

    pub fn ungroup(&mut self, opacity: f32, clip: &[f32]) -> Result<()> {
        if self.layers.len() < 2 || self.layers[0].bpp != 4 {
            return Err(Error("no group to put back"));
        }
        let g = self.layers.pop().expect("counted above");
        let clip = crate::clip_of(clip, self.top())?;
        self.top()
            .image(&g.px, (g.x, g.y, g.w, g.h), opacity, None, &clip);
        Ok(())
    }
}

// ── shapes ───────────────────────────────────────────────────────────────────
pub struct Pen {
    pub width: f32, // below 0: fill
    pub round_cap: bool,
    pub round_join: bool,
}

/// The path kittymux_paintrust writes: 0 x y moves, 1 x y draws a line, 2 closes, 3 cx cy r a0 a1 is an arc
/// joined by a line, as Cairo does, 4 and three points is a curve.
fn commands(ops: &[f32]) -> Result<Vec<Command>> {
    if ops.iter().any(|v| !v.is_finite() || v.abs() > FAR) {
        return Err(Error("a path that leaves the picture"));
    }
    let (mut out, mut rest, mut open) = (Vec::with_capacity(ops.len() / 2), ops, false);
    let mut at = (0.0f32, 0.0f32);
    while let Some((&tag, args)) = rest.split_first() {
        rest = match (tag as i32, args) {
            (0, [x, y, rest @ ..]) => {
                out.push(Command::MoveTo([*x, *y].into()));
                (open, at) = (true, (*x, *y));
                rest
            }
            (1, [x, y, rest @ ..]) if open => {
                out.push(Command::LineTo([*x, *y].into()));
                at = (*x, *y);
                rest
            }
            (2, rest) => {
                out.push(Command::Close);
                open = false;
                rest
            }
            (3, [cx, cy, r, a0, a1, rest @ ..]) => {
                let n = ((a1 - a0).abs() / std::f32::consts::FRAC_PI_2)
                    .ceil()
                    .clamp(1.0, 8.0) as i32;
                let step = (a1 - a0) / n as f32;
                let k = 4.0 / 3.0 * (step / 4.0).tan() * r;
                let on = |t: f32| (cx + r * t.cos(), cy + r * t.sin());
                let start = on(*a0);
                if !open {
                    out.push(Command::MoveTo([start.0, start.1].into()));
                } else if (start.0 - at.0).abs().max((start.1 - at.1).abs()) > 1e-3 {
                    out.push(Command::LineTo([start.0, start.1].into())); // no line of no length: it would have corners
                }
                (open, at) = (true, on(*a1));
                for j in 0..n {
                    let (t0, t1) = (a0 + step * j as f32, a0 + step * (j + 1) as f32);
                    let ((x0, y0), (x1, y1)) = (on(t0), on(t1));
                    out.push(Command::CurveTo(
                        [x0 - k * t0.sin(), y0 + k * t0.cos()].into(),
                        [x1 + k * t1.sin(), y1 - k * t1.cos()].into(),
                        [x1, y1].into(),
                    ));
                }
                rest
            }
            (4, [x1, y1, x2, y2, x, y, rest @ ..]) if open => {
                out.push(Command::CurveTo(
                    [*x1, *y1].into(),
                    [*x2, *y2].into(),
                    [*x, *y].into(),
                ));
                at = (*x, *y);
                rest
            }
            _ => return Err(Error("a path that does not parse")),
        };
    }
    Ok(out)
}

/// The exact coverage of a path, no further than `limit`. None: nothing of it is there.
pub fn cover(ops: &[f32], pen: &Pen, limit: [f32; 4]) -> Result<Option<Cover>> {
    let path = commands(ops)?;
    let b = zeno::bounds(&path[..], zeno::Fill::NonZero, None);
    let (x0, y0, x1, y1) = (b.min.x, b.min.y, b.max.x, b.max.y);
    // Zeno uses fixed-point edges. Check the whole path before clipping it to the canvas.
    if !pen.width.is_finite() || x1 - x0 > 16_000.0 || y1 - y0 > 16_000.0 || pen.width > 2_000.0 {
        return Err(Error("a shape too large to draw"));
    }
    let reach = pen.width.max(0.0) * 2.0 + 1.0; // a pointed corner goes this far past its line
    let (x0, y0) = (
        (x0 - reach).max(limit[0]).floor() as i32,
        (y0 - reach).max(limit[1]).floor() as i32,
    );
    let (x1, y1) = (
        (x1 + reach).min(limit[2]).ceil() as i32,
        (y1 + reach).min(limit[3]).ceil() as i32,
    );
    if path.is_empty() || x0 >= x1 || y0 >= y1 {
        return Ok(None);
    }
    let (w, h) = (x1 - x0, y1 - y0);
    if w as usize * h as usize > PIXELS_MAX {
        return Err(Error("a shape larger than a picture"));
    }
    let mut mask = Mask::new(&path[..]);
    mask.size(w as u32, h as u32)
        .offset(Vector::new(-x0 as f32, -y0 as f32));
    if pen.width >= 0.0 {
        mask.style(
            *Stroke::new(pen.width)
                .cap(if pen.round_cap { Cap::Round } else { Cap::Butt })
                .join(if pen.round_join {
                    Join::Round
                } else {
                    Join::Miter
                }),
        );
    }
    let mut data = pixels((w * h) as usize)?;
    mask.render_into(&mut data, None);
    Ok(Some(Cover {
        at: (x0, y0, w, h),
        data,
    }))
}

impl Layer {
    pub fn bounds(&self) -> [f32; 4] {
        [
            self.x as f32,
            self.y as f32,
            (self.x + self.w) as f32,
            (self.y + self.h) as f32,
        ]
    }
}
