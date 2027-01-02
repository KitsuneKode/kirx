//! One line of text: which font draws what, the order it is read in, where it is cut, and where each glyph goes.
use crate::{
    fonts::{unseen, Fonts},
    Error, Result,
};
use harfrust::{unicode, Buffer, Direction, Feature, Script, ShapeOptions, ShaperFont, Tag};
use std::ops::Range;
use unicode_bidi::{Level, ParagraphBidiInfo};
use unicode_segmentation::UnicodeSegmentation;

const CHARS_MAX: usize = 2048; // wider than any window kirX draws in; a title past this only costs time

pub struct Style<'a> {
    pub families: &'a str,
    pub size: f32,
    pub weight: u16,
    pub width: Option<f32>, // cut with an ellipsis past this
    pub middle: bool,       // in the middle: a branch keeps its end
    pub tabular: bool,
    pub track: f32,
}

#[derive(Clone, Copy, PartialEq, Eq, Hash)]
pub enum Shape {
    Glyph { face: u32, id: u32 },
    Missing { face: u32, c: char }, // no installed font has it: a box with its number, as Pango draws
}

pub struct Placed {
    pub shape: Shape,
    pub x: f32,
    pub y: i32,
}

pub struct Line {
    pub glyphs: Vec<Placed>,
    pub size: f32,
    pub width: f32, // whole pixels that hold it, as Pango answers
    pub ascent: f32,
    pub height: f32,
}

struct Run {
    text: Range<usize>,
    face: Option<u32>,
    script: Script,
    level: Level,
    list: usize,
}
struct Inked {
    shape: Shape,
    advance: f32,
    dx: f32,
    dy: f32,
    cluster: usize,
}
struct Shaped {
    runs: Vec<(Level, Vec<Inked>)>,
    width: f32,
    ascent: f32,
    descent: f32,
    rtl: bool,
}

/// Shown as a colour picture without being asked (Unicode's Emoji_Presentation).
fn emoji_by_itself(c: char) -> bool {
    matches!(c as u32, 0x1F004 | 0x1F0CF | 0x1F18E | 0x1F191..=0x1F19A | 0x1F1E6..=0x1F202 | 0x1F21A | 0x1F22F | 0x1F232..=0x1F236 | 0x1F238..=0x1F23A
        | 0x1F250..=0x1F251 | 0x1F300..=0x1F320 | 0x1F32D..=0x1F335 | 0x1F337..=0x1F37C | 0x1F37E..=0x1F393 | 0x1F3A0..=0x1F3CA | 0x1F3CF..=0x1F3D3
        | 0x1F3E0..=0x1F3F0 | 0x1F3F4 | 0x1F3F8..=0x1F43E | 0x1F440 | 0x1F442..=0x1F4FC | 0x1F4FF..=0x1F53D | 0x1F54B..=0x1F54E | 0x1F550..=0x1F567
        | 0x1F57A | 0x1F595..=0x1F596 | 0x1F5A4 | 0x1F5FB..=0x1F64F | 0x1F680..=0x1F6C5 | 0x1F6CC | 0x1F6D0..=0x1F6D2 | 0x1F6D5..=0x1F6DF
        | 0x1F6EB..=0x1F6EC | 0x1F6F4..=0x1F6FC | 0x1F7E0..=0x1F7F0 | 0x1F90C..=0x1F93A | 0x1F93C..=0x1F945 | 0x1F947..=0x1F9FF | 0x1FA70..=0x1FAFF
        | 0x231A..=0x231B | 0x23E9..=0x23EC | 0x23F0 | 0x23F3 | 0x25FD..=0x25FE | 0x2614..=0x2615 | 0x2648..=0x2653 | 0x267F | 0x2693 | 0x26A1
        | 0x26AA..=0x26AB | 0x26BD..=0x26BE | 0x26C4..=0x26C5 | 0x26CE | 0x26D4 | 0x26EA | 0x26F2..=0x26F3 | 0x26F5 | 0x26FA | 0x26FD | 0x2705
        | 0x270A..=0x270B | 0x2728 | 0x274C | 0x274E | 0x2753..=0x2755 | 0x2757 | 0x2795..=0x2797 | 0x27B0 | 0x27BF | 0x2B1B..=0x2B1C | 0x2B50 | 0x2B55)
}

