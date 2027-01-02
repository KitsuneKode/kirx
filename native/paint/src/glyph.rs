//! One glyph as pixels: exact coverage of an outline, or a colour picture (COLR paint graphs, CBDT and sbix bitmaps).
use crate::{
    canvas::pixels,
    fonts::{Digits, Fonts, Sized},
    text::Shape,
    Result,
};
use resvg::tiny_skia::{
    BlendMode, Color, FillRule, GradientStop, LinearGradient, Mask, Paint, Path, PathBuilder,
    Pixmap, PixmapPaint, Point, RadialGradient, Rect, Shader, SpreadMode, SweepGradient, Transform,
};
use skrifa::{
    font::glyph::{
        bitmap::{BitmapGlyph, Origin, Pixels},
        color::{Brush, ColorGlyph, ColorStop, CompositeMode, Extend, PaintSink},
    },
    raw::types::{BoundingBox, Matrix},
    DrawMemory, Font, GlyphId, PathSink,
};
use zeno::{Command, Format, Vector};

pub struct Glyph {
    pub left: i32,
    pub top: i32, // above the baseline
    pub w: i32,
    pub h: i32,
    pub colour: bool, // premultiplied BGRA, else coverage
    pub data: Vec<u8>,
}

struct Outline(Vec<Command>);
impl PathSink for Outline {
    fn move_to(&mut self, x: f32, y: f32) {
        self.0.push(Command::MoveTo([x, -y].into()));
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.0.push(Command::LineTo([x, -y].into()));
    }
    fn quad_to(&mut self, a: f32, b: f32, x: f32, y: f32) {
        self.0.push(Command::QuadTo([a, -b].into(), [x, -y].into()));
    }
    fn curve_to(&mut self, a: f32, b: f32, c: f32, d: f32, x: f32, y: f32) {
        self.0.push(Command::CurveTo(
            [a, -b].into(),
            [c, -d].into(),
            [x, -y].into(),
        ));
    }
    fn close(&mut self) {
        self.0.push(Command::Close);
    }
}

/// None: nothing to draw, as for a space.
pub fn raster(fonts: &mut Fonts, shape: Shape, size: f32, quarter: u8) -> Result<Option<Glyph>> {
    let (face, id) = match shape {
        Shape::Missing { face, mono, c } => return boxed(fonts, face, mono, c, size).map(Some),
        Shape::Glyph { face, id } => (face, GlyphId::new(id)),
    };
    let s = fonts.sized(face, size);
    let shift = f32::from(quarter) / 4.0;
    if let Some(g) = s.font.color_glyphs().get(id) {
        return Ok(colour(&s, &g, shift));
    }
    let strikes = s.font.bitmap_strikes();
    if !strikes.is_empty() {
        if let Some(g) = strikes
            .select_bitmap(id, Some(size))
            .and_then(|b| bitmap(&b, size, shift))
        {
            return Ok(Some(g));
        }
    }
    outline(&s, id, shift)
}

fn outline(s: &Sized, id: GlyphId, shift: f32) -> Result<Option<Glyph>> {
    let mut path = Outline(vec![]);
    let Some(glyph) = s.scaler.outline(id) else {
        return Ok(None);
    };
    if glyph.draw(DrawMemory::Scratch, &mut path).is_err() {
        path.0.clear();
        let plain = skrifa::ScalerFont::force_unhinted(s.font.clone(), Some(s.size));
        let drawn = plain
            .outline(id)
            .is_some_and(|g| g.draw(DrawMemory::Scratch, &mut path).is_ok());
        if !drawn {
            return Ok(None); // a glyph its own font has broken: a gap, as FreeType leaves
        }
    }
    let b = zeno::bounds(&path.0[..], zeno::Fill::NonZero, None);
    let (x0, y0, x1, y1) = (b.min.x, b.min.y, b.max.x, b.max.y);
    let far = s.size * 8.0; // a glyph this many times its size is a broken font, not a letter
    if !(x1 >= x0 && y1 >= y0 && x0 > -far && y0 > -far && x1 < far && y1 < far) {
        return Ok(None);
    }
    let (left, top) = ((x0 + shift).floor(), y0.floor());
    let (w, h) = ((x1 + shift).ceil() - left, y1.ceil() - top);
    if w < 1.0 || h < 1.0 {
        return Ok(None);
    }
    let mut mask = zeno::Mask::new(&path.0[..]);
    mask.size(w as u32, h as u32)
        .offset(Vector::new(shift - left, -top))
        .format(Format::Alpha);
    let mut data = pixels((w * h) as usize)?;
    mask.render_into(&mut data, None);
    Ok(Some(Glyph {
        left: left as i32,
        top: -top as i32,
        w: w as i32,
        h: h as i32,
        colour: false,
        data,
    }))
}

