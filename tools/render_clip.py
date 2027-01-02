#!/usr/bin/env python3
"""Render one recorded raw kirX capture into site 16:9 (webm + mp4 + webp poster) and X 1:1 (mp4).

Takes a raw 1024x576 30fps x11grab capture, trims to the exact interesting window, applies a short
0.28s tail-to-head cross-dissolve so looping has no visible jump, adds a subtle corner kirX mark,
and writes:
  - <site_out>/<slug>.webm  (960x540 VP9, target < 600 KB)
  - <site_out>/<slug>.mp4   (960x540 H.264 yuv420p, target < 600 KB)
  - <site_out>/<slug>.webp  (960x540 poster from frame 0 of the trimmed clip)
  - <x_out>/<slug>-x.mp4    (1080x1080 H.264 yuv420p framed on the Sidelong Damson stage, < 5 MB)
"""

import argparse
import json
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter

ROOT = Path(__file__).resolve().parent.parent


def run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(f"Command failed: {' '.join(cmd)}\n{res.stderr}\n")
        sys.exit(res.returncode)


def probe_duration(path: Path) -> float:
    out = subprocess.check_output(
        [
            "ffprobe",
            "-v",
            "error",
            "-show_entries",
            "format=duration",
            "-of",
            "default=noprint_wrappers=1:nokey=1",
            str(path),
        ],
        text=True,
    ).strip()
    return float(out)


def render_svg_png(svg_path: Path, out_png: Path, width: int, height: int, color: str | None = None) -> None:
    """Render an SVG to PNG using rsvg-convert or ImageMagick or cairosvg."""
    svg_text = svg_path.read_text(encoding="utf-8")
    if color:
        svg_text = svg_text.replace("currentColor", color)
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False, encoding="utf-8") as tmp:
        tmp.write(svg_text)
        tmp_svg = Path(tmp.name)
    try:
        # Try rsvg-convert first (crispest), fall back to python gi Rsvg + cairo, then magick/convert
        try:
            run(["rsvg-convert", "-w", str(width), "-h", str(height), "-o", str(out_png), str(tmp_svg)])
            return
        except SystemExit:
            pass
        import cairo
        import gi

        gi.require_version("Rsvg", "2.0")
        from gi.repository import Rsvg

        handle = Rsvg.Handle.new_from_file(str(tmp_svg))
        surface = cairo.ImageSurface(cairo.FORMAT_ARGB32, width, height)
        ctx = cairo.Context(surface)
        rect = Rsvg.Rectangle()
        rect.x, rect.y, rect.width, rect.height = 0, 0, float(width), float(height)
        handle.render_document(ctx, rect)
        surface.write_to_png(str(out_png))
    finally:
        tmp_svg.unlink(missing_ok=True)


def make_corner_mark(tmp_dir: Path, height: int = 18, alpha: float = 0.62) -> Path:
    """Small subtle paper-white kirX wordmark for the bottom-right corner."""
    w = int(round(height * 2960 / 840))
    raw = tmp_dir / f"mark-{height}.png"
    render_svg_png(ROOT / "site" / "public" / "brand" / "lockup.svg", raw, w, height, color="#FFF6FA")
    im = Image.open(raw).convert("RGBA")
    r, g, b, a = im.split()
    a = a.point(lambda p: int(p * alpha))
    out = tmp_dir / f"mark-{height}-alpha.png"
    Image.merge("RGBA", (r, g, b, a)).save(out)
    return out


