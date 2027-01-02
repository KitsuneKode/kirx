//! The marks: SVG files fitted into a box the way librsvg fits them, in their own colours or as coverage for one.
use crate::{
    canvas::{pixels, Cover, Place},
    Error, Result,
};
use resvg::{
    tiny_skia::{IntSize, Pixmap, Transform},
    usvg::{Options, Resolvers, Tree},
};

pub struct Mark(Tree);

impl Mark {
    pub fn read(data: &[u8]) -> Result<Self> {
        const MARKS: &[&[u8]] = include!(concat!(env!("OUT_DIR"), "/marks.rs"));
        if !MARKS.contains(&data) {
            return Err(Error("unknown or damaged mark"));
        }
        Tree::from_data(data, &Options::default(), &Resolvers::default())
            .map(Self)
            .map_err(|_| Error("an SVG that does not parse"))
    }

    /// Drawn into `frame` (x, y, w, h), `k` times as large; the picture and where its corner goes.
    fn render(&self, [x, y, w, h]: [f32; 4], k: f32) -> Result<(Pixmap, i32, i32)> {
        let (size, far) = (self.0.size(), |v: f32| !v.is_finite() || v.abs() > 1e5);
        if [x, y, w, h].into_iter().any(far) || w <= 0.0 || h <= 0.0 || w > 4096.0 || h > 4096.0 {
            return Err(Error("a mark of a size that cannot be drawn"));
        }
        let fit = (w / size.width()).min(h / size.height());
        let (tw, th) = (size.width() * fit, size.height() * fit);
        let (left, top) = ((x + (w - tw) / 2.0) * k, (y + (h - th) / 2.0) * k);
        let (x0, y0) = (left.floor() - 1.0, top.floor() - 1.0);
        let dims = IntSize::from_wh(
            ((tw * k).ceil() + 3.0) as u32,
            ((th * k).ceil() + 3.0) as u32,
        )
        .ok_or(Error("invalid mark size"))?;
        let buf = pixels((dims.width() * dims.height() * 4) as usize)?;
        let mut px = Pixmap::from_vec(buf, dims).ok_or(Error("invalid mark size"))?;
        resvg::render(
            &self.0,
            Transform::from_row(fit * k, 0.0, 0.0, fit * k, left - x0, top - y0),
            &mut px.as_mut(),
        );
        Ok((px, x0 as i32, y0 as i32))
    }

    pub fn picture(&self, frame: [f32; 4]) -> Result<(Vec<u8>, Place)> {
        let (px, x, y) = self.render(frame, 1.0)?;
        let at = (x, y, px.width() as i32, px.height() as i32);
        let mut data = px.take();
        data.chunks_exact_mut(4).for_each(|p| p.swap(0, 2));
        Ok((data, at))
    }

    pub fn cover(&self, frame: [f32; 4]) -> Result<Cover> {
        let (px, x, y) = self.render(frame, 1.0)?;
        let mut data = pixels(px.data().len() / 4)?;
        for (a, p) in data.iter_mut().zip(px.data().chunks_exact(4)) {
            *a = p[3];
        }
        Ok(Cover {
            at: (x, y, px.width() as i32, px.height() as i32),
            data,
        })
    }

    /// Coverage of a tile `side` pixels wide, each pixel the mean of four: a logo's thin lines keep their weight at 20 points.
    pub fn fine(&self, frame: [f32; 4], side: usize, out: &mut [u8]) -> Result<()> {
        let (px, x0, y0) = self.render(frame, 2.0)?;
        let (w, h) = (px.width() as i32, px.height() as i32);
        let at = |x: i32, y: i32| {
            let (x, y) = (x - x0, y - y0);
            if x < 0 || y < 0 || x >= w || y >= h {
                0
            } else {
                u32::from(px.data()[((y * w + x) * 4 + 3) as usize])
            }
        };
        for (i, v) in out.iter_mut().enumerate() {
            let (x, y) = (2 * (i % side) as i32, 2 * (i / side) as i32);
            *v = ((at(x, y) + at(x + 1, y) + at(x, y + 1) + at(x + 1, y + 1) + 2) / 4) as u8;
        }
        Ok(())
    }
}