/// The box for a character that no font here has, with its number in it: Pango's, to the pixel, so that a title is as long with either painter.
pub struct Blank {
    pub advance: f32,
    pub ascent: f32,
    pub descent: f32,
    rows: usize,
    small: f32, // the size of the digits
    digit: (usize, usize),
    pad: usize,
    high: usize,
    below: usize, // how much of it is under the baseline
}

/// The digits of `c`, and how many stand side by side.
fn number(c: char, rows: usize) -> (Vec<char>, usize) {
    let text = if c as u32 > 0xFFFF {
        format!("{:06X}", c as u32)
    } else {
        format!("{:04X}", c as u32)
    };
    (text.chars().collect(), text.len() / rows)
}

fn digit(s: &Sized, c: char) -> Result<Option<Glyph>> {
    match s.font.charmap().map_unicode(c) {
        Some(id) => outline(s, id, 0.0),
        None => Ok(None),
    }
}

fn digits(s: &Sized) -> Result<&Digits> {
    if let Some(known) = s.digits.get() {
        return Ok(known);
    }
    let each = "0123456789ABCDEF"
        .chars()
        .map(|c| digit(s, c))
        .collect::<Result<Vec<_>>>()?;
    let most = each
        .iter()
        .flatten()
        .fold((1, 1), |m, g| (m.0.max(g.w), m.1.max(g.h)));
    Ok(s.digits.get_or_init(|| Digits { most, each }))
}

/// How big the digits are in text of this size, and in how many rows.
pub fn small(size: f32) -> (f32, usize) {
    let small = ((size / 2.2) - 1e-3).ceil();
    if small < 6.0 {
        ((size - 1.0).clamp(1.0, 6.0), 1)
    } else {
        (small, 2)
    }
}

/// `face`: the font of the text around it; `mono`: the one for the digits.
pub fn missing(fonts: &mut Fonts, face: u32, mono: u32, c: char, size: f32) -> Result<Blank> {
    let s = fonts.sized(face, size);
    let (ascent, descent) = (s.ascent, s.descent);
    let whole = |v: f32| (v - 1e-3).ceil();
    let (small, rows) = self::small(size);
    let most = digits(&fonts.sized(mono, small))?.most;
    let line = if ascent + descent > 0.0 {
        ascent + descent
    } else {
        14.0
    };
    let pad = whole((line / 43.0).min(small)).max(1.0);
    let high = 3.0 * pad + rows as f32 * (pad + most.1 as f32);
    let below = if rows == 1 || high <= ascent {
        2.0 * pad
    } else if high <= line - 2.0 * pad {
        2.0 * pad + high - ascent
    } else {
        whole(descent * high / line)
    };
    let (_, across) = number(c, rows);
    Ok(Blank {
        advance: 5.0 * pad + across as f32 * (most.0 as f32 + pad),
        ascent: high + pad - below,
        descent: below + pad,
        rows,
        small,
        digit: (most.0 as usize, most.1 as usize),
        pad: pad as usize,
        high: high as usize,
        below: below as usize,
    })
}

fn boxed(fonts: &mut Fonts, face: u32, mono: u32, c: char, size: f32) -> Result<Glyph> {
    let b = missing(fonts, face, mono, c, size)?;
    let (digits, across) = number(c, b.rows);
    let small = fonts.sized(mono, b.small);
    let drawn = &self::digits(&small)?.each;
    let (pad, wide, high) = (b.pad, b.advance as usize - 2 * b.pad, b.high);
    let mut data = pixels(wide * high)?;
    for (y, row) in data.chunks_exact_mut(wide).enumerate() {
        if y < pad || y >= high - pad {
            row.fill(255);
        } else {
            row[..pad].fill(255);
            row[wide - pad..].fill(255);
        }
    }
    for (i, &d) in digits.iter().enumerate() {
        let Some(g) = &drawn[d.to_digit(16).unwrap_or(0) as usize] else {
            continue;
        };
        let (x, y) = (
            2 * pad + i % across * (b.digit.0 + pad),
            high - 2 * pad - (b.rows - 1 - i / across) * (b.digit.1 + pad),
        );
        for (dy, row) in g.data.chunks_exact(g.w as usize).enumerate() {
            for (dx, &v) in row.iter().enumerate() {
                let (x, y) = (x as i32 + g.left + dx as i32, y as i32 - g.top + dy as i32);
                if (0..wide as i32).contains(&x) && (0..high as i32).contains(&y) {
                    let at = &mut data[y as usize * wide + x as usize];
                    *at = v.max(*at);
                }
            }
        }
    }
    Ok(Glyph {
        left: 2 * pad as i32,
        top: (high - b.below) as i32,
        w: wide as i32,
        h: high as i32,
        colour: false,
        data,
    })
}