def make_x_backdrop(tmp_dir: Path, size: int = 1080, win_w: int = 1008, win_h: int = 567) -> tuple[Path, Path]:
    """Generate the 1080x1080 Sidelong Damson backdrop (with soft drop shadow + corner mark) and rounded alpha mask."""
    bg = Image.new("RGBA", (size, size), (0x50, 0x1F, 0x48, 255))
    waves_png = tmp_dir / "waves.png"
    wave_h = int(size * 0.72)
    render_svg_png(ROOT / "site" / "public" / "brand" / "sidelong.svg", waves_png, size, wave_h)
    waves = Image.open(waves_png).convert("RGBA")
    bg.alpha_composite(waves, (0, size - wave_h))

    # Soft dark drop shadow behind the centred terminal window
    wx = (size - win_w) // 2
    wy = (size - win_h) // 2 - 14
    radius = 18
    shadow = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([wx, wy + 18, wx + win_w, wy + win_h + 18], radius=radius, fill=(20, 4, 18, 130))
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    bg.alpha_composite(shadow)

    # Subtle 1px rim under the rounded window
    rim = Image.new("RGBA", (size, size), (0, 0, 0, 0))
    rd = ImageDraw.Draw(rim)
    rd.rounded_rectangle([wx - 1, wy - 1, wx + win_w + 1, wy + win_h + 1], radius=radius + 1, outline=(255, 246, 250, 40), width=1)
    bg.alpha_composite(rim)

    # Subtle kirX corner mark at bottom-right of the Damson frame
    mark_path = make_corner_mark(tmp_dir, height=26, alpha=0.82)
    mark = Image.open(mark_path).convert("RGBA")
    # Place mark on the dark plum upper-right or bottom-right (bottom is light blush #ffdbeb, so use Damson ink!)
    damson_mark = tmp_dir / "mark-damson.png"
    mw = int(round(24 * 2960 / 840))
    render_svg_png(ROOT / "site" / "public" / "brand" / "lockup.svg", damson_mark, mw, 24, color="#501F48")
    dm = Image.open(damson_mark).convert("RGBA")
    r, g, b, a = dm.split()
    a = a.point(lambda p: int(p * 0.78))
    dm = Image.merge("RGBA", (r, g, b, a))
    bg.alpha_composite(dm, (size - mw - 36, size - 24 - 30))

    bg_path = tmp_dir / "x-bg.png"
    bg.convert("RGB").save(bg_path)

    # Rounded window alpha mask (white inside rounded rect, black outside)
    mask = Image.new("L", (win_w, win_h), 0)
    md = ImageDraw.Draw(mask)
    md.rounded_rectangle([0, 0, win_w - 1, win_h - 1], radius=radius, fill=255)
    mask_path = tmp_dir / "x-mask.png"
    mask.save(mask_path)
    return bg_path, mask_path


