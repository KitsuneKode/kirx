//! Which font draws which character: fontconfig's answer, the one Pango goes by, so a name looks the same with either painter.
//! The library is the one kitty itself has already loaded; nothing is linked or bundled.
use crate::{glyph::Glyph, Error, Result};
use harfrust::Script;
use skrifa::{Font, HintOptions, RasterTarget, ScalerFont, Tag};
use std::{
    collections::HashMap,
    ffi::{c_char, c_double, c_int, c_void, CStr, CString},
    fs::File,
    ptr::null_mut,
    sync::{Arc, OnceLock},
};

const LISTS_MAX: usize = 64;
const CHARS_MAX: usize = 8192;
const SIZED_MAX: usize = 256;

type Pattern = *mut c_void;
type Conf = *mut c_void;
#[repr(C)]
struct FontSet {
    n: c_int,
    room: c_int,
    fonts: *mut Pattern,
}

macro_rules! library {
    ($($field:ident = $name:literal : fn($($arg:ty),*) $(-> $out:ty)?;)*) => {
        struct Fc { $($field: unsafe extern "C" fn($($arg),*) $(-> $out)?,)* }
        impl Fc {
            fn open() -> Result<Self> {
                // SAFETY: the names and signatures are fontconfig's (fontconfig.h, stable since 2.11); each symbol is checked before use.
                unsafe {
                    let so = libc::dlopen(c"libfontconfig.so.1".as_ptr(), libc::RTLD_LAZY | libc::RTLD_LOCAL);
                    if so.is_null() {
                        return Err(Error("libfontconfig.so.1 is not there, so no font can be found"));
                    }
                    Ok(Self { $($field: {
                        let f = libc::dlsym(so, concat!($name, "\0").as_ptr().cast());
                        if f.is_null() {
                            return Err(Error(concat!("fontconfig has no ", $name)));
                        }
                        std::mem::transmute::<*mut c_void, unsafe extern "C" fn($($arg),*) $(-> $out)?>(f)
                    },)* })
                }
            }
        }
    };
}
library! {
    create = "FcPatternCreate": fn() -> Pattern;
    destroy = "FcPatternDestroy": fn(Pattern);
    add_int = "FcPatternAddInteger": fn(Pattern, *const c_char, c_int) -> c_int;
    add_double = "FcPatternAddDouble": fn(Pattern, *const c_char, c_double) -> c_int;
    add_bool = "FcPatternAddBool": fn(Pattern, *const c_char, c_int) -> c_int;
    add_str = "FcPatternAddString": fn(Pattern, *const c_char, *const c_char) -> c_int;
    get_int = "FcPatternGetInteger": fn(Pattern, *const c_char, c_int, *mut c_int) -> c_int;
    get_bool = "FcPatternGetBool": fn(Pattern, *const c_char, c_int, *mut c_int) -> c_int;
    get_str = "FcPatternGetString": fn(Pattern, *const c_char, c_int, *mut *const c_char) -> c_int;
    get_chars = "FcPatternGetCharSet": fn(Pattern, *const c_char, c_int, *mut *mut c_void) -> c_int;
    has_char = "FcCharSetHasChar": fn(*mut c_void, u32) -> c_int;
    substitute = "FcConfigSubstitute": fn(Conf, Pattern, c_int) -> c_int;
    defaults = "FcDefaultSubstitute": fn(Pattern);
    best = "FcFontMatch": fn(Conf, Pattern, *mut c_int) -> Pattern;
    sort = "FcFontSort": fn(Conf, Pattern, c_int, *mut c_void, *mut c_int) -> *mut FontSet;
    prepare = "FcFontRenderPrepare": fn(Conf, Pattern, Pattern) -> Pattern;
}

/// A font file at one place in its design space, and how fontconfig wants it drawn.
struct Face {
    font: Font,
    axes: Vec<(Tag, f32)>,
    named: u32,
    hint: bool,
}

/// A face at one size.
pub struct Sized {
    pub font: Font,
    pub scaler: ScalerFont,
    pub size: f32,
    pub per_em: f32,
    pub ascent: f32,
    pub descent: f32,
    pub digits: OnceLock<Digits>,
}

/// The sixteen digits for the boxes of missing letters, and how wide and high the largest is. Kept: a title can be nothing but boxes.
pub struct Digits {
    pub most: (i32, i32),
    pub each: Vec<Option<Glyph>>,
}