// ── colour ───────────────────────────────────────────────────────────────────
/// A picture out of the font, brought to size by averaging what each pixel covers.
fn bitmap(b: &BitmapGlyph, size: f32, shift: f32) -> Option<Glyph> {
    let Pixels::Png(data) = b.pixels() else {
        return None;
    };
    let limits = png::Limits { bytes: 16 << 20 };
    let mut decoder = png::Decoder::new_with_limits(std::io::Cursor::new(data), limits);
    decoder.set_transformations(
        png::Transformations::normalize_to_color8() | png::Transformations::ALPHA,
    );
    let mut reader = decoder.read_info().ok()?;
    let mut px = pixels(reader.output_buffer_size().filter(|&n| n <= 16 << 20)?).ok()?;
    let frame = reader.next_frame(&mut px).ok()?;
    let (sw, sh, step) = (
        frame.width as usize,
        frame.height as usize,
        frame.color_type.samples(),
    );
    let bgra = |p: &[u8]| {
        let (r, g, b, a) = if step == 4 {
            (p[0], p[1], p[2], p[3])
        } else {
            (p[0], p[0], p[0], p[step - 1])
        };
        [b, g, r, 255].map(|v| f32::from(v) * f32::from(a) / 255.0)
    };
    let k = size / f32::from(b.ppem_y().max(1));
    let left = (b.x_bearing() + b.inner_x_bearing()) as f32 * k + shift;
    let top = match b.origin() {
        Origin::TopLeft => (b.y_bearing() + b.inner_y_bearing()) as f32 * k,
        Origin::BottomLeft => (b.y_bearing() + b.inner_y_bearing() + sh as i32) as f32 * k,
    };
    let (x0, y0) = (left.floor(), -top.ceil());
    let (w, h) = (
        ((left + sw as f32 * k).ceil() - x0) as usize,
        ((-top + sh as f32 * k).ceil() - y0) as usize,
    );
    if w == 0 || h == 0 || w > 2048 || h > 2048 {
        return None;
    }
    // How much of source column (or row) `j` lies under target `i`, for every pair that touches.
    let spread = |n: usize, m: usize, shift: f32| -> Vec<Vec<(usize, f32)>> {
        (0..n)
            .map(|i| {
                let (a, b) = (
                    ((i as f32 - shift) / k).max(0.0),
                    ((i as f32 + 1.0 - shift) / k).min(m as f32),
                );
                (a as usize..m.min(b.ceil().max(0.0) as usize))
                    .map(|j| (j, (b.min(j as f32 + 1.0) - a.max(j as f32)).max(0.0) * k))
                    .collect()
            })
            .collect()
    };
    let (across, down) = (spread(w, sw, left - x0), spread(h, sh, -top - y0));
    let mut out = Vec::new();
    out.try_reserve_exact(w * h * 4).ok()?;
    for rows in &down {
        for cols in &across {
            let mut sum = [0.0f32; 4];
            for &(y, dy) in rows {
                for &(x, dx) in cols {
                    let at = y * frame.line_size + x * step;
                    sum.iter_mut()
                        .zip(bgra(&px[at..at + step]))
                        .for_each(|(s, v)| *s += v * dx * dy);
                }
            }
            out.extend(sum.map(|v| (v + 0.5).min(255.0) as u8));
        }
    }
    Some(Glyph {
        left: x0 as i32,
        top: -y0 as i32,
        w: w as i32,
        h: h as i32,
        colour: true,
        data: out,
    })
}