fn is_emoji(cluster: &str) -> bool {
    let first = cluster.chars().next().unwrap_or(' ');
    !cluster.contains('\u{FE0E}')
        && (emoji_by_itself(first)
            || !cluster.is_ascii() && cluster.contains(['\u{FE0F}', '\u{20E3}']))
}

/// The face that has the whole of `cluster`, else the one that has its letter.
fn face_of(fonts: &mut Fonts, list: usize, cluster: &str) -> Option<u32> {
    let mut chars = cluster.chars().filter(|&c| !unseen(c));
    let Some(letter) = chars.next() else {
        return Some(fonts.first(list));
    };
    let face = fonts.face_for(list, letter)?;
    let (mut so_far, mut whole) = (letter, true);
    for mark in chars.clone() {
        // "e" and its accent can be one glyph in a font without loose accents.
        match unicode::compose(so_far as u32, mark as u32)
            .and_then(char::from_u32)
            .filter(|&c| fonts.has(face, c))
        {
            Some(both) => so_far = both,
            None => whole &= fonts.has(face, mark),
        }
    }
    if whole {
        return Some(face);
    }
    let other = chars
        .clone()
        .find_map(|mark| fonts.face_for(list, mark).filter(|&f| f != face));
    Some(
        other
            .filter(|&f| cluster.chars().all(|c| unseen(c) || fonts.has(f, c)))
            .unwrap_or(face),
    )
}

/// What opens, each with what closes it: the second is in the script, and so in the font, of the first.
const PAIRS: &str =
    "()[]{}<>«»‘’“”‹›⁅⁆⁽⁾₍₎〈〉❨❩❪❫❬❭❮❯❰❱❲❳❴❵⟦⟧⟨⟩⟪⟫《》「」『』【】〔〕〖〗〘〙〚〛";

fn runs(fonts: &mut Fonts, text: &str, style: &Style) -> Result<(Vec<Run>, bool)> {
    let bidi = (!text.is_ascii()).then(|| ParagraphBidiInfo::new(text, None));
    let level = |at: usize| bidi.as_ref().map_or(Level::ltr(), |b| b.levels[at]);
    let common = |s: Script| matches!(s, Script::COMMON | Script::INHERITED | Script::UNKNOWN);
    let mut script = text
        .chars()
        .map(|c| unicode::script(c as u32))
        .find(|&s| !common(s))
        .unwrap_or(Script::LATIN);
    let mut out: Vec<Run> = vec![];
    let mut open: Vec<(char, Script)> = vec![];
    for (at, cluster) in text.grapheme_indices(true) {
        let own = cluster
            .chars()
            .map(|c| unicode::script(c as u32))
            .find(|&s| !common(s));
        script = own.unwrap_or(script);
        let c = cluster.chars().next().unwrap_or(' ');
        if let Some(i) = PAIRS.chars().position(|p| p == c).filter(|_| own.is_none()) {
            if i % 2 == 0 {
                open.extend(PAIRS.chars().nth(i + 1).map(|close| (close, script)));
            } else if let Some(at) = open.iter().rposition(|o| o.0 == c) {
                script = open[at].1;
                open.truncate(at);
            }
        }
        let (range, level) = (at..at + cluster.len(), level(at));
        let blank = cluster.chars().all(char::is_whitespace);
        let pictures = fonts.list("emoji", 400, Script::COMMON)?;
        if let Some(last) = out
            .last_mut()
            .filter(|r| blank && r.level == level && r.list != pictures)
        {
            last.text.end = range.end;
            continue;
        }
        let mut list = fonts.list(style.families, style.weight, script)?;
        let first = fonts.first(list);
        let mut face = None;
        if is_emoji(cluster) {
            let picture = fonts.first(pictures);
            if cluster
                .chars()
                .next()
                .is_some_and(|c| fonts.has(picture, c))
            {
                (list, face) = (pictures, Some(picture));
            }
        }
        let face = if blank {
            Some(first)
        } else {
            face.or_else(|| face_of(fonts, list, cluster))
        };
        // A space is in the font of the word before it, but between a borrowed font and the first choice, in one script, in the first choice.
        let mut range = range;
        if let Some(r) = out.last_mut().filter(|r| {
            r.level == level && r.script == script && face == Some(first) && r.face != face
        }) {
            let words = text[r.text.clone()].trim_end().len();
            if words > 0 {
                (r.text.end, range.start) = (r.text.start + words, r.text.start + words);
            }
        }
        // Before the first word, or after a picture, it is in the font of what comes next.
        if let Some(r) = out.pop_if(|r| {
            r.level == level
                && r.script == script
                && list != pictures
                && face.is_some()
                && text[r.text.clone()].trim().is_empty()
        }) {
            range.start = r.text.start;
        }
        match out.last_mut() {
            Some(r)
                if r.face == face
                    && r.level == level
                    && r.list == list
                    && (r.script == script || face.is_none()) =>
            {
                r.text.end = range.end
            }
            _ => out.push(Run {
                text: range,
                face,
                script,
                level,
                list,
            }),
        }
    }
    Ok((out, bidi.is_some_and(|b| b.paragraph_level.is_rtl())))
}