/// The fonts for one family list, weight and language, best first. The rest are only sorted when the first lacks a character.
struct List {
    query: Pattern,
    first: u32,
    rest: Option<*mut FontSet>,
    opened: HashMap<usize, Option<u32>>,
    chars: HashMap<char, Option<u32>>,
}

#[derive(Clone, PartialEq, Eq, Hash)]
struct Wanted {
    families: String,
    weight: i32,
    lang: &'static str,
    tiny: bool,
}

pub struct Fonts {
    fc: Fc,
    lists: Vec<List>,
    wanted: HashMap<Wanted, usize>,
    faces: Vec<Face>,
    files: HashMap<(CString, i32, CString, bool), u32>,
    sized: HashMap<(u32, u32), Arc<Sized>>,
}
// SAFETY: the raw pointers are fontconfig's own objects, which any thread may read; they are only reached through the one lock in lib.rs.
unsafe impl Send for Fonts {}

/// The language fontconfig is asked for, where a script decides it. Pango does the same.
pub fn language(script: Script) -> &'static str {
    match script {
        Script::HIRAGANA | Script::KATAKANA => "ja",
        Script::HANGUL => "ko",
        Script::ARABIC => "ar",
        Script::HEBREW => "he",
        Script::DEVANAGARI => "hi",
        Script::THAI => "th",
        _ => "",
    }
}

/// Characters that shape their neighbours and show nothing themselves: no font needs to have them.
pub fn unseen(c: char) -> bool {
    // Unicode's Default_Ignorable_Code_Point.
    matches!(c as u32, 0xAD | 0x34F | 0x61C | 0x115F..=0x1160 | 0x17B4..=0x17B5 | 0x180B..=0x180F | 0x200B..=0x200F | 0x202A..=0x202E | 0x2060..=0x206F
        | 0x3164 | 0xFE00..=0xFE0F | 0xFEFF | 0xFFA0 | 0xFFF0..=0xFFF8 | 0x1BCA0..=0x1BCA3 | 0x1D173..=0x1D17A | 0xE0000..=0xE0FFF)
}

impl Fonts {
    pub fn open() -> Result<Self> {
        Ok(Self {
            fc: Fc::open()?,
            lists: vec![],
            wanted: HashMap::new(),
            faces: vec![],
            files: HashMap::new(),
            sized: HashMap::new(),
        })
    }

    /// The list for `families` (names with commas between) at a CSS weight.
    pub fn list(&mut self, families: &str, weight: u16, script: Script) -> Result<usize> {
        self.asked(families, weight, language(script), false)
    }

    /// The font for the digits in the box of a missing letter. Fontconfig is asked at one size for all titles, but its rules for letters under
    /// 8 pixels are about these digits: DejaVu's turns hinting off, and the box is a pixel higher.
    pub fn digits(&mut self, weight: u16, size: f32) -> Result<u32> {
        let list = self.asked("monospace", weight, "", size < 8.0)?;
        Ok(self.first(list))
    }

    fn asked(
        &mut self,
        families: &str,
        weight: u16,
        lang: &'static str,
        tiny: bool,
    ) -> Result<usize> {
        let weight = match weight {
            ..=450 => 80, // fontconfig's own scale: regular, medium, demibold, bold
            451..=550 => 100,
            551..=650 => 180,
            _ => 200,
        };
        let key = Wanted {
            families: families.into(),
            weight,
            lang,
            tiny,
        };
        if let Some(&at) = self.wanted.get(&key) {
            return Ok(at);
        }
        if self.lists.len() >= LISTS_MAX {
            return Err(Error("more kinds of text than kirX has"));
        }
        let fc = &self.fc;
        // SAFETY: every string outlives its call (fontconfig copies them), and `query` is destroyed on the one path that drops it.
        let (query, font) = unsafe {
            let query = (fc.create)();
            if query.is_null() {
                return Err(Error("fontconfig is out of memory"));
            }
            for name in families.split(',').map(str::trim).filter(|n| !n.is_empty()) {
                let name =
                    CString::new(name).map_err(|_| Error("a font name with a zero in it"))?;
                (fc.add_str)(query, c"family".as_ptr(), name.as_ptr());
            }
            if !key.lang.is_empty() {
                let lang = CString::new(key.lang).expect("ours");
                (fc.add_str)(query, c"lang".as_ptr(), lang.as_ptr());
            }
            (fc.add_int)(query, c"weight".as_ptr(), weight);
            (fc.add_int)(query, c"slant".as_ptr(), 0);
            (fc.add_double)(query, c"pixelsize".as_ptr(), if tiny { 6.0 } else { 13.0 });
            (fc.add_bool)(query, c"variable".as_ptr(), 2); // either kind will do
            (fc.substitute)(null_mut(), query, 0);
            (fc.defaults)(query);
            let mut result = 0;
            (query, (fc.best)(null_mut(), query, &mut result))
        };
        let first = if font.is_null() {
            None
        } else {
            self.open_face(font)
        };
        // SAFETY: both patterns are ours and not used after this.
        unsafe {
            if !font.is_null() {
                (self.fc.destroy)(font);
            }
            if first.is_none() {
                (self.fc.destroy)(query);
            }
        }
        let first = first.ok_or(Error("fontconfig knows no usable font"))?;
        self.lists.push(List {
            query,
            first,
            rest: None,
            opened: HashMap::new(),
            chars: HashMap::new(),
        });
        self.wanted.insert(key, self.lists.len() - 1);
        Ok(self.lists.len() - 1)
    }

