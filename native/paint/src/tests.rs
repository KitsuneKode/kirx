//! Through the C interface, as Python uses it.
use super::*;
use crate::text::Shape;
use std::{
    ptr::{null, null_mut},
    time::{Duration, Instant},
};

const FAMILY: &str = "SF Pro Text, Inter, Cantarell, sans-serif";
const WHITE: [f32; 7] = [1.0, 1.0, 1.0, 1.0, 0.0, 0.0, 0.0];
/// Not in any Unicode version, so in no font.
const NOBODYS: char = '\u{378}';

/// These tests share the library's one state and its one reason, as kitty's threads do; a reason is only read right after its call.
static ONE_AT_A_TIME: Mutex<()> = Mutex::new(());

fn why() -> String {
    let mut out = [0u8; 400];
    let n = unsafe { kp_error(out.as_mut_ptr(), out.len()) };
    String::from_utf8_lossy(&out[..n]).into_owned()
}

struct Picture(*mut Canvas, usize, usize);
impl Picture {
    fn new(w: u32, h: u32) -> Self {
        let c = kp_canvas(w, h, 0);
        assert!(!c.is_null(), "{}", why());
        Self(c, w as usize, h as usize)
    }
    fn alpha(&self, x: usize, y: usize) -> u8 {
        unsafe { *kp_pixels(self.0).add((y * self.1 + x) * 4 + 3) }
    }
    fn inked(&self) -> usize {
        (0..self.2)
            .flat_map(|y| (0..self.1).map(move |x| (x, y)))
            .filter(|&(x, y)| self.alpha(x, y) > 0)
            .count()
    }
    fn fill(&self, path: &[f32], width: f32, clip: &[f32]) -> bool {
        unsafe {
            kp_fill(
                self.0,
                path.as_ptr(),
                path.len(),
                WHITE.as_ptr(),
                width,
                0,
                clip.as_ptr(),
                clip.len(),
            ) == 1
        }
    }
    fn text(&self, l: &Text, x: f32, y: f32, clip: &[f32]) -> bool {
        unsafe { kp_text(self.0, l.0, x, y, WHITE.as_ptr(), clip.as_ptr(), clip.len()) == 1 }
    }
}
impl Drop for Picture {
    fn drop(&mut self) {
        unsafe { kp_canvas_free(self.0) }
    }
}

struct Text(*mut Line, f32, f32);
impl Text {
    /// `style`: size, weight, width, middle, tabular, plain.
    fn set(text: &str, style: [f32; 6]) -> Option<Self> {
        let mut size = [0.0f32; 2];
        let l = unsafe {
            kp_line(
                text.as_ptr(),
                text.len(),
                FAMILY.as_ptr(),
                FAMILY.len(),
                style.as_ptr(),
                size.as_mut_ptr(),
            )
        };
        (!l.is_null()).then_some(Self(l, size[0], size[1]))
    }
    fn plain(text: &str) -> Self {
        Self::set(text, [13.0, 400.0, -1.0, 0.0, 0.0, 0.0]).unwrap_or_else(|| panic!("{}", why()))
    }
    fn glyphs(&self) -> &[text::Placed] {
        unsafe { &(*self.0).glyphs }
    }
}
impl Drop for Text {
    fn drop(&mut self) {
        unsafe { kp_line_free(self.0) }
    }
}

#[test]
fn a_panic_stays_here_and_what_was_set_before_it_still_draws() {
    let _one = locked(&ONE_AT_A_TIME);
    let before = Text::plain("Review");
    assert_eq!(guard(7, |_| -> Result<i32> { panic!("on purpose") }), 7);
    assert!(why().contains("on purpose"), "{}", why());
    let p = Picture::new(80, 20);
    assert!(p.text(&before, 1.0, 1.0, &[]), "{}", why());
    assert!(p.inked() > 50);
    let nested = std::thread::spawn(|| guard(3, |_| -> Result<i32> { panic!("in a worker") }));
    assert_eq!(nested.join().unwrap(), 3);
    assert!(!Text::plain("after").0.is_null());
}

