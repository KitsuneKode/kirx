//! Cairo premultiplied BGRA to lossless, straight-alpha RGBA PNG.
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

    fn residuals(input: &[u8], width: usize) -> Vec<u8> {
        let data = png(input, width, input.len() / (width * 4)).unwrap();
        assert_eq!(data[25], 6); // RGBA
        let start = data.windows(4).position(|t| t == b"IDAT").unwrap() + 4;
        fdeflate::decompress_to_vec(&data[start..data.len() - 16]).unwrap()
    }

    #[test]
    fn translucent_bgra_is_unpremultiplied_without_bucketing() {
        let input = [0, 32, 64, 128, 0, 0, 0, 0, 0, 32, 64, 129];
        assert_eq!(
            residuals(&input, 3),
            [2, 128, 64, 0, 128, 0, 0, 0, 0, 127, 63, 0, 129]
        );
    }

    #[test]
    fn up_residuals_skip_unchanged_blocks_and_keep_partial_tails() {
        let mut input = [0; 65 * 4 * 3];
        input[256..260].copy_from_slice(&[10, 20, 30, 255]);
        input.copy_within(0..260, 260);
        let raw = residuals(&input, 65);
        assert_eq!(&raw[257..261], &[30, 20, 10, 255]);
        assert_eq!(&raw[262..522], &[0; 260]);
        assert_eq!(&raw[779..], &[226, 236, 246, 1]);
    }
}