    /// The face a prepared pattern names, loaded once. None: a format nothing here can draw, or a file that does not open.
    fn open_face(&mut self, p: Pattern) -> Option<u32> {
        // SAFETY: `p` is a live pattern; its strings live as long as it does and are copied here.
        let (file, index, axes, hint) = unsafe {
            let text = |key: &CStr| {
                let mut s = std::ptr::null();
                ((self.fc.get_str)(p, key.as_ptr(), 0, &mut s) == 0 && !s.is_null())
                    .then(|| CStr::from_ptr(s).to_owned())
            };
            let number = |key: &CStr, otherwise| {
                let mut n = 0;
                if (self.fc.get_int)(p, key.as_ptr(), 0, &mut n) == 0 {
                    n
                } else {
                    otherwise
                }
            };
            let format = text(c"fontformat");
            if format.is_some_and(|f| f.as_c_str() != c"TrueType" && f.as_c_str() != c"CFF") {
                return None;
            }
            let mut hinting = 1;
            (self.fc.get_bool)(p, c"hinting".as_ptr(), 0, &mut hinting);
            (
                text(c"file")?,
                number(c"index", 0),
                text(c"fontvariations").unwrap_or_default(),
                hinting != 0 && number(c"hintstyle", 1) != 0,
            )
        };
        let key = (file, index, axes, hint);
        if let Some(&at) = self.files.get(&key) {
            return Some(at);
        }
        let (file, index, axes, hint) = &key;
        let file = File::open(std::path::Path::new(std::ffi::OsStr::new(
            file.to_str().ok()?,
        )))
        .ok()?;
        // SAFETY: mapped read-only, as FreeType maps the same files for kitty. Package managers replace a font by renaming a new file over it.
        let data = unsafe { memmap2::Mmap::map(&file) }.ok()?;
        let shared: Arc<dyn AsRef<[u8]> + Send + Sync> = Arc::new(data);
        let font = Font::new(shared, *index as u32 & 0xFFFF)?;
        let mut axes: Vec<_> = axes
            .to_str()
            .ok()?
            .split(',')
            .filter_map(|part| {
                let (tag, value) = part.trim().split_once('=')?;
                Some((Tag::new_checked(tag.as_bytes()).ok()?, value.parse().ok()?))
            })
            .collect();
        // Fontconfig answers with a named style, and no axes, when the size it is asked for is past the end of this one.
        let small = Tag::new(b"opsz");
        if !axes.iter().any(|a: &(Tag, f32)| a.0 == small)
            && font.axes().iter().any(|a| a.tag() == small)
        {
            axes.push((small, 0.0));
        }
        let named = match *index as u32 >> 16 {
            0x7FFF => 0, // "the whole variable font", not one of its named styles
            n => n,
        };
        self.faces.push(Face {
            font,
            axes,
            named,
            hint: *hint,
        });
        let at = self.faces.len() as u32 - 1;
        self.files.insert(key, at);
        Some(at)
    }

    pub fn first(&self, list: usize) -> u32 {
        self.lists[list].first
    }