fn shape(fonts: &mut Fonts, text: &str, style: &Style) -> Result<Shaped> {
    let (runs, rtl) = runs(fonts, text, style)?;
    let mut line = Shaped {
        runs: Vec::with_capacity(runs.len()),
        width: 0.0,
        ascent: 0.0,
        descent: 0.0,
        rtl,
    };
    if runs.is_empty() {
        let list = fonts.list(style.families, style.weight, Script::LATIN)?;
        let s = fonts.sized(fonts.first(list), style.size);
        (line.ascent, line.descent) = (s.ascent, s.descent);
    }
    let everywhere = |tag: &[u8; 4], on| Feature::new(Tag::new(tag), on, ..);
    let mut features = vec![];
    if style.tabular {
        features.push(everywhere(b"tnum", 1));
    }
    if style.track != 0.0 {
        features.extend([
            everywhere(b"liga", 0),
            everywhere(b"clig", 0),
            everywhere(b"dlig", 0),
        ]);
    }
    for run in runs {
        let base = fonts.first(run.list);
        let face = run.face.unwrap_or(base);
        let sized = fonts.sized(face, style.size);
        let mut inked = vec![];
        let missing = |fonts: &mut Fonts, c: char, cluster: usize| -> Result<Inked> {
            let b = HexBox::new(fonts, base, style.size, c)?;
            Ok(Inked {
                shape: Shape::Missing { face: base, c },
                advance: b.advance,
                dx: 0.0,
                dy: 0.0,
                cluster,
            })
        };
        if run.face.is_none() {
            for (i, c) in text[run.text.clone()]
                .char_indices()
                .filter(|&(_, c)| !unseen(c))
            {
                if c.is_whitespace() {
                    let id = sized
                        .font
                        .charmap()
                        .map_unicode(' ')
                        .map_or(0, |g| g.to_u32());
                    inked.push(Inked {
                        shape: Shape::Glyph { face, id },
                        advance: style.size * 0.25,
                        dx: 0.0,
                        dy: 0.0,
                        cluster: run.text.start + i,
                    });
                } else {
                    inked.push(missing(fonts, c, run.text.start + i)?);
                }
            }
            if run.level.is_rtl() {
                inked.reverse();
            }
        } else {
            let mut buffer = Buffer::new();
            for (i, c) in text[run.text.clone()].char_indices() {
                buffer.push(c as u32, (run.text.start + i) as u32);
            }
            buffer.set_pre_context(&text[..run.text.start]);
            buffer.set_post_context(&text[run.text.end..]);
            buffer.set_direction(if run.level.is_rtl() {
                Direction::RightToLeft
            } else {
                Direction::LeftToRight
            });
            buffer.set_script(Some(run.script));
            harfrust::shape(
                &ShaperFont::new(&sized.font),
                &mut buffer,
                ShapeOptions::new().features(&features),
            )
            .map_err(|_| Error("text that could not be shaped"))?;
            let k = style.size / sized.per_em;
            for (info, at) in buffer.glyph_infos().iter().zip(buffer.glyph_positions()) {
                let cluster = info.cluster as usize;
                let c = text[cluster..].chars().next().unwrap_or(' ');
                if info.glyph_id == 0 && !unseen(c) && !c.is_whitespace() {
                    inked.push(missing(fonts, c, cluster)?);
                    continue;
                }
                inked.push(Inked {
                    shape: Shape::Glyph {
                        face,
                        id: info.glyph_id,
                    },
                    advance: (at.x_advance as f32 * k * 1024.0).round() / 1024.0, // Pango's unit, so that widths add up as there
                    dx: at.x_offset as f32 * k,
                    dy: at.y_offset as f32 * k,
                    cluster,
                });
            }
        }
        (line.ascent, line.descent) = (
            line.ascent.max(sized.ascent),
            line.descent.max(sized.descent),
        );
        line.runs.push((run.level, inked));
    }
    if style.track != 0.0 {
        // Between letters, so not after the last one.
        let mut ends: Vec<&mut Inked> = vec![];
        for (_, glyphs) in &mut line.runs {
            for g in glyphs.chunk_by_mut(|a, b| a.cluster == b.cluster) {
                ends.extend(g.last_mut());
            }
        }
        ends.pop();
        ends.into_iter().for_each(|g| g.advance += style.track);
    }
    line.width = line.runs.iter().flat_map(|r| &r.1).map(|g| g.advance).sum();
    Ok(line)
}