fn colour(s: &Sized, g: &ColorGlyph, shift: f32) -> Option<Glyph> {
    let (k, size) = (s.size / s.per_em, s.size);
    let e = g.extents().ok()?;
    let (left, top) = (
        (e.x_bearing * k + shift).max(-size).floor(),
        (e.y_bearing * k).min(2.0 * size).ceil(),
    );
    let (right, bottom) = (
        ((e.x_bearing + e.width) * k + shift).min(4.0 * size).ceil(),
        ((e.y_bearing - e.height) * k).max(-size).floor(),
    );
    let (w, h) = (right - left, top - bottom);
    if !(w >= 1.0 && h >= 1.0) {
        return None;
    }
    let palette = s
        .font
        .palettes()
        .get(0)?
        .colors()
        .iter()
        .map(|c| [c.red, c.green, c.blue, c.alpha])
        .collect();
    let mut paint = Graph {
        font: &s.font,
        palette,
        layers: vec![(Pixmap::new(w as u32, h as u32)?, BlendMode::SourceOver)],
        at: vec![Transform::from_row(k, 0.0, 0.0, -k, shift - left, top)],
        clips: vec![],
    };
    g.paint(&mut paint).ok()?;
    let mut data = paint.layers.swap_remove(0).0.take();
    data.chunks_exact_mut(4).for_each(|p| p.swap(0, 2));
    Some(Glyph {
        left: left as i32,
        top: top as i32,
        w: w as i32,
        h: h as i32,
        colour: true,
        data,
    })
}

/// A COLR glyph is a small drawing program; the font library walks it and this draws each step.
struct Graph<'a> {
    font: &'a Font,
    palette: Vec<[u8; 4]>,
    layers: Vec<(Pixmap, BlendMode)>,
    at: Vec<Transform>,
    clips: Vec<Mask>,
}

struct Trace(PathBuilder);
impl PathSink for Trace {
    fn move_to(&mut self, x: f32, y: f32) {
        self.0.move_to(x, y);
    }
    fn line_to(&mut self, x: f32, y: f32) {
        self.0.line_to(x, y);
    }
    fn quad_to(&mut self, a: f32, b: f32, x: f32, y: f32) {
        self.0.quad_to(a, b, x, y);
    }
    fn curve_to(&mut self, a: f32, b: f32, c: f32, d: f32, x: f32, y: f32) {
        self.0.cubic_to(a, b, c, d, x, y);
    }
    fn close(&mut self) {
        self.0.close();
    }
}

impl Graph<'_> {
    fn now(&self) -> Transform {
        self.at.last().copied().unwrap_or_default()
    }

    fn colour(&self, index: u16, alpha: f32) -> Color {
        let c = self
            .palette
            .get(index as usize)
            .copied()
            .unwrap_or([128, 128, 128, 255]); // 0xFFFF is "the text's colour"; no emoji uses it
        Color::from_rgba8(
            c[0],
            c[1],
            c[2],
            (f32::from(c[3]) * alpha.clamp(0.0, 1.0)).round() as u8,
        )
    }

    fn stops(&self, stops: &[ColorStop]) -> Vec<GradientStop> {
        stops
            .iter()
            .map(|s| GradientStop::new(s.offset, self.colour(s.palette_index, s.alpha)))
            .collect()
    }

    fn clip(&mut self, path: Option<Path>) {
        let (w, h) = (self.layers[0].0.width(), self.layers[0].0.height());
        let inside = self.clips.last().cloned().or_else(|| {
            let mut all = Mask::new(w, h)?;
            all.data_mut().fill(255);
            Some(all)
        });
        let Some(mut mask) = inside else { return };
        match path {
            Some(p) => mask.intersect_path(&p, FillRule::Winding, true, self.now()),
            None => mask.data_mut().fill(0),
        }
        self.clips.push(mask);
    }
}

fn spread(e: Extend) -> SpreadMode {
    match e {
        Extend::Repeat => SpreadMode::Repeat,
        Extend::Reflect => SpreadMode::Reflect,
        _ => SpreadMode::Pad,
    }
}