#[test]
fn sizes_that_cannot_be_drawn_are_refused() {
    let _one = locked(&ONE_AT_A_TIME);
    for (w, h) in [(0, 5), (5, 0), (10_001, 1), (1, u32::MAX), (10_000, 10_000)] {
        assert!(kp_canvas(w, h, 0).is_null(), "{w} x {h}");
    }
    for size in [0.0, -1.0, 1e9, f32::NAN, f32::INFINITY] {
        assert!(Text::set("a", [size, 400.0, -1.0, 0.0, 0.0, 0.0]).is_none());
    }
    assert!(Text::set("a", [13.0, 400.0, f32::INFINITY, 0.0, 0.0, 0.0]).is_none());
}

#[test]
fn arguments_that_are_not_there_are_refused() {
    let _one = locked(&ONE_AT_A_TIME);
    let p = Picture::new(8, 8);
    unsafe {
        assert_eq!(
            kp_fill(null_mut(), null(), 0, WHITE.as_ptr(), -1.0, 0, null(), 0),
            0
        );
        assert_eq!(
            kp_fill(p.0, null(), 9, WHITE.as_ptr(), -1.0, 0, null(), 0),
            0
        );
        assert_eq!(kp_fill(p.0, null(), 0, null(), -1.0, 0, null(), 0), 0);
        assert_eq!(kp_image(p.0, p.0, 0, 0, 1.0, null(), 0), 0);
        assert_eq!(
            kp_text(p.0, null_mut(), 0.0, 0.0, WHITE.as_ptr(), null(), 0),
            0
        );
        assert_eq!(kp_ungroup(p.0, 1.0, null(), 0), 0);
        assert!(kp_mark(b"not a picture".as_ptr(), 13).is_null());
        assert!(kp_mark(null(), 13).is_null());
        let bad = [0xFFu8, 0xFE];
        assert!(kp_line(
            bad.as_ptr(),
            2,
            FAMILY.as_ptr(),
            5,
            [13.0f32; 6].as_ptr(),
            [0.0f32; 2].as_mut_ptr()
        )
        .is_null());
        kp_canvas_free(null_mut());
        kp_line_free(null_mut());
        kp_mark_free(null_mut());
        assert_eq!(kp_error(null_mut(), 9), 0);
    }
    for path in [
        &[9.0f32, 1.0, 1.0][..],
        &[0.0, 1.0],
        &[0.0, f32::NAN, 1.0, 1.0, 5.0, 5.0],
        &[0.0, 0.0, 0.0, 1.0, 1e30, 0.0],
        &[3.0, 1.0, 1.0, -4.0, 0.0, 1.0],
    ] {
        p.fill(path, 1.0, &[]);
        p.fill(path, -1.0, &[1.0, 1.0, 5.0, 5.0]);
    }
    assert!(!p.fill(&[0.0, 1.0], -1.0, &[]));
    assert!(!p.fill(&[], -1.0, &[1.0]));
}

#[test]
fn a_rounded_box_has_four_equal_corners() {
    let _one = locked(&ONE_AT_A_TIME);
    use std::f32::consts::{FRAC_PI_2 as Q, PI};
    let (p, r) = (Picture::new(40, 30), 7.3);
    let (x0, y0, x1, y1) = (3.0, 3.0, 37.0, 27.0);
    assert!(p.fill(
        &[
            0.0,
            x1 - r,
            y0,
            3.0,
            x1 - r,
            y0 + r,
            r,
            -Q,
            0.0,
            3.0,
            x1 - r,
            y1 - r,
            r,
            0.0,
            Q,
            3.0,
            x0 + r,
            y1 - r,
            r,
            Q,
            PI,
            3.0,
            x0 + r,
            y0 + r,
            r,
            PI,
            3.0 * Q,
            2.0
        ],
        -1.0,
        &[]
    ));
    for y in 0..15 {
        for x in 0..20 {
            let a = i32::from(p.alpha(x, y));
            for b in [(39 - x, y), (x, 29 - y), (39 - x, 29 - y)] {
                assert!(
                    (a - i32::from(p.alpha(b.0, b.1))).abs() <= 4, // flattened curves, 1.5 %
                    "({x}, {y}) is {a}, {b:?} is {}",
                    p.alpha(b.0, b.1)
                );
            }
        }
    }
    assert_eq!((p.alpha(3, 3), p.alpha(20, 15)), (0, 255));
}