    pub fn has(&self, face: u32, c: char) -> bool {
        self.faces[face as usize]
            .font
            .charmap()
            .map_unicode(c)
            .is_some_and(|g| g.to_u32() != 0)
    }

    /// The best face of the list that has `c`. None: no installed font does.
    pub fn face_for(&mut self, list: usize, c: char) -> Option<u32> {
        let l = &self.lists[list];
        if let Some(&known) = l.chars.get(&c) {
            return known;
        }
        let first = l.first;
        let found = if self.has(first, c) {
            Some(first)
        } else {
            self.search(list, c)
        };
        let chars = &mut self.lists[list].chars;
        if chars.len() >= CHARS_MAX {
            chars.clear();
        }
        chars.insert(c, found);
        found
    }

    fn search(&mut self, list: usize, c: char) -> Option<u32> {
        let query = self.lists[list].query;
        // SAFETY: `query` and the set live as long as this list does, which is never dropped.
        unsafe {
            let set = match self.lists[list].rest {
                Some(set) => set,
                None => {
                    let mut result = 0;
                    let set = (self.fc.sort)(null_mut(), query, 1, null_mut(), &mut result);
                    self.lists[list].rest = Some(set);
                    set
                }
            };
            if set.is_null() {
                return None;
            }
            for i in 0..(*set).n.max(0) as usize {
                let font = *(*set).fonts.add(i);
                let mut chars = null_mut();
                if (self.fc.get_chars)(font, c"charset".as_ptr(), 0, &mut chars) != 0
                    || (self.fc.has_char)(chars, c as u32) == 0
                {
                    continue;
                }
                let at = match self.lists[list].opened.get(&i) {
                    Some(&at) => at,
                    None => {
                        let ready = (self.fc.prepare)(null_mut(), query, font);
                        let at = if ready.is_null() {
                            None
                        } else {
                            self.open_face(ready)
                        };
                        if !ready.is_null() {
                            (self.fc.destroy)(ready);
                        }
                        self.lists[list].opened.insert(i, at);
                        at
                    }
                };
                // The list of characters and the font's own table can differ; the table draws.
                if at.is_some_and(|at| self.has(at, c)) {
                    return at;
                }
            }
        }
        None
    }

    pub fn sized(&mut self, face: u32, size: f32) -> Arc<Sized> {
        let key = (face, size.to_bits());
        if let Some(s) = self.sized.get(&key) {
            return s.clone();
        }
        if self.sized.len() >= SIZED_MAX {
            self.sized.clear();
        }
        let f = &self.faces[face as usize];
        // Fontconfig was asked at one size for all of them; a font that is drawn differently when small gets its own, in points.
        let axes = f.axes.iter().map(|&(tag, v)| {
            (
                tag,
                if tag == Tag::new(b"opsz") {
                    size * 0.75
                } else {
                    v
                },
            )
        });
        let build = f.font.instance_builder();
        let font = if f.named > 0 {
            build.named_instance_with_overrides(f.named - 1, axes)
        } else {
            build.variations(axes)
        }
        .build();
        // FreeType's "light": only up and down, so letters stay evenly spaced. A PostScript font's own hints are the better ones.
        let options = || {
            let engine = if matches!(
                font.outline_glyphs().source(),
                Some(skrifa::OutlineSource::Glyf)
            ) {
                HintOptions::auto()
            } else {
                HintOptions::interpreter()
            };
            engine
                .with_target(RasterTarget::Light)
                .with_preserve_linear_metrics(true)
        };
        let mut scaler = if f.hint {
            ScalerFont::hinted(font.clone(), size, options())
        } else {
            ScalerFont::force_unhinted(font.clone(), Some(size))
        };
        if scaler.hinting_error().is_some() {
            scaler = ScalerFont::force_unhinted(font.clone(), Some(size));
        }
        let (ascent, descent) = scaler
            .metrics()
            .h_line()
            .map_or((size, size * 0.25), |l| (l.ascender, -l.descender));
        let whole = |v: f32| (v - 0.01).ceil(); // FreeType's: room for the whole letter
        let per_em = f32::from(font.units_per_em().max(1));
        let s = Arc::new(Sized {
            font,
            scaler,
            size,
            per_em,
            ascent: whole(ascent),
            descent: whole(descent),
            digits: OnceLock::new(),
        });
        self.sized.insert(key, s.clone());
        s
    }
}