impl PaintSink for Graph<'_> {
    fn push_transform(&mut self, t: Matrix<f32>) {
        self.at.push(
            self.now()
                .pre_concat(Transform::from_row(t.xx, t.yx, t.xy, t.yy, t.dx, t.dy)),
        );
    }
    fn pop_transform(&mut self) {
        self.at.pop();
    }
    fn push_clip_glyph(&mut self, glyph: GlyphId) {
        let mut path = Trace(PathBuilder::new());
        let plain = skrifa::ScalerFont::force_unhinted(self.font.clone(), None);
        if let Some(o) = plain.outline(glyph) {
            let _ = o.draw(DrawMemory::Scratch, &mut path);
        }
        self.clip(path.0.finish());
    }
    fn push_clip_box(&mut self, b: BoundingBox<f32>) {
        self.clip(Rect::from_ltrb(b.x_min, b.y_min, b.x_max, b.y_max).map(PathBuilder::from_rect));
    }
    fn pop_clip(&mut self) {
        self.clips.pop();
    }
    fn fill(&mut self, brush: Brush<'_>) {
        let (t, point) = (self.now(), |p: skrifa::raw::types::Point<f32>| {
            Point::from_xy(p.x, p.y)
        });
        let shader = match brush {
            Brush::Solid {
                palette_index,
                alpha,
            } => Some(Shader::SolidColor(self.colour(palette_index, alpha))),
            Brush::LinearGradient {
                p0,
                p1,
                color_stops,
                extend,
            } => LinearGradient::new(
                point(p0),
                point(p1),
                self.stops(color_stops),
                spread(extend),
                t,
            ),
            Brush::RadialGradient {
                c0,
                r0,
                c1,
                r1,
                color_stops,
                extend,
            } => RadialGradient::new(
                point(c0),
                r0.max(0.0),
                point(c1),
                r1.max(0.0),
                self.stops(color_stops),
                spread(extend),
                t,
            ),
            // Clockwise here, in a space whose y points up there.
            Brush::SweepGradient {
                c0,
                start_angle,
                end_angle,
                color_stops,
                extend,
            } => {
                let t = t.pre_translate(c0.x, c0.y).pre_scale(1.0, -1.0);
                SweepGradient::new(
                    Point::zero(),
                    start_angle,
                    end_angle,
                    self.stops(color_stops),
                    spread(extend),
                    t,
                )
            }
        };
        let (Some(shader), Some((px, _))) = (shader, self.layers.last_mut()) else {
            return;
        };
        if let Some(all) = Rect::from_ltrb(0.0, 0.0, px.width() as f32, px.height() as f32) {
            px.fill_rect(
                all,
                &Paint {
                    shader,
                    ..Default::default()
                },
                Transform::identity(),
                self.clips.last(),
            );
        }
    }
    fn push_layer(&mut self, mode: CompositeMode) {
        use CompositeMode as C;
        let mode = match mode {
            C::Clear => BlendMode::Clear,
            C::Src => BlendMode::Source,
            C::Dest => BlendMode::Destination,
            C::DestOver => BlendMode::DestinationOver,
            C::SrcIn => BlendMode::SourceIn,
            C::DestIn => BlendMode::DestinationIn,
            C::SrcOut => BlendMode::SourceOut,
            C::DestOut => BlendMode::DestinationOut,
            C::SrcAtop => BlendMode::SourceAtop,
            C::DestAtop => BlendMode::DestinationAtop,
            C::Xor => BlendMode::Xor,
            C::Plus => BlendMode::Plus,
            C::Screen => BlendMode::Screen,
            C::Overlay => BlendMode::Overlay,
            C::Darken => BlendMode::Darken,
            C::Lighten => BlendMode::Lighten,
            C::ColorDodge => BlendMode::ColorDodge,
            C::ColorBurn => BlendMode::ColorBurn,
            C::HardLight => BlendMode::HardLight,
            C::SoftLight => BlendMode::SoftLight,
            C::Difference => BlendMode::Difference,
            C::Exclusion => BlendMode::Exclusion,
            C::Multiply => BlendMode::Multiply,
            C::HslHue => BlendMode::Hue,
            C::HslSaturation => BlendMode::Saturation,
            C::HslColor => BlendMode::Color,
            C::HslLuminosity => BlendMode::Luminosity,
            _ => BlendMode::SourceOver,
        };
        let (w, h) = (self.layers[0].0.width(), self.layers[0].0.height());
        self.layers.extend(Pixmap::new(w, h).map(|px| (px, mode)));
    }
    fn pop_layer(&mut self) {
        if self.layers.len() < 2 {
            return;
        }
        let (Some((top, blend_mode)), clip) = (self.layers.pop(), self.clips.last()) else {
            return;
        };
        if let Some((under, _)) = self.layers.last_mut() {
            under.draw_pixmap(
                0,
                0,
                top.as_ref(),
                &PixmapPaint {
                    blend_mode,
                    ..Default::default()
                },
                Transform::identity(),
                clip,
            );
        }
    }
}