/// Pango's cut: start at the end (or the middle) and take letters away on whichever side of the gap is nearer to it, until the rest fits.
fn cut(fonts: &mut Fonts, text: &str, whole: Shaped, style: &Style, room: f32) -> Result<Shaped> {
    let dots = shape(fonts, "…", style)?.width;
    let starts: Vec<usize> = text
        .grapheme_indices(true)
        .map(|(i, _)| i)
        .chain([text.len()])
        .collect();
    let mut x = vec![0.0f32; starts.len()]; // where each letter starts, were the line read left to right
    for g in whole.runs.iter().flat_map(|r| &r.1) {
        x[starts.partition_point(|&s| s <= g.cluster)] += g.advance;
    }
    for i in 1..x.len() {
        x[i] += x[i - 1];
    }
    let (n, total) = (starts.len() - 1, whole.width);
    let centre = if style.middle { total / 2.0 } else { total };
    let mut from = x[1..n].partition_point(|&end| end < centre);
    let mut to = from + 1;
    loop {
        let fits = total - (x[to] - x[from]) + dots <= room;
        if fits || from == 0 && to == n {
            let text = format!("{}…{}", &text[..starts[from]], &text[starts[to]..]);
            let mut line = shape(fonts, &text, style)?;
            // Letters that join can come out a little wider once their neighbour is gone.
            if line.width <= room + 0.01 || from == 0 && to == n {
                // What is left over goes after the dots, so the end of a branch name stands at the edge of its room.
                let spare = (room - line.width).max(0.0);
                if let Some(dots) = line
                    .runs
                    .iter_mut()
                    .flat_map(|r| &mut r.1)
                    .find(|g| g.cluster == starts[from])
                {
                    dots.advance += spare;
                    line.width += spare;
                }
                return Ok(line);
            }
        }
        if to == n || from > 0 && centre - x[from - 1] < x[to + 1] - centre {
            from -= 1;
        } else {
            to += 1;
        }
    }
}