#[test]
fn drawing_stays_inside_the_clip() {
    let _one = locked(&ONE_AT_A_TIME);
    let (p, l) = (Picture::new(60, 30), Text::plain("█████████ ÅÇ"));
    let clip = [10.0, 8.0, 40.0, 14.0];
    assert!(p.text(&l, 2.3, 2.0, &clip));
    assert!(p.fill(&[], -1.0, &[50.0, 20.0, 1e5, 22.0]));
    for y in 0..30 {
        for x in 0..60 {
            let inside =
                (10..40).contains(&x) && (8..14).contains(&y) || x >= 50 && (20..22).contains(&y);
            assert!(inside || p.alpha(x, y) == 0, "({x}, {y})");
        }
    }
    assert!(p.inked() > 100);
}

#[test]
fn a_character_no_font_has_is_a_box() {
    let _one = locked(&ONE_AT_A_TIME);
    let l = Text::plain(&format!("a{NOBODYS}b"));
    assert_eq!(l.glyphs().len(), 3);
    assert!(matches!(l.glyphs()[1].shape, Shape::Missing { .. }));
    let (one, p) = (Text::plain(&NOBODYS.to_string()), Picture::new(40, 30));
    assert!(one.1 > 8.0 && p.text(&one, 2.0, 2.0, &[]));
    // A frame: some row of it is one unbroken line.
    let line = (0..30).any(|y| (0..40).filter(|&x| p.alpha(x, y) > 200).count() >= 8);
    assert!(line && p.inked() > 40);
    for hidden in ["\u{200B}", "\u{FE0F}", "\u{2066}"] {
        let p = Picture::new(40, 30);
        assert!(p.text(&Text::plain(hidden), 2.0, 2.0, &[]));
        assert_eq!(p.inked(), 0, "{hidden:?} shows nothing");
    }
}

#[test]
fn a_box_takes_no_room_from_the_words_beside_it() {
    let _one = locked(&ONE_AT_A_TIME);
    let end = |text: &str| {
        Text::set(text, [13.0, 400.0, -1.0, 0.0, 0.0, 0.0])
            .unwrap()
            .1
    };
    let l = Text::plain(&format!("{NOBODYS} x"));
    let boxed = l.glyphs()[1].x; // where the space starts
    assert_eq!(boxed.fract(), 0.0, "a box is whole pixels wide");
    let (gap, plain) = (l.glyphs()[2].x - boxed, Text::plain("x x"));
    let own = plain.glyphs()[2].x - plain.glyphs()[1].x;
    assert!(
        (gap - own).abs() < 0.01,
        "the font's own space: {gap} {own}"
    );
    // Six digits are wider than four, and a box stands no higher or lower than the line around it asks for.
    assert!(end("\u{EFFFF}") > end(&NOBODYS.to_string()));
    for size in [1.0, 5.0, 13.0, 40.0, 200.0] {
        let p = Picture::new(300, 300);
        let one = Text::set("\u{EFFFF}", [size, 400.0, -1.0, 0.0, 0.0, 0.0]).unwrap();
        assert!(p.text(&one, 1.0, 1.0, &[]) && p.inked() > 0, "{size}");
    }
}

#[test]
fn every_script_of_a_line_stands_on_one_baseline() {
    let _one = locked(&ONE_AT_A_TIME);
    for text in ["3   青空の下", "a 青空の下", "日本語 v2", "3 안녕 v2"] {
        let l = Text::plain(text);
        assert!(l.glyphs().iter().all(|g| g.y == 0), "{text}");
    }
}

