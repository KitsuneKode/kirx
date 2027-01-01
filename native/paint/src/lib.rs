//! SPIKE. The drawing calls kirX's Python layout code makes, on tiny-skia, cosmic-text, skrifa and resvg, over a small C ABI.
//! Canvases hold premultiplied BGRA like cairo's ARGB32, so the existing encoder and the header masks read them unchanged.
use std::{cell::RefCell, collections::HashMap, ffi::CStr, io, os::raw::c_char, panic::catch_unwind, slice};

use cosmic_text::{
    fontdb, Attrs, Buffer, CacheKey, CacheKeyFlags, Ellipsize, EllipsizeHeightLimit, Family, FeatureTag, FontFeatures, FontSystem, Hinting,
    LetterSpacing, Metrics, Shaping, SwashCache, SwashContent, Weight, Wrap,
};
use resvg::{tiny_skia as rts, usvg};
use skrifa::{
    color::{Brush, ColorGlyph, ColorGlyphFormat, ColorPainter, ColorStop, CompositeMode, Extend},
    instance::{LocationRef, Size},
    outline::{DrawSettings, Engine, HintingInstance, HintingOptions, OutlineGlyphFormat, OutlinePen, SmoothMode, Target},
    FontRef, GlyphId, MetadataProvider,
};
use tiny_skia::{
    BlendMode, Color, FillRule, GradientStop, LineCap, LineJoin, LinearGradient, Mask, RadialGradient, SweepGradient, Paint, Path, PathBuilder, Pixmap, PixmapPaint, Point, Rect,
    Shader, SpreadMode, Stroke, Transform,
};

type Clip = Option<(f32, f32, f32, f32, Option<Mask>)>; // device rectangle, and a mask when it is not one