pub fn line(fonts: &mut Fonts, text: &str, style: &Style) -> Result<Line> {
    if !(1.0..=512.0).contains(&style.size)
        || !style.track.is_finite()
        || style.width.is_some_and(|w| !w.is_finite())
    {
        return Err(Error("text of a size that cannot be drawn"));
    }
    let clean: String = text
        .chars()
        .take(CHARS_MAX)
        .map(|c| {
            if c.is_control() || matches!(c, '\u{2028}' | '\u{2029}') {
                ' '
            } else {
                c
            }
        })
        .collect();
    let mut shaped = shape(fonts, &clean, style)?;
    if let Some(room) = style
        .width
        .filter(|&w| shaped.width > w && !clean.is_empty())
    {
        shaped = cut(fonts, &clean, shaped, style, room)?;
    }
    let levels: Vec<Level> = shaped.runs.iter().map(|r| r.0).collect();
    // Words read from the right start at the right edge of the room they were given.
    let mut pen = style
        .width
        .filter(|_| shaped.rtl)
        .map_or(0.0, |room| (room - shaped.width).max(0.0));
    let mut glyphs = vec![];
    for i in ParagraphBidiInfo::reorder_visual(&levels) {
        for g in &shaped.runs[i].1 {
            glyphs.push(Placed {
                shape: g.shape,
                x: pen + g.dx,
                y: -g.dy.round() as i32,
            });
            pen += g.advance;
        }
    }
    Ok(Line {
        glyphs,
        size: style.size,
        width: shaped.width.ceil(),
        ascent: shaped.ascent,
        height: shaped.ascent + shaped.descent,
    })
}

/// Pango's box for a character no font has: two rows of its number in small digits.
pub struct HexBox {
    pub digits: Vec<char>,
    pub face: u32,
    pub size: f32,
    pub step: (f32, f32), // one digit, and the gap after it
    pub pad: f32,
    pub box_w: f32,
    pub box_h: f32,
    pub below: f32,
    pub advance: f32,
}

impl HexBox {
    pub fn new(fonts: &mut Fonts, base: u32, size: f32, c: char) -> Result<Self> {
        let digits: Vec<char> = if c as u32 > 0xFFFF {
            format!("{:06X}", c as u32)
        } else {
            format!("{:04X}", c as u32)
        }
        .chars()
        .collect();
        let list = fonts.list("monospace", 400, Script::LATIN)?;
        let (face, small) = (fonts.first(list), (size / 2.2).round().max(1.0));
        let (mono, full) = (fonts.sized(face, small), fonts.sized(base, size));
        let (ascent, tall) = (full.ascent, full.ascent + full.descent);
        let zero = mono.font.charmap().map_unicode('0').unwrap_or_default();
        let wide = (mono.font.glyph_metrics().h_advance_exact(zero).to_f64() as f32 * small
            / mono.per_em)
            .ceil();
        let high = (mono
            .font
            .metrics()
            .cap_height
            .map_or(0.7 * mono.per_em, |h| h.to_f64() as f32)
            * small
            / mono.per_em)
            .ceil();
        let pad = (tall / 43.0).round().max(1.0);
        let box_h = 3.0 * pad + 2.0 * (pad + high);
        let below = if box_h <= ascent {
            2.0 * pad
        } else if box_h <= tall - 2.0 * pad {
            2.0 * pad + ((tall - box_h) / 2.0).round()
        } else {
            (full.descent * box_h / tall).round()
        };
        let across = (digits.len() / 2) as f32 * (wide + pad);
        Ok(Self {
            digits,
            face,
            size: small,
            step: (wide + pad, high + pad),
            pad,
            box_w: 3.0 * pad + across,
            box_h,
            below,
            advance: 5.0 * pad + across,
        })
    }
}