#[test]
fn a_bracket_closes_in_the_font_it_opened_in() {
    let _one = locked(&ONE_AT_A_TIME);
    let l = Text::plain("שלום (v2)");
    let brackets: Vec<u32> = [0, 3]
        .map(|i| match l.glyphs()[i].shape {
            Shape::Glyph { face, .. } | Shape::Missing { face, .. } => face,
        })
        .to_vec();
    assert_eq!(brackets[0], brackets[1]);
}

#[test]
fn text_is_cut_to_its_room() {
    let _one = locked(&ONE_AT_A_TIME);
    let long = "feature/sidebar-rows-keep-their-width";
    for middle in [0.0, 1.0] {
        for room in [1.0, 20.0, 60.0, 90.5, 130.0] {
            let l = Text::set(long, [13.0, 400.0, room, middle, 0.0, 0.0]).unwrap();
            assert!(l.1 <= room.ceil().max(20.0), "{room}: {}", l.1);
        }
    }
    let plain = Text::plain(long);
    let roomy = Text::set(long, [13.0, 400.0, plain.1, 0.0, 0.0, 0.0]).unwrap();
    assert_eq!(roomy.glyphs().len(), plain.glyphs().len());
    assert_eq!(Text::plain("").1, 0.0);
    assert!(
        Text::plain("").2 > 10.0,
        "an empty line is as high as a full one"
    );
}

#[test]
fn figures_line_up() {
    let _one = locked(&ONE_AT_A_TIME);
    let width = |t: &str| Text::set(t, [13.0, 500.0, -1.0, 0.0, 1.0, 0.0]).unwrap().1;
    assert_eq!(width("1111"), width("0000"));
}

#[test]
fn a_command_is_drawn_sign_by_sign_or_not_at_all() {
    let _one = locked(&ONE_AT_A_TIME);
    let plain = |t: &str| Text::set(t, [13.0, 400.0, -1.0, 0.0, 0.0, 1.0]);
    let shapes = |t: &str| -> Vec<text::Shape> {
        plain(t).unwrap().glyphs().iter().map(|g| g.shape).collect()
    };
    for joined in ["->", "!=", "==", "fi", "www", "--", "&&"] {
        let alone: Vec<_> = joined
            .chars()
            .flat_map(|c| shapes(&c.to_string()))
            .collect();
        assert!(shapes(joined) == alone, "{joined} is drawn as another sign");
    }
    for hidden in ["rm\u{7} x", "a\nb", "a\tb"] {
        assert!(
            plain(hidden).is_none()
                && Text::set(hidden, [13.0, 400.0, -1.0, 0.0, 0.0, 0.0]).is_some()
        );
    }
    assert!(plain(&"a".repeat(2048)).is_some());
    assert!(plain(&"a".repeat(2049)).is_none(), "the end was left out");
}

#[test]
fn oversized_paths_are_refused_before_clipping() {
    let _one = locked(&ONE_AT_A_TIME);
    let p = Picture::new(10, 10);
    assert!(!p.fill(&[0., -10000., 0., 1., 10000., 5.], -1., &[]));
    assert!(!p.fill(&[0., 0., -10000., 1., 5., 10000.], -1., &[]));
    assert!(!p.fill(&[0., 0., 0., 1., 5., 5.], 2001., &[]));
}

