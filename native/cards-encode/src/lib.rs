//! Cairo premultiplied BGRA to indexed PNG. Opaque pixels share 6-bit channel buckets;
//! translucent ones 5-bit channels plus 4 bits of alpha, so a fill never takes a text edge's colour.
use std::{io, panic, slice};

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
    header.extend_from_slice(&[8, 3, 0, 0, 0]);
    chunk(&mut out, b"IHDR", &header);
    let mut palette = Vec::<u8>::new();
    let mut alpha = Vec::new();
    let mut sources = Vec::<[u8; 4]>::new();
    let mut indices = vec![u16::MAX; (1 << 18) + (1 << 19)];
    let mut stream = fdeflate::Compressor::new(Vec::new())?;
    let mut row = vec![0; w + 1];
    let mut previous = vec![0u8; w];
    row[0] = 2; // PNG Up. Almost all of the residuals are zero.
    let mut above: &[u8] = &[];
    for line in pixels.chunks_exact(w * 4) {
        row[1..].fill(0);
        for (i, block) in line.chunks(256).enumerate() {
            let start = i * 256;
            if above.get(start..start + block.len()) == Some(block) {
                continue;
            }
            for (j, px) in block.chunks_exact(4).enumerate() {
                let x = i * 64 + j;
                let [b, g, r, a] = [px[0], px[1], px[2], px[3]].map(usize::from);
                let bucket = if a == 255 {
                    (b >> 2) << 12 | (g >> 2) << 6 | r >> 2
                } else {
                    (1 << 18) + ((b >> 3) << 14 | (g >> 3) << 9 | (r >> 3) << 4 | a >> 4)
                };
                let index = &mut indices[bucket];
                if *index == u16::MAX {
                    let a = u32::from(px[3]).max(1);
                    let rgb = [px[2], px[1], px[0]]
                        .map(|v| ((u32::from(v) * 255 + a / 2) / a).min(255) as u8);
                    *index = if palette.len() < 768 {
                        palette.extend_from_slice(&rgb);
                        alpha.push(px[3]);
                        sources.push([px[0], px[1], px[2], px[3]]);
                        (palette.len() / 3 - 1) as u16
                    } else {
                        sources
                            .iter()
                            .enumerate()
                            .min_by_key(|(_, c)| {
                                c.iter()
                                    .zip(px)
                                    .map(|(&a, &b)| (i32::from(a) - i32::from(b)).pow(2))
                                    .sum::<i32>()
                            })
                            .unwrap()
                            .0 as u16
                    };
                }
                row[x + 1] = (*index as u8).wrapping_sub(previous[x]);
                previous[x] = *index as u8;
            }
        }
        stream.write_data(&row)?;
        above = line;
    }
    chunk(&mut out, b"PLTE", &palette);
    if alpha.iter().any(|v| *v != 255) {
        chunk(&mut out, b"tRNS", &alpha);
    }
    chunk(&mut out, b"IDAT", &stream.finish()?);
    chunk(&mut out, b"IEND", &[]);
    Ok(out)
}

/// # Safety
/// Caller supplies disjoint live BGRA input (w*h*4 bytes) and writable output of cap bytes.
#[no_mangle]
pub unsafe extern "C" fn encode(
    src: *const u8,
    w: usize,
    h: usize,
    dst: *mut u8,
    cap: usize,
) -> usize {
    if src.is_null()
        || dst.is_null()
        || !(1..=10000).contains(&w)
        || !(1..=10000).contains(&h)
        || w * h > 16_777_216
        || cap > 32_000_000
    {
        return 0;
    }
    panic::catch_unwind(|| {
        let input = unsafe { slice::from_raw_parts(src, w * h * 4) };
        let Ok(data) = png(input, w, h) else { return 0 };
        if data.len() > cap {
            return 0;
        }
        unsafe { dst.copy_from_nonoverlapping(data.as_ptr(), data.len()) };
        data.len()
    })
    .unwrap_or(0)
}

#[cfg(test)]
mod tests {
    use super::*;
    #[test]
    fn ffi_rejects_invalid_sizes_and_short_output() {
        let input = [0u8; 4];
        let mut output = [17u8; 1];
        for (w, h) in [(1, 1), (0, 1), (1, 10001), (usize::MAX, 1)] {
            let n = unsafe { encode(input.as_ptr(), w, h, output.as_mut_ptr(), output.len()) };
            assert_eq!(n, 0);
            assert_eq!(output, [17]);
        }
    }

    #[test]
    fn translucent_bgra_is_unpremultiplied() {
        let data = png(&[0, 32, 64, 128, 0, 0, 0, 0], 2, 1).unwrap();
        assert!(data
            .windows(10)
            .any(|s| s == b"PLTE\x80\x40\x00\x00\x00\x00"));
        assert!(data.windows(6).any(|s| s == b"tRNS\x80\x00"));
    }

    #[test]
    fn alpha_keeps_a_dark_fill_apart_from_a_white_edge() {
        let data = png(&[21, 21, 21, 22, 21, 21, 21, 202], 2, 1).unwrap();
        assert!(data.windows(6).any(|s| s == b"tRNS\x16\xca"));
    }

    #[test]
    fn up_residuals_round_trip() {
        let pixels = [10, 10, 10, 255, 5, 5, 5, 255, 5, 5, 5, 255, 10, 10, 10, 255];
        let data = png(&pixels, 1, 4).unwrap();
        let start = data.windows(4).position(|t| t == b"IDAT").unwrap() + 4;
        let end = data.len() - 16;
        assert_eq!(
            fdeflate::decompress_to_vec(&data[start..end]).unwrap(),
            [2, 0, 2, 1, 2, 0, 2, 255]
        );
    }
}