struct Layer {
    px: Pixmap,
    x: i32,
    y: i32,
}
pub struct Canvas {
    layers: Vec<Layer>,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
struct GlyphKey {
    font: fontdb::ID,
    glyph: u16,
    size: u32,
    weight: u16,
    bin: u8,
}
struct Glyph {
    left: i32,
    top: i32,
    w: u32,
    h: u32,
    color: bool,
    data: Vec<u8>,
}
pub struct Layout {
    glyphs: Vec<(GlyphKey, i32, i32)>, // key, x and y of the origin in whole pixels
    w: f32,
    ascent: f32,
    descent: f32,
}

struct Text {
    fonts: FontSystem,
    swash: SwashCache,
    glyphs: HashMap<GlyphKey, Option<Glyph>>,
    hint: bool,
}
thread_local! {
    static TEXT: RefCell<Option<Text>> = const { RefCell::new(None) };
    static SVG: RefCell<HashMap<String, Option<usvg::Tree>>> = RefCell::new(HashMap::new());
}

fn guard<T: Default>(f: impl FnOnce() -> T + std::panic::UnwindSafe) -> T {
    catch_unwind(f).unwrap_or_default()
}
unsafe fn text_of<'a>(s: *const c_char) -> &'a str {
    if s.is_null() { "" } else { CStr::from_ptr(s).to_str().unwrap_or("") }
}

// ── PNG (native/cards-encode, verbatim) ──
fn chunk(out: &mut Vec<u8>, tag: &[u8; 4], data: &[u8]) {
    out.extend_from_slice(&(data.len() as u32).to_be_bytes());
    let start = out.len();
    out.extend_from_slice(tag);
    out.extend_from_slice(data);
    out.extend_from_slice(&crc32fast::hash(&out[start..]).to_be_bytes());
}

fn png(pixels: &[u8], w: usize, h: usize) -> io::Result<Vec<u8>> {
    let mut out = Vec::from(b"\x89PNG\r\n\x1a\n");
    let mut header = Vec::from((w as u32).to_be_bytes());
    header.extend_from_slice(&(h as u32).to_be_bytes());
    header.extend_from_slice(&[8, 6, 0, 0, 0]);
    chunk(&mut out, b"IHDR", &header);
    let mut stream = fdeflate::Compressor::new(Vec::new())?;
    let mut row = vec![0; 4 * w + 1];
    let mut previous = vec![0; 4 * w];
    row[0] = 2; // PNG Up. Unchanged spans have all-zero residuals.
    let mut above: &[u8] = &[];
    for line in pixels.chunks_exact(w * 4) {
        row[1..].fill(0);
        for (i, block) in line.chunks(256).enumerate() {
            let start = i * 256;
            if above.get(start..start + block.len()) == Some(block) {
                continue;
            }
            for (j, px) in block.chunks_exact(4).enumerate() {
                let x = start + j * 4;
                let a = u32::from(px[3]);
                let mut rgba = [px[2], px[1], px[0], px[3]];
                if a != 255 && a != 0 {
                    for v in &mut rgba[..3] {
                        *v = ((u32::from(*v) * 255 + a / 2) / a).min(255) as u8;
                    }
                }
                for (k, v) in rgba.into_iter().enumerate() {
                    row[1 + x + k] = v.wrapping_sub(previous[x + k]);
                    previous[x + k] = v;
                }
            }
        }
        stream.write_data(&row)?;
        above = line;
    }
    chunk(&mut out, b"IDAT", &stream.finish()?);
    chunk(&mut out, b"IEND", &[]);
    Ok(out)
}

/// # Safety
/// Live canvas, `cap` writable bytes.
#[no_mangle]
pub unsafe extern "C" fn kp_png(c: *const Canvas, dst: *mut u8, cap: usize) -> usize {
    let p = &(&*c).layers[0].px;
    let Ok(d) = png(p.data(), p.width() as usize, p.height() as usize) else { return 0 };
    if d.len() > cap { return 0; }
    dst.copy_from_nonoverlapping(d.as_ptr(), d.len());
    d.len()
}

// ── canvases ─────────────────────────────────────────────────────────────────
#[no_mangle]
pub extern "C" fn kp_new(w: u32, h: u32) -> *mut Canvas {
    if w == 0 || h == 0 || w > 10_000 || h > 10_000 {
        return std::ptr::null_mut();
    }
    Pixmap::new(w, h).map_or(std::ptr::null_mut(), |px| Box::into_raw(Box::new(Canvas { layers: vec![Layer { px, x: 0, y: 0 }] })))
}
/// # Safety
/// `c` came from kp_new and is not used again.
#[no_mangle]
pub unsafe extern "C" fn kp_free(c: *mut Canvas) {
    if !c.is_null() { drop(Box::from_raw(c)); }
}
/// # Safety
/// `c` is a live canvas; the pointer lasts until it is freed.
#[no_mangle]
pub unsafe extern "C" fn kp_data(c: *mut Canvas) -> *mut u8 {
    (&mut *c).layers[0].px.data_mut().as_mut_ptr()
}
/// # Safety
/// `c` is a live canvas.
#[no_mangle]
pub unsafe extern "C" fn kp_group(c: *mut Canvas, x: i32, y: i32, w: u32, h: u32) {
    let c = &mut *c;
    c.layers.push(Layer { px: Pixmap::new(w.max(1), h.max(1)).unwrap(), x, y });
}
/// Put the group back at `alpha`, or (ink >= 0) use its coverage as a mask for one colour.
/// # Safety
/// `c` is a live canvas.
#[no_mangle]
pub unsafe extern "C" fn kp_ungroup(c: *mut Canvas, alpha: f32, r: f32, g: f32, b: f32, as_mask: i32) {
    let c = &mut *c;
    if c.layers.len() < 2 { return; }
    let top = c.layers.pop().unwrap();
    let under = c.layers.last_mut().unwrap();
    if as_mask == 0 {
        let p = PixmapPaint { opacity: alpha, ..Default::default() };
        under.px.draw_pixmap(top.x - under.x, top.y - under.y, top.px.as_ref(), &p, Transform::identity(), None);
        return;
    }
    let cov: Vec<u8> = top.px.data().chunks_exact(4).map(|p| p[3]).collect();
    blend(under, top.x, top.y, top.px.width(), top.px.height(), &cov, [r, g, b, alpha], None, &None);
}

/// Coverage times colour, source over, premultiplied BGRA.
fn blend(l: &mut Layer, x: i32, y: i32, w: u32, h: u32, cov: &[u8], rgba: [f32; 4], fade: Option<(f32, f32)>, clip: &Clip) {
    let (pw, ph) = (l.px.width() as i32, l.px.height() as i32);
    let (x0, y0) = (x - l.x, y - l.y);
    let (mut cx0, mut cy0, mut cx1, mut cy1) = (0, 0, pw, ph);
    if let Some((a, b, c, d, _)) = clip {
        (cx0, cy0) = (cx0.max(a.round() as i32 - l.x), cy0.max(b.round() as i32 - l.y));
        (cx1, cy1) = (cx1.min(c.round() as i32 - l.x), cy1.min(d.round() as i32 - l.y));
    }
    let data = l.px.data_mut();
    let col = [rgba[2], rgba[1], rgba[0]].map(|v| (v * 255.0).round());
    for row in y0.max(cy0)..(y0 + h as i32).min(cy1) {
        for c in x0.max(cx0)..(x0 + w as i32).min(cx1) {
            let k = cov[((row - y0) as u32 * w + (c - x0) as u32) as usize];
            if k == 0 { continue; }
            let mut a = k as f32 / 255.0 * rgba[3];
            if let Some((f0, f1)) = fade {
                a *= 1.0 - (((c + l.x) as f32 + 0.5 - f0) / (f1 - f0).max(1e-3)).clamp(0.0, 1.0);
            }
            let p = &mut data[((row * pw + c) * 4) as usize..][..4];
            for i in 0..3 { p[i] = (col[i] * a + p[i] as f32 * (1.0 - a) + 0.5) as u8; }
            p[3] = (255.0 * a + p[3] as f32 * (1.0 - a) + 0.5) as u8;
        }
    }
}

// ── shapes ───────────────────────────────────────────────────────────────────
fn path_of(ops: &[f32], dx: f32, dy: f32) -> Option<Path> {
    let (mut b, mut i) = (PathBuilder::new(), 0);
    let mut open = false;
    while i < ops.len() {
        match ops[i] as i32 {
            0 => { b.move_to(ops[i + 1] - dx, ops[i + 2] - dy); open = true; i += 3; }
            1 => { b.line_to(ops[i + 1] - dx, ops[i + 2] - dy); i += 3; }
            2 => { b.close(); open = false; i += 1; }
            3 => {
                // arc: cx cy r a0 a1, joined by a line from the current point as cairo does
                let (cx, cy, r, a0, a1) = (ops[i + 1] - dx, ops[i + 2] - dy, ops[i + 3], ops[i + 4], ops[i + 5]);
                let n = ((a1 - a0).abs() / std::f32::consts::FRAC_PI_2).ceil().max(1.0) as i32;
                let (d, k) = ((a1 - a0) / n as f32, 4.0 / 3.0 * ((a1 - a0) / n as f32 / 4.0).tan() * r);
                let at = |t: f32| (cx + r * t.cos(), cy + r * t.sin());
                let (sx, sy) = at(a0);
                if open { b.line_to(sx, sy) } else { b.move_to(sx, sy) }
                open = true;
                for j in 0..n {
                    let (t0, t1) = (a0 + d * j as f32, a0 + d * (j + 1) as f32);
                    let ((x0, y0), (x1, y1)) = (at(t0), at(t1));
                    b.cubic_to(x0 - k * t0.sin(), y0 + k * t0.cos(), x1 + k * t1.sin(), y1 - k * t1.cos(), x1, y1);
                }
                i += 6;
            }
            _ => return None,
        }
    }
    b.finish()
}

fn clip_mask(clip: &[f32], l: &Layer, bounds: Rect) -> Option<Mask> {
    if clip.is_empty() { return None; }
    let p = path_of(clip, l.x as f32, l.y as f32)?;
    let c = p.bounds();
    let simple = clip.iter().step_by(1).count() == 13; // move, three lines and a close: one rectangle
    if simple && c.left() <= bounds.left() && c.top() <= bounds.top() && c.right() >= bounds.right() && c.bottom() >= bounds.bottom() {
        return None;
    }
    let mut m = Mask::new(l.px.width(), l.px.height())?;
    m.fill_path(&p, FillRule::Winding, true, Transform::identity());
    Some(m)
}

/// Fill (width < 0) or stroke a path. `grad` is null or x0, x1: the colour runs out between them. `over` 0 replaces what is there.
/// # Safety
/// Live canvas and arrays of the given lengths.
#[no_mangle]
pub unsafe extern "C" fn kp_path(c: *mut Canvas, ops: *const f32, n: usize, rgba: *const f32, width: f32, round: i32, over: i32, clip: *const f32, cn: usize) {
    let l = (&mut *c).layers.last_mut().unwrap();
    let (ops, k) = (slice::from_raw_parts(ops, n), slice::from_raw_parts(rgba, 4));
    let clip = if cn == 0 { &[][..] } else { slice::from_raw_parts(clip, cn) };
    let Some(p) = path_of(ops, l.x as f32, l.y as f32) else { return };
    let mut paint = Paint { anti_alias: true, ..Default::default() };
    paint.set_color(Color::from_rgba(k[2], k[1], k[0], k[3].clamp(0.0, 1.0)).unwrap_or(Color::BLACK));
    if over == 0 { paint.blend_mode = BlendMode::Source; }
    let m = clip_mask(clip, l, p.bounds().outset(width.max(0.0) + 1.0, width.max(0.0) + 1.0).unwrap_or(p.bounds()));
    if width < 0.0 {
        l.px.fill_path(&p, &paint, FillRule::Winding, Transform::identity(), m.as_ref());
    } else {
        let s = Stroke { width, line_cap: if round & 1 != 0 { LineCap::Round } else { LineCap::Butt }, line_join: if round & 2 != 0 { LineJoin::Round } else { LineJoin::Miter }, ..Default::default() };
        l.px.stroke_path(&p, &paint, &s, Transform::identity(), m.as_ref());
    }
}
/// Everything inside the clip in one colour.
/// # Safety
/// As kp_path.
#[no_mangle]
pub unsafe extern "C" fn kp_paint(c: *mut Canvas, rgba: *const f32, over: i32, clip: *const f32, cn: usize) {
    let l = (&*c).layers.last().unwrap();
    let (x, y, w, h) = (l.x as f32, l.y as f32, l.px.width() as f32, l.px.height() as f32);
    let all = [0.0, x, y, 1.0, x + w, y, 1.0, x + w, y + h, 1.0, x, y + h, 2.0];
    if cn > 0 { kp_path(c, clip, cn, rgba, -1.0, 0, over, std::ptr::null(), 0) } else { kp_path(c, all.as_ptr(), all.len(), rgba, -1.0, 0, over, std::ptr::null(), 0) }
}
/// Draw one canvas on another, scaled by `k` (1, or 1/2 with the mean of four) inside the clip.
/// # Safety
/// Two live canvases.
#[no_mangle]
pub unsafe extern "C" fn kp_blit(c: *mut Canvas, src: *const Canvas, x: f32, y: f32, k: f32, clip: *const f32, cn: usize) {
    let l = (&mut *c).layers.last_mut().unwrap();
    let s = &(&*src).layers[0].px;
    let clip = if cn == 0 { &[][..] } else { slice::from_raw_parts(clip, cn) };
    let (dx, dy) = (x - l.x as f32, y - l.y as f32);
    let Some(r) = Rect::from_xywh(dx, dy, s.width() as f32 * k, s.height() as f32 * k) else { return };
    let m = clip_mask(clip, l, r);
    let p = PixmapPaint { quality: if k == 1.0 { tiny_skia::FilterQuality::Nearest } else { tiny_skia::FilterQuality::Bilinear }, ..Default::default() };
    l.px.draw_pixmap(0, 0, s.as_ref(), &p, Transform::from_row(k, 0.0, 0.0, k, dx, dy), m.as_ref());
}

// ── marks ────────────────────────────────────────────────────────────────────
/// The SVG file fitted into a box on the top layer. 1 when it drew.
/// # Safety
/// Live canvas, NUL-terminated path.
#[no_mangle]
pub unsafe extern "C" fn kp_svg(c: *mut Canvas, file: *const c_char, x: f32, y: f32, w: f32, h: f32, clip: *const f32, cn: usize) -> i32 {
    let (l, file) = ((&mut *c).layers.last_mut().unwrap(), text_of(file));
    let clip = if cn == 0 { &[][..] } else { slice::from_raw_parts(clip, cn) };
    SVG.with(|s| {
        let mut s = s.borrow_mut();
        if s.len() > 256 { s.clear(); }
        let tree = s.entry(file.to_owned()).or_insert_with(|| usvg::Tree::from_data(&std::fs::read(file).ok()?, &usvg::Options::default(), &usvg::Resolvers::default()).ok());
        let Some(tree) = tree else { return 0 };
        let (tw, th) = (tree.size().width(), tree.size().height());
        let k = (w / tw).min(h / th);
        let (left, top) = ((x + (w - tw * k) / 2.0), (y + (h - th * k) / 2.0));
        let (x0, y0) = (left.floor() as i32 - 1, top.floor() as i32 - 1);
        let (gw, gh) = ((tw * k).ceil() as u32 + 3, (th * k).ceil() as u32 + 3);
        let Some(mut g) = rts::Pixmap::new(gw, gh) else { return 0 };
        resvg::render(tree, rts::Transform::from_row(k, 0.0, 0.0, k, left - x0 as f32, top - y0 as f32), &mut g.as_mut());
        for p in g.data_mut().chunks_exact_mut(4) { p.swap(0, 2); }
        let r = Rect::from_xywh((x0 - l.x) as f32, (y0 - l.y) as f32, gw as f32, gh as f32).unwrap();
        let m = clip_mask(clip, l, r);
        l.px.draw_pixmap(x0 - l.x, y0 - l.y, g.as_ref(), &PixmapPaint::default(), Transform::identity(), m.as_ref());
        1
    })
}

// ── text ─────────────────────────────────────────────────────────────────────
/// Load fonts: `files` is newline separated, empty for every installed font. Returns how many faces there are.
/// # Safety
/// NUL-terminated string.
#[no_mangle]
pub unsafe extern "C" fn kp_fonts(files: *const c_char, hint: i32) -> usize {
    let files = text_of(files);
    guard(|| {
        let mut db = fontdb::Database::new();
        if files.is_empty() { db.load_system_fonts() } else { for f in files.lines() { let _ = db.load_font_file(f); } }
        let n = db.len();
        TEXT.with(|t| *t.borrow_mut() = Some(Text { fonts: FontSystem::new_with_locale_and_db("en-US".into(), db), swash: SwashCache::new(), glyphs: HashMap::new(), hint: hint != 0 }));
        n
    })
}

/// Add one more font file (found for a character the others lack). Returns how many faces there are.
/// # Safety
/// NUL-terminated string.
#[no_mangle]
pub unsafe extern "C" fn kp_add_font(file: *const c_char) -> usize {
    let file = text_of(file);
    TEXT.with(|t| t.borrow_mut().as_mut().map_or(0, |t| { let _ = t.fonts.db_mut().load_font_file(file); t.fonts.db().len() }))
}

/// The characters shown as emoji by default below U+1F000 (Unicode's Emoji_Presentation).
fn shown_as_emoji(c: char) -> bool {
    matches!(c as u32, 0x1F000..=0x1FAFF | 0x231A..=0x231B | 0x23E9..=0x23EC | 0x23F0 | 0x23F3 | 0x25FD..=0x25FE | 0x2614..=0x2615 | 0x2648..=0x2653 | 0x267F | 0x2693 | 0x26A1 | 0x26AA..=0x26AB | 0x26BD..=0x26BE
        | 0x26C4..=0x26C5 | 0x26CE | 0x26D4 | 0x26EA | 0x26F2..=0x26F3 | 0x26F5 | 0x26FA | 0x26FD | 0x2705 | 0x270A..=0x270B | 0x2728 | 0x274C | 0x274E | 0x2753..=0x2755 | 0x2757 | 0x2795..=0x2797 | 0x27B0 | 0x27BF
        | 0x2B1B..=0x2B1C | 0x2B50 | 0x2B55)
}
/// The text cut where emoji start and end, so that they come from the colour font and a whole sequence stays in one piece.
fn emoji_runs(text: &str) -> Vec<(&str, bool)> {
    let (mut out, mut start, mut was) = (vec![], 0, false);
    let mut it = text.char_indices().peekable();
    while let Some((i, c)) = it.next() {
        let next = it.peek().map(|x| x.1);
        let now = next != Some('\u{FE0E}') && (shown_as_emoji(c) || next == Some('\u{FE0F}') || was && matches!(c, '\u{FE0F}' | '\u{200D}' | '\u{20E3}' | '\u{2640}' | '\u{2642}' | '\u{2695}' | '\u{E0020}'..='\u{E007F}'));
        if now != was && i > start { out.push((&text[start..i], was)); start = i; }
        was = now;
    }
    out.push((&text[start..], was));
    out
}

/// Shape one line. `width` < 0: as long as it is; else cut with an ellipsis at the end, or in the middle.
/// # Safety
/// NUL-terminated strings, `out` holds three floats: width, ascent, descent.
#[no_mangle]
pub unsafe extern "C" fn kp_layout(text: *const c_char, families: *const c_char, size: f32, weight: u16, width: f32, middle: i32, tnum: i32, track: f32, out: *mut f32) -> *mut Layout {
    let (text, families) = (text_of(text), text_of(families));
    TEXT.with(|t| {
        let mut t = t.borrow_mut();
        let Some(t) = t.as_mut() else { return std::ptr::null_mut() };
        let fam = families.split(',').map(str::trim).find(|f| t.fonts.db().faces().any(|i| i.families.iter().any(|(n, _)| n.eq_ignore_ascii_case(f))));
        let mut a = Attrs::new().family(fam.map_or(Family::SansSerif, Family::Name)).weight(Weight(weight));
        if tnum != 0 { let mut f = FontFeatures::new(); f.enable(FeatureTag::new(b"tnum")); a = a.font_features(f); }
        if track != 0.0 { a = a.letter_spacing(track / size); }
        let _ = LetterSpacing(0.0);
        let mut b = Buffer::new_empty(Metrics::new(size, size * 1.25));
        b.set_wrap(Wrap::None);
        b.set_hinting(Hinting::Disabled);
        if width >= 0.0 {
            let lim = EllipsizeHeightLimit::Lines(1);
            b.set_ellipsize(if middle != 0 { Ellipsize::Middle(lim) } else { Ellipsize::End(lim) });
            b.set_size(Some(width), None);
        }
        let emoji = if text.is_ascii() { None } else { t.fonts.db().faces().find_map(|f| f.families.iter().map(|x| &x.0).find(|n| n.contains("Emoji")).cloned()) };
        match &emoji {
            Some(e) => b.set_rich_text(emoji_runs(text).into_iter().map(|(s, yes)| (s, if yes { a.clone().family(Family::Name(e)) } else { a.clone() })), &a, Shaping::Advanced, None),
            None => b.set_text(text, &a, Shaping::Advanced, None),
        }
        b.shape_until_scroll(&mut t.fonts, false);
        let (mut l, mut first) = (Layout { glyphs: vec![], w: 0.0, ascent: 0.0, descent: 0.0 }, None);
        if let Some(line) = b.line_layout(&mut t.fonts, 0).and_then(|v| v.first()) {
            l.w = line.w;
            // An RTL line is set at the right edge of its box: bring it back to the start, as the callers place boxes themselves.
            let x0 = line.glyphs.iter().map(|g| g.x).fold(f32::MAX, f32::min);
            for g in &line.glyphs {
                let gx = g.x - x0 + g.font_size * g.x_offset;
                let (key, x, y) = CacheKey::new(g.font_id, g.glyph_id, g.font_size, (gx, -g.font_size * g.y_offset + g.y), g.font_weight, CacheKeyFlags::empty());
                first.get_or_insert(g.font_id);
                l.glyphs.push((GlyphKey { font: g.font_id, glyph: g.glyph_id, size: key.font_size_bits, weight: g.font_weight.0, bin: key.x_bin as u8 }, x, y));
            }
            (l.ascent, l.descent) = (line.max_ascent.round(), line.max_descent.round());
        }
        out.copy_from_nonoverlapping([l.w, l.ascent, l.descent].as_ptr(), 3);
        Box::into_raw(Box::new(l))
    })
}
/// # Safety
/// From kp_layout, not used again.
#[no_mangle]
pub unsafe extern "C" fn kp_layout_free(l: *mut Layout) {
    if !l.is_null() { drop(Box::from_raw(l)); }
}

struct Pen(Vec<zeno::Command>, f32);
impl OutlinePen for Pen {
    fn move_to(&mut self, x: f32, y: f32) { self.0.push(zeno::Command::MoveTo([x + self.1, y].into())) }
    fn line_to(&mut self, x: f32, y: f32) { self.0.push(zeno::Command::LineTo([x + self.1, y].into())) }
    fn quad_to(&mut self, cx: f32, cy: f32, x: f32, y: f32) { self.0.push(zeno::Command::QuadTo([cx + self.1, cy].into(), [x + self.1, y].into())) }
    fn curve_to(&mut self, a: f32, b: f32, c: f32, d: f32, x: f32, y: f32) { self.0.push(zeno::Command::CurveTo([a + self.1, b].into(), [c + self.1, d].into(), [x + self.1, y].into())) }
    fn close(&mut self) { self.0.push(zeno::Command::Close) }
}

/// COLRv1 glyphs (Fedora's emoji), which swash leaves out: skrifa walks the paint graph, tiny-skia fills.
struct Colr<'a, 'b> {
    font: &'b FontRef<'a>,
    at: LocationRef<'b>,
    palette: Vec<[u8; 4]>,
    px: Vec<(Pixmap, BlendMode)>,
    tf: Vec<Transform>,
    clips: Vec<Mask>,
}
struct Outline(PathBuilder);
impl OutlinePen for Outline {
    fn move_to(&mut self, x: f32, y: f32) { self.0.move_to(x, y) }
    fn line_to(&mut self, x: f32, y: f32) { self.0.line_to(x, y) }
    fn quad_to(&mut self, a: f32, b: f32, x: f32, y: f32) { self.0.quad_to(a, b, x, y) }
    fn curve_to(&mut self, a: f32, b: f32, c: f32, d: f32, x: f32, y: f32) { self.0.cubic_to(a, b, c, d, x, y) }
    fn close(&mut self) { self.0.close() }
}
impl Colr<'_, '_> {
    fn now(&self) -> Transform { *self.tf.last().unwrap() }
    fn colour(&self, i: u16, alpha: f32) -> Color {
        let c = self.palette.get(i as usize).copied().unwrap_or([160, 160, 160, 255]);
        Color::from_rgba8(c[0], c[1], c[2], (c[3] as f32 * alpha.clamp(0.0, 1.0)).round() as u8)
    }
    fn stops(&self, s: &[ColorStop]) -> Vec<GradientStop> { s.iter().map(|s| GradientStop::new(s.offset, self.colour(s.palette_index, s.alpha))).collect() }
    fn clip(&mut self, path: Option<Path>) {
        let (w, h) = (self.px[0].0.width(), self.px[0].0.height());
        let mut m = self.clips.last().cloned().unwrap_or_else(|| { let mut m = Mask::new(w, h).unwrap(); m.data_mut().fill(255); m });
        match path { Some(p) => m.intersect_path(&p, FillRule::Winding, true, self.now()), None => m.data_mut().fill(0) }
        self.clips.push(m);
    }
}
fn spread(e: Extend) -> SpreadMode { match e { Extend::Repeat => SpreadMode::Repeat, Extend::Reflect => SpreadMode::Reflect, _ => SpreadMode::Pad } }
impl ColorPainter for Colr<'_, '_> {
    fn push_transform(&mut self, t: skrifa::color::Transform) { let n = self.now().pre_concat(Transform::from_row(t.xx, t.yx, t.xy, t.yy, t.dx, t.dy)); self.tf.push(n) }
    fn pop_transform(&mut self) { self.tf.pop(); }
    fn push_clip_glyph(&mut self, g: GlyphId) {
        let mut pen = Outline(PathBuilder::new());
        if let Some(o) = self.font.outline_glyphs().get(g) { let _ = o.draw(DrawSettings::unhinted(Size::unscaled(), self.at), &mut pen); }
        self.clip(pen.0.finish())
    }
    fn push_clip_box(&mut self, b: skrifa::metrics::BoundingBox) { self.clip(Rect::from_ltrb(b.x_min, b.y_min, b.x_max, b.y_max).map(PathBuilder::from_rect)) }
    fn pop_clip(&mut self) { self.clips.pop(); }
    fn fill(&mut self, brush: Brush<'_>) {
        let (t, p) = (self.now(), |p: skrifa::raw::types::Point<f32>| Point::from_xy(p.x, p.y));
        let shader = match brush {
            Brush::Solid { palette_index, alpha } => Some(Shader::SolidColor(self.colour(palette_index, alpha))),
            Brush::LinearGradient { p0, p1, color_stops, extend } => LinearGradient::new(p(p0), p(p1), self.stops(color_stops), spread(extend), t),
            Brush::RadialGradient { c0, r0, c1, r1, color_stops, extend } => RadialGradient::new(p(c0), r0.max(0.0), p(c1), r1.max(0.0), self.stops(color_stops), spread(extend), t),
            Brush::SweepGradient { c0, start_angle, end_angle, color_stops, extend } =>   // clockwise, in a space whose y points up
                SweepGradient::new(Point::zero(), start_angle, end_angle, self.stops(color_stops), spread(extend), t.pre_translate(c0.x, c0.y).pre_scale(1.0, -1.0)),
        };
        let Some(shader) = shader else { return };
        let px = &mut self.px.last_mut().unwrap().0;
        let all = Rect::from_ltrb(0.0, 0.0, px.width() as f32, px.height() as f32).unwrap();
        px.fill_rect(all, &Paint { shader, ..Default::default() }, Transform::identity(), self.clips.last());
    }
    fn push_layer(&mut self, m: CompositeMode) {
        let (w, h) = (self.px[0].0.width(), self.px[0].0.height());
        let mode = match m { CompositeMode::Clear => BlendMode::Clear, CompositeMode::Src => BlendMode::Source, CompositeMode::Dest => BlendMode::Destination, CompositeMode::DestOver => BlendMode::DestinationOver,
            CompositeMode::SrcIn => BlendMode::SourceIn, CompositeMode::DestIn => BlendMode::DestinationIn, CompositeMode::SrcOut => BlendMode::SourceOut, CompositeMode::DestOut => BlendMode::DestinationOut,
            CompositeMode::SrcAtop => BlendMode::SourceAtop, CompositeMode::DestAtop => BlendMode::DestinationAtop, CompositeMode::Xor => BlendMode::Xor, CompositeMode::Plus => BlendMode::Plus, CompositeMode::Screen => BlendMode::Screen,
            CompositeMode::Overlay => BlendMode::Overlay, CompositeMode::Darken => BlendMode::Darken, CompositeMode::Lighten => BlendMode::Lighten, CompositeMode::Multiply => BlendMode::Multiply, CompositeMode::SoftLight => BlendMode::SoftLight,
            CompositeMode::HardLight => BlendMode::HardLight, _ => BlendMode::SourceOver };
        self.px.push((Pixmap::new(w, h).unwrap(), mode));
    }
    fn pop_layer(&mut self) {
        let Some((top, blend_mode)) = (if self.px.len() > 1 { self.px.pop() } else { None }) else { return };
        let clip = self.clips.last();
        self.px.last_mut().unwrap().0.draw_pixmap(0, 0, top.as_ref(), &PixmapPaint { blend_mode, ..Default::default() }, Transform::identity(), clip);
    }
}
fn colr(f: &FontRef, at: LocationRef, g: &ColorGlyph, size: f32) -> Option<Glyph> {
    let em = size / f.metrics(Size::unscaled(), at).units_per_em as f32;
    let (w, base) = ((size * 1.5).ceil(), (size * 1.2).ceil());
    let palette = f.color_palettes().get(0)?.colors().iter().map(|c| [c.red, c.green, c.blue, c.alpha]).collect();
    let mut p = Colr { font: f, at, palette, px: vec![(Pixmap::new(w as u32, w as u32)?, BlendMode::SourceOver)], tf: vec![Transform::from_row(em, 0.0, 0.0, -em, 0.0, base)], clips: vec![] };
    g.paint(at, &mut p).ok()?;
    let data = p.px[0].0.pixels().iter().flat_map(|c| { let c = c.demultiply(); [c.red(), c.green(), c.blue(), c.alpha()] }).collect();
    Some(Glyph { left: 0, top: base as i32, w: w as u32, h: w as u32, color: true, data })
}

/// One glyph: FreeType's "light" treatment (vertical hinting only), exact coverage. Colour glyphs come from swash.
fn raster(t: &mut Text, k: GlyphKey) -> Option<Glyph> {
    let index = t.fonts.db().face(k.font)?.index;
    let font = t.fonts.get_font(k.font, Weight(k.weight))?;
    let size = f32::from_bits(k.size);
    let f = FontRef::from_index(font.data(), index).ok()?;
    let loc = f.axes().location([("wght", k.weight as f32), ("opsz", size)]);
    let colour = f.color_glyphs().get(GlyphId::new(k.glyph as u32)).is_some() || f.bitmap_strikes().len() > 0;
    if let Some(g) = f.color_glyphs().get_with_format(GlyphId::new(k.glyph as u32), ColorGlyphFormat::ColrV1) { return colr(&f, LocationRef::from(&loc), &g, size); }
    if !colour {
        let set = f.outline_glyphs();
        let g = set.get(GlyphId::new(k.glyph as u32))?;
        let mut pen = Pen(vec![], k.bin as f32 / 4.0);
        let cff = !matches!(set.format(), Some(OutlineGlyphFormat::Glyf));
        let target = Target::Smooth { mode: SmoothMode::Light, symmetric_rendering: false, preserve_linear_metrics: true };
        let opts = HintingOptions { engine: if cff { Engine::Interpreter } else { Engine::Auto(None) }, target };
        let hinted = if t.hint { HintingInstance::new(&set, Size::new(size), &loc, opts).ok() } else { None };
        let drew = hinted.is_some_and(|h| g.draw(DrawSettings::hinted(&h, false), &mut pen).is_ok());
        if !drew { pen.0.clear(); g.draw(DrawSettings::unhinted(Size::new(size), LocationRef::from(&loc)), &mut pen).ok()?; }
        let (data, p) = zeno::Mask::new(&pen.0[..]).origin(zeno::Origin::BottomLeft).render();
        return Some(Glyph { left: p.left, top: p.top + p.height as i32, w: p.width, h: p.height, color: false, data });
    }
    let (key, ..) = CacheKey::new(k.font, k.glyph, size, (0.0, 0.0), Weight(k.weight), CacheKeyFlags::empty());
    let i = t.swash.get_image_uncached(&mut t.fonts, key)?;
    Some(Glyph { left: i.placement.left, top: i.placement.top, w: i.placement.width, h: i.placement.height, color: i.content == SwashContent::Color, data: i.data })
}

/// Draw a shaped line with its baseline on whole pixels. `fade` is null or x0, x1.
/// # Safety
/// Live canvas and layout.
#[no_mangle]
pub unsafe extern "C" fn kp_text(c: *mut Canvas, l: *const Layout, x: f32, y: f32, rgba: *const f32, fade: *const f32, clip: *const f32) {
    let (layer, l, k) = ((&mut *c).layers.last_mut().unwrap(), &*l, slice::from_raw_parts(rgba, 4));
    let fade = if fade.is_null() { None } else { Some((*fade, *fade.add(1))) };
    let clip: Clip = if clip.is_null() { None } else { let c = slice::from_raw_parts(clip, 4); Some((c[0], c[1], c[2], c[3], None)) };
    let (ox, base) = (x.round() as i32, (y + l.ascent).round() as i32);
    TEXT.with(|t| {
        let mut t = t.borrow_mut();
        let Some(t) = t.as_mut() else { return };
        if t.glyphs.len() > 4096 { t.glyphs.clear(); }
        for (key, gx, gy) in &l.glyphs {
            if !t.glyphs.contains_key(key) { let g = raster(t, *key); t.glyphs.insert(*key, g); }
            let Some(Some(g)) = t.glyphs.get(key) else { continue };
            let (left, top) = (ox + gx + g.left, base + gy - g.top);
            if !g.color {
                blend(layer, left, top, g.w, g.h, &g.data, [k[0], k[1], k[2], k[3]], fade, &clip);
                continue;
            }
            let Some(mut p) = Pixmap::new(g.w.max(1), g.h.max(1)) else { continue };
            for (d, s) in p.data_mut().chunks_exact_mut(4).zip(g.data.chunks_exact(4)) {
                let a = s[3] as u32;
                let m = |v: u8| ((v as u32 * a + 127) / 255) as u8;
                d.copy_from_slice(&[m(s[2]), m(s[1]), m(s[0]), s[3]]);
            }
            let m = clip.as_ref().and_then(|c| { let r = Rect::from_ltrb(c.0 - layer.x as f32, c.1 - layer.y as f32, c.2 - layer.x as f32, c.3 - layer.y as f32)?;
                let mut m = Mask::new(layer.px.width(), layer.px.height())?; m.fill_path(&PathBuilder::from_rect(r), FillRule::Winding, true, Transform::identity()); Some(m) });
            layer.px.draw_pixmap(left - layer.x, top - layer.y, p.as_ref(), &PixmapPaint { opacity: k[3], ..Default::default() }, Transform::identity(), m.as_ref());
        }
    });
}