#[test]
fn a_mark_fills_its_box() {
    let _one = locked(&ONE_AT_A_TIME);
    let svg = br#"<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 10 10"><path d="M0 0h10v5H0z"/></svg>"#;
    assert!(
        unsafe { kp_mark(svg.as_ptr(), svg.len()) }.is_null(),
        "unknown valid SVG"
    );
    let svg = include_bytes!("../../../assets/icons/claude.svg");
    let m = unsafe { kp_mark(svg.as_ptr(), svg.len()) };
    assert!(!m.is_null(), "{}", why());
    let (mut out, frame) = ([9u8; 64], [0.0f32, 0.0, 8.0, 8.0]);
    unsafe {
        assert_eq!(kp_mark_cover(m, frame.as_ptr(), 8, out.as_mut_ptr()), 1);
        assert_eq!(kp_mark_cover(m, frame.as_ptr(), 0, out.as_mut_ptr()), 0);
        assert_eq!(kp_mark_cover(m, frame.as_ptr(), 8, null_mut()), 0);
        kp_mark_free(m);
    }
    assert!(out[0] < 10 && out[36] > 200);
}

/// Titles come from programs and web pages. Any text, size and place must come back drawn or refused, soon, and never crash.
fn fuzz(count: u32) -> Duration {
    const POOLS: &[(u32, u32)] = &[
        (0x20, 0x7E),
        (0, 0x1F),
        (0x80, 0x24F),
        (0x300, 0x36F),
        (0x590, 0x6FF),
        (0x900, 0x97F),
        (0xE00, 0xE7F),
        (0x1100, 0x11FF),
        (0x200B, 0x206F),
        (0x2190, 0x27BF),
        (0x3040, 0x30FF),
        (0x4E00, 0x9FFF),
        (0xAC00, 0xD7A3),
        (0xE000, 0xF8FF),
        (0xFE00, 0xFE0F),
        (0x1F1E6, 0x1F1FF),
        (0x1F300, 0x1FAFF),
        (0xE0000, 0xE01EF),
        (0, 0x10FFFF),
    ];
    let mut seed = 0x1357_9BDF_u32;
    let mut next = move |n: u32| {
        seed ^= seed << 13;
        seed ^= seed >> 17;
        seed ^= seed << 5;
        seed % n
    };
    let mut worst = Duration::ZERO;
    let p = Picture::new(300, 40);
    for _ in 0..count {
        let (a, b) = (next(19) as usize, next(19) as usize);
        let most = if next(50) == 0 { 4000 } else { 60 };
        let text: String = (0..next(most))
            .filter_map(|_| {
                let (from, to) = POOLS[if next(4) == 0 { a } else { b }];
                char::from_u32(from + next(to - from + 1))
            })
            .collect();
        let size = [8.0, 11.5, 13.0, 17.3, 26.0][next(5) as usize];
        let room = if next(2) == 0 { -1.0 } else { next(300) as f32 };
        let style = [
            size,
            [400.0, 500.0, 600.0][next(3) as usize],
            room,
            next(2) as f32,
            next(2) as f32,
            f32::from(u8::from(
                most == 60 && !text.contains(char::is_control) && next(2) == 1,
            )),
        ];
        let (x, y) = (next(400) as f32 - 50.3, next(60) as f32 - 10.0);
        let clip = [5.0, 2.0, 5.0 + next(300) as f32, 38.0];
        let began = Instant::now();
        let l = Text::set(&text, style).unwrap_or_else(|| panic!("{}: {text:?} {style:?}", why()));
        assert!(l.1.is_finite() && l.1 >= 0.0 && l.2 > 0.0);
        assert!(
            p.text(&l, x, y, &clip),
            "{}: {text:?} {style:?} {x} {y}",
            why()
        );
        worst = worst.max(began.elapsed());
    }
    for (x, y) in (0..40).flat_map(|y| [0usize, 4].map(|x| (x, y))) {
        assert_eq!(p.alpha(x, y), 0, "ink outside the clip");
    }
    worst
}

#[test]
fn any_title_is_drawn() {
    let _one = locked(&ONE_AT_A_TIME);
    fuzz(150); // a number, not a time: how many a slow machine draws in a second says nothing about them
}

#[test]
#[ignore = "20,000 random titles: about 12 seconds in a release build"]
fn fuzz_titles() {
    let _one = locked(&ONE_AT_A_TIME);
    eprintln!("the slowest in {:?}", fuzz(20_000));
}