def make_seamless_loop(raw_mp4: Path, loop_mp4: Path, trim_start: float, max_dur: float, fade: float = 0.28) -> float:
    """Trim raw recording and cross-dissolve the last `fade` seconds back onto the opening `fade` seconds."""
    total = probe_duration(raw_mp4)
    avail = max(1.0, total - trim_start)
    dur = min(avail, max_dur)
    if dur < 1.5:
        fade = 0.0
    if fade <= 0.0:
        run([
            "ffmpeg", "-loglevel", "error", "-y",
            "-ss", f"{trim_start:.3f}", "-t", f"{dur:.3f}", "-i", str(raw_mp4),
            "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-pix_fmt", "yuv420p", "-an",
            str(loop_mp4),
        ])
        return dur

    # Use two separate inputs (-i raw -i raw) to avoid ffmpeg split+trim+xfade queue deadlock.
    body_dur = dur - fade
    fc = (
        f"[0:v]trim=start={trim_start + fade:.3f}:duration={body_dur:.3f},setpts=PTS-STARTPTS[main];"
        f"[1:v]trim=start={trim_start:.3f}:duration={fade:.3f},setpts=PTS-STARTPTS[head];"
        f"[main][head]xfade=transition=fade:duration={fade:.3f}:offset={body_dur - fade:.3f}[out]"
    )
    run([
        "ffmpeg", "-loglevel", "error", "-y",
        "-i", str(raw_mp4),
        "-i", str(raw_mp4),
        "-filter_complex", fc,
        "-map", "[out]",
        "-r", "30", "-c:v", "libx264", "-preset", "fast", "-crf", "14", "-pix_fmt", "yuv420p", "-an",
        str(loop_mp4),
    ])
    return probe_duration(loop_mp4)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw", type=Path)
    ap.add_argument("slug")
    ap.add_argument("--site-out", type=Path, required=True)
    ap.add_argument("--x-out", type=Path, required=True)
    ap.add_argument("--trim-start", type=float, default=0.0)
    ap.add_argument("--max-dur", type=float, default=7.2)
    args = ap.parse_args()

    args.site_out.mkdir(parents=True, exist_ok=True)
    args.x_out.mkdir(parents=True, exist_ok=True)

    with tempfile.TemporaryDirectory(prefix="kirx-render-") as td:
        tmp = Path(td)
        loop_mp4 = tmp / "loop.mp4"
        dur = make_seamless_loop(args.raw, loop_mp4, args.trim_start, args.max_dur)

        # 1. Site 16:9 (960x540) with subtle bottom-right corner mark
        mark_site = make_corner_mark(tmp, height=17, alpha=0.58)
        site_fc = "[0:v]scale=960:540:flags=lanczos[v];[v][1:v]overlay=W-w-14:H-h-12[out]"

        site_mp4 = args.site_out / f"{args.slug}.mp4"
        run([
            "ffmpeg", "-loglevel", "error", "-y",
            "-i", str(loop_mp4), "-i", str(mark_site),
            "-filter_complex", site_fc, "-map", "[out]",
            "-c:v", "libx264", "-preset", "slow", "-crf", "26",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
            str(site_mp4),
        ])

        site_webm = args.site_out / f"{args.slug}.webm"
        run([
            "ffmpeg", "-loglevel", "error", "-y",
            "-i", str(loop_mp4), "-i", str(mark_site),
            "-filter_complex", site_fc, "-map", "[out]",
            "-c:v", "libvpx-vp9", "-crf", "36", "-b:v", "0",
            "-deadline", "good", "-cpu-used", "2", "-row-mt", "1", "-an",
            str(site_webm),
        ])

        # Poster from frame 0 of the rendered 960x540 clip
        poster = args.site_out / f"{args.slug}.webp"
        run([
            "ffmpeg", "-loglevel", "error", "-y",
            "-i", str(site_mp4), "-frames:v", "1", "-c:v", "libwebp", "-quality", "86",
            str(poster),
        ])

        # 2. X 1:1 (1080x1080) framed on the Sidelong Damson stage
        win_w, win_h = 1008, 567
        wx, wy = (1080 - win_w) // 2, (1080 - win_h) // 2 - 14
        bg_path, mask_path = make_x_backdrop(tmp, 1080, win_w, win_h)
        x_mp4 = args.x_out / f"{args.slug}-x.mp4"
        x_fc = (
            f"[1:v]scale={win_w}:{win_h}:flags=lanczos,format=rgba[win];"
            f"[2:v]format=gray[m];"
            f"[win][m]alphamerge[rounded];"
            f"[0:v][rounded]overlay={wx}:{wy}:shortest=1[out]"
        )
        run([
            "ffmpeg", "-loglevel", "error", "-y",
            "-loop", "1", "-i", str(bg_path),
            "-i", str(loop_mp4),
            "-loop", "1", "-i", str(mask_path),
            "-filter_complex", x_fc, "-map", "[out]",
            "-t", f"{dur:.3f}",
            "-r", "30", "-c:v", "libx264", "-preset", "slow", "-crf", "21",
            "-pix_fmt", "yuv420p", "-movflags", "+faststart", "-an",
            str(x_mp4),
        ])

        stats = {
            "slug": args.slug,
            "duration_s": round(dur, 2),
            "site_webm_kb": round(site_webm.stat().st_size / 1024, 1),
            "site_mp4_kb": round(site_mp4.stat().st_size / 1024, 1),
            "poster_kb": round(poster.stat().st_size / 1024, 1),
            "x_mp4_kb": round(x_mp4.stat().st_size / 1024, 1),
        }
        print(json.dumps(stats))


if __name__ == "__main__":
    main()
