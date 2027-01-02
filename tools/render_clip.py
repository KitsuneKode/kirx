#!/usr/bin/env python3
"""Render one 2x (1920x1080) recorded kirX capture into:
  - Site 16:9 (960x540 webm + mp4 + webp poster): clean real kitty, no watermark, clean hard-cut loop
  - X 4:5 (1080x1350 H.264 yuv420p mp4): Damson Sidelong frame, persistent 1-line hook above,
    camera zoom/pan from 2x master, tactile keycaps at foot only while pressed, quiet corner kirX mark
  - X 1:1 (1080x1080 H.264 yuv420p mp4): square cut with the same hook, camera, and keycaps
  - Phone-size contact sheet (390 px wide per frame, 1 frame every 0.5 s) from the 4:5 X cut
"""

import argparse
import json
import math
import subprocess
import sys
import tempfile
from pathlib import Path

from PIL import Image, ImageDraw, ImageFilter, ImageFont

ROOT = Path(__file__).resolve().parent.parent
FONT_SANS = ROOT / "site" / "node_modules" / "@fontsource-variable" / "geist" / "files" / "geist-latin-wght-normal.woff2"
# Pillow FreeType prefers TTF/OTF; fall back to system Geist/Inter/DejaVu if woff2 unsupported.
SYSTEM_FONTS = [
    Path("/usr/share/fonts/TTF/Geist-SemiBold.ttf"),
    Path("/usr/share/fonts/TTF/Inter-SemiBold.ttf"),
    Path("/usr/share/fonts/inter/Inter-SemiBold.ttf"),
    Path("/usr/share/fonts/TTF/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"),
    Path("/usr/share/fonts/noto/NotoSans-SemiBold.ttf"),
]


_WARNED_MISSING_INTER = False


def _apply_variation(font: ImageFont.FreeTypeFont, size: int, weight: int) -> ImageFont.FreeTypeFont:
    try:
        axes = font.get_variation_axes()
        if axes:
            vals = []
            for ax in axes:
                name = (ax.get("name") or b"").decode("utf-8", "ignore").lower()
                lo, hi, default = ax.get("minimum", 0), ax.get("maximum", 1000), ax.get("default", 400)
                if "weight" in name:
                    vals.append(max(lo, min(hi, weight)))
                elif "optical" in name:
                    vals.append(max(lo, min(hi, size)))
                else:
                    vals.append(default)
            font.set_variation_by_axes(vals)
    except Exception:
        pass
    return font


def load_font(size: int, weight: int = 600) -> ImageFont.FreeTypeFont:
    global _WARNED_MISSING_INTER
    # 1. Prefer Inter via fontconfig (fc-match)
    try:
        fc = subprocess.check_output(["fc-match", "-f", "%{file}", "Inter:weight=semibold"], text=True).strip()
        if fc and "inter" in Path(fc).name.lower() and Path(fc).is_file():
            return _apply_variation(ImageFont.truetype(fc, size=size), size, weight)
    except Exception:
        pass

    # 2. Check user's ~/.local/share/fonts/Inter via Path.home()
    user_inter = Path.home() / ".local" / "share" / "fonts" / "Inter"
    if user_inter.is_dir():
        for pat in ("Inter-SemiBold.ttf", "InterVariable.ttf", "*Variable*.ttf", "*SemiBold*.ttf", "*.ttf", "*.otf"):
            for cand in sorted(user_inter.glob(pat)):
                if cand.is_file():
                    return _apply_variation(ImageFont.truetype(str(cand), size=size), size, weight)

    if not _WARNED_MISSING_INTER:
        _WARNED_MISSING_INTER = True
        sys.stderr.write(
            "Note: Inter font not found via fontconfig (fc-match) or ~/.local/share/fonts/Inter; "
            "falling back to system sans-serif.\n"
        )

    # 3. System fallbacks
    for cand in SYSTEM_FONTS:
        if cand.is_file():
            return _apply_variation(ImageFont.truetype(str(cand), size=size), size, weight)
    try:
        out = subprocess.check_output(["fc-match", "-f", "%{file}", "sans:weight=semibold"], text=True).strip()
        if out and Path(out).is_file():
            return _apply_variation(ImageFont.truetype(out, size=size), size, weight)
    except Exception:
        pass
    return ImageFont.load_default()


def run(cmd: list[str]) -> None:
    res = subprocess.run(cmd, capture_output=True, text=True)
    if res.returncode != 0:
        sys.stderr.write(f"Command failed: {' '.join(cmd)}\n{res.stderr}\n")
        sys.exit(res.returncode)


def render_svg_png(svg_path: Path, out_png: Path, width: int, height: int, color: str | None = None) -> None:
    svg_text = svg_path.read_text(encoding="utf-8")
    if color:
        svg_text = svg_text.replace("currentColor", color)
    with tempfile.NamedTemporaryFile("w", suffix=".svg", delete=False, encoding="utf-8") as tmp:
        tmp.write(svg_text)
        tmp_svg = Path(tmp.name)
    try:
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


def ease_in_out(u: float) -> float:
    u = max(0.0, min(1.0, u))
    return 4 * u * u * u if u < 0.5 else 1 - ((-2 * u + 2) ** 3) / 2


def eval_camera(t: float, keyframes: list[list[float]]) -> tuple[float, float, float]:
    """Return (zoom, cx, cy) at time t seconds with cubic ease-in-out between keyframes."""
    if not keyframes:
        return 1.0, 0.5, 0.5
    if t <= keyframes[0][0]:
        return keyframes[0][1], keyframes[0][2], keyframes[0][3]
    for i in range(len(keyframes) - 1):
        t0, z0, x0, y0 = keyframes[i]
        t1, z1, x1, y1 = keyframes[i + 1]
        if t <= t1:
            if t1 <= t0:
                return z1, x1, y1
            e = ease_in_out((t - t0) / (t1 - t0))
            return z0 + (z1 - z0) * e, x0 + (x1 - x0) * e, y0 + (y1 - y0) * e
    return keyframes[-1][1], keyframes[-1][2], keyframes[-1][3]


def render_camera_view(
    img: Image.Image,
    zoom: float,
    cx: float,
    cy: float,
    stage_w: int,
    stage_h: int,
) -> Image.Image:
    """Virtual camera on a 2x source window inside a (stage_w x stage_h) stage.

    - At zoom=1.0: renders the ENTIRE source window scaled to fit stage_w (zero cropping).
    - As zoom increases (1.0 -> 2.4): the window scales up continuously and fills the stage
      (up to stage_w x stage_h), cropping cleanly around normalized (cx, cy) from the 2x master.
    Returns an image of size (vis_w, vis_h) <= (stage_w, stage_h).
    """
    sw, sh = img.size
    zoom = max(1.0, zoom)
    base_s = min(stage_w / sw, stage_h / sh)
    s = base_s * zoom
    vw = sw * s
    vh = sh * s
    vis_w = min(stage_w, max(64, int(round(vw))))
    vis_h = min(stage_h, max(64, int(round(vh))))
    src_cw = min(float(sw), vis_w / s)
    src_ch = min(float(sh), vis_h / s)
    left = cx * sw - src_cw / 2.0
    top = cy * sh - src_ch / 2.0
    left = max(0.0, min(sw - src_cw, left))
    top = max(0.0, min(sh - src_ch, top))
    box = (int(round(left)), int(round(top)), int(round(left + src_cw)), int(round(top + src_ch)))
    return img.crop(box).resize((vis_w, vis_h), Image.Resampling.LANCZOS)


def make_sidelong_bg(tmp: Path, w: int, h: int, hook: str, corner_mark: bool = True) -> Image.Image:
    """Build Damson + Sidelong waves backdrop with optional large persistent 1-line hook and corner mark."""
    bg = Image.new("RGBA", (w, h), (0x50, 0x1F, 0x48, 255))
    waves_png = tmp / f"waves-{w}x{h}.png"
    wave_h = int(h * 0.66)
    render_svg_png(ROOT / "site" / "public" / "brand" / "sidelong.svg", waves_png, w, wave_h)
    bg.alpha_composite(Image.open(waves_png).convert("RGBA"), (0, h - wave_h))

    if hook:
        draw = ImageDraw.Draw(bg)
        # Fit hook cleanly on one line within 90% of width
        max_w = int(w * 0.90)
        fsize = 66 if h > w else 58
        font = load_font(fsize, weight=620)
        while fsize > 34 and draw.textlength(hook, font=font) > max_w:
            fsize -= 2
            font = load_font(fsize, weight=620)
        bbox = draw.textbbox((0, 0), hook, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        tx = (w - tw) // 2 - bbox[0]
        ty = (86 if h > w else 56) - bbox[1]
        draw.text((tx, ty), hook, fill=(0xFF, 0xF6, 0xFA, 255), font=font)

    if corner_mark:
        mh = 22
        mw = int(round(mh * 2960 / 840))
        mark_png = tmp / f"mark-{w}x{h}.png"
        render_svg_png(ROOT / "site" / "public" / "brand" / "lockup.svg", mark_png, mw, mh, color="#501F48")
        dm = Image.open(mark_png).convert("RGBA")
        r, g, b, a = dm.split()
        a = a.point(lambda p: int(p * 0.72))
        bg.alpha_composite(Image.merge("RGBA", (r, g, b, a)), (w - mw - 36, h - mh - 28))

    return bg


def make_window_shadow(w: int, h: int, wx: int, wy: int, win_w: int, win_h: int, radius: int) -> Image.Image:
    shadow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(shadow)
    sd.rounded_rectangle([wx, wy + 18, wx + win_w, wy + win_h + 18], radius=radius, fill=(18, 3, 16, 138))
    shadow = shadow.filter(ImageFilter.GaussianBlur(26))
    rd = ImageDraw.Draw(shadow)
    rd.rounded_rectangle([wx - 1, wy - 1, wx + win_w + 1, wy + win_h + 1], radius=radius + 1, outline=(255, 246, 250, 48), width=1)
    return shadow


def make_rounded_mask(win_w: int, win_h: int, radius: int) -> Image.Image:
    mask = Image.new("L", (win_w, win_h), 0)
    ImageDraw.Draw(mask).rounded_rectangle([0, 0, win_w - 1, win_h - 1], radius=radius, fill=255)
    return mask


def draw_keycaps(canvas: Image.Image, keys: list[str], center_y: int, press_amt: float) -> None:
    """Draw tactile keycaps centered horizontally at center_y while pressed."""
    draw = ImageDraw.Draw(canvas)
    font = load_font(30, weight=620)
    pad_x = 20
    cap_h = 56
    gap = 12
    widths = [max(56, int(math.ceil(draw.textlength(k, font=font))) + pad_x * 2) for k in keys]
    total_w = sum(widths) + gap * (len(keys) - 1)
    x = (canvas.width - total_w) // 2
    dy = int(round(3 * press_amt))
    y = center_y - cap_h // 2 + dy
    shadow_h = max(2, 6 - dy)
    for k, cw in zip(keys, widths):
        # Outer base shadow
        draw.rounded_rectangle([x, y + 4, x + cw, y + cap_h + shadow_h], radius=12, fill=(0x3A, 0x14, 0x35, 220))
        # Keycap face
        draw.rounded_rectangle([x, y, x + cw, y + cap_h], radius=12, fill=(0xFF, 0xF6, 0xFA, 255), outline=(0x50, 0x1F, 0x48, 170), width=2)
        bbox = draw.textbbox((0, 0), k, font=font)
        tw = bbox[2] - bbox[0]
        th = bbox[3] - bbox[1]
        draw.text((x + (cw - tw) // 2 - bbox[0], y + (cap_h - th) // 2 - bbox[1] - 1), k, fill=(0x50, 0x1F, 0x48, 255), font=font)
        x += cw + gap


def read_raw_frames(raw_mp4: Path, src_w: int, src_h: int) -> list[Image.Image]:
    proc = subprocess.Popen(
        [
            "ffmpeg", "-loglevel", "error",
            "-i", str(raw_mp4),
            "-vf", f"fps=30,scale={src_w}:{src_h}",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ],
        stdout=subprocess.PIPE,
    )
    frame_bytes = src_w * src_h * 3
    frames = []
    assert proc.stdout is not None
    while True:
        buf = proc.stdout.read(frame_bytes)
        if len(buf) < frame_bytes:
            break
        frames.append(Image.frombytes("RGB", (src_w, src_h), buf))
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg decode failed ({proc.returncode})")
    return frames


def is_black_frame(img: Image.Image) -> bool:
    # Fast check on downsampled thumbnail
    small = img.resize((32, 18))
    data = small.tobytes()
    return (sum(data) / len(data)) < 4.5


def normalize_survive_frames(frames: list[Image.Image], gap_frames: int = 16) -> tuple[list[Image.Image], set[int]]:
    """For survive clip: collapse any black gap (from kill -9 + kitty restart) to exactly gap_frames (~0.53s)
    and return the set of indices where the window is absent from the Sidelong field."""
    black_idx = [i for i, f in enumerate(frames) if is_black_frame(f)]
    if not black_idx:
        return frames, set()
    first_b, last_b = black_idx[0], black_idx[-1]
    # Also trim 2 transition frames right after last_b if kitty is still painting its first layout frame
    after = frames[last_b + 1:]
    # Skip any half-painted frames (almost dark) right after relaunch
    while len(after) > 10 and is_black_frame(after[0]):
        after.pop(0)
    before = frames[:first_b]
    dummy = frames[0]
    out = before + [dummy] * gap_frames + after
    absent = set(range(len(before), len(before) + gap_frames))
    return out, absent


def encode_frames(frames_rgb: list[Image.Image], out_path: Path, codec_args: list[str], fps: int = 30) -> None:
    w, h = frames_rgb[0].size
    proc = subprocess.Popen(
        [
            "ffmpeg", "-loglevel", "error", "-y",
            "-f", "rawvideo", "-pix_fmt", "rgb24",
            "-s", f"{w}x{h}", "-r", str(fps), "-i", "-",
            "-map_metadata", "-1",
            *codec_args, "-an", str(out_path),
        ],
        stdin=subprocess.PIPE,
    )
    assert proc.stdin is not None
    for im in frames_rgb:
        proc.stdin.write(im.tobytes())
    proc.stdin.close()
    proc.wait()
    if proc.returncode != 0:
        raise RuntimeError(f"ffmpeg encode failed for {out_path}")


def make_contact_sheet(frames: list[Image.Image], out_png: Path, fps: int = 30, tile_w: int = 390) -> None:
    step = max(1, fps // 2)  # every 0.5 s
    picks = [(i / fps, frames[i]) for i in range(0, len(frames), step)]
    if (len(frames) - 1) % step != 0:
        picks.append(((len(frames) - 1) / fps, frames[-1]))
    cols = 3
    tile_h = int(round(tile_w * frames[0].height / frames[0].width))
    pad = 14
    rows = math.ceil(len(picks) / cols)
    sheet = Image.new("RGB", (cols * tile_w + (cols + 1) * pad, rows * tile_h + (rows + 1) * pad), (0x14, 0x0C, 0x16))
    font = load_font(18, weight=600)
    draw = ImageDraw.Draw(sheet)
    for idx, (ts, im) in enumerate(picks):
        r, c = divmod(idx, cols)
        x = pad + c * (tile_w + pad)
        y = pad + r * (tile_h + pad)
        thumb = im.resize((tile_w, tile_h), Image.Resampling.LANCZOS)
        sheet.paste(thumb, (x, y))
        tag = f"{ts:.1f}s"
        draw.rounded_rectangle([x + 8, y + tile_h - 34, x + 64, y + tile_h - 8], radius=6, fill=(10, 13, 17))
        draw.text((x + 15, y + tile_h - 31), tag, fill=(255, 246, 250), font=font)
    out_png.parent.mkdir(parents=True, exist_ok=True)
    sheet.save(out_png, optimize=True)


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("raw", type=Path)
    ap.add_argument("slug")
    ap.add_argument("--site-out", type=Path, required=True)
    ap.add_argument("--x-out", type=Path, required=True)
    ap.add_argument("--sheet-out", type=Path, default=None)
    ap.add_argument("--hook", default="")
    ap.add_argument("--camera", default="[]", help="JSON list of [t, zoom, cx, cy]")
    ap.add_argument("--keys", default="[]", help="JSON list of {start, end, keys}")
    ap.add_argument("--trim-start", type=float, default=0.0)
    ap.add_argument("--max-dur", type=float, default=6.8)
    ap.add_argument("--vanish-black", action="store_true")
    ap.add_argument("--src-w", type=int, default=1920)
    ap.add_argument("--src-h", type=int, default=1080)
    args = ap.parse_args()

    keyframes = json.loads(args.camera)
    key_events = json.loads(args.keys)
    args.site_out.mkdir(parents=True, exist_ok=True)
    args.x_out.mkdir(parents=True, exist_ok=True)

    fps = 30
    all_frames = read_raw_frames(args.raw, args.src_w, args.src_h)
    start_f = int(round(args.trim_start * fps))
    frames = all_frames[start_f:]
    absent: set[int] = set()
    if args.vanish_black:
        frames, absent = normalize_survive_frames(frames, gap_frames=16)
    max_f = int(round(min(args.max_dur, 6.9) * fps))
    frames = frames[:max_f]
    if not frames:
        sys.exit("No frames decoded")

    with tempfile.TemporaryDirectory(prefix="kirx-render-") as td:
        tmp = Path(td)

        # 1. Site 16:9 (960x540) — NO watermark, clean hard-cut loop
        site_bg = make_sidelong_bg(tmp, 960, 540, hook="", corner_mark=False).convert("RGB") if args.vanish_black else None
        site_frames: list[Image.Image] = []
        for idx, src in enumerate(frames):
            if idx in absent and site_bg is not None:
                site_frames.append(site_bg.copy())
                continue
            t = idx / fps
            zoom, cx, cy = eval_camera(t, keyframes)
            # Site 16:9 uses gentler zoom (55% of X zoom delta) so whole context stays comfortable on desktop
            sz = 1.0 + (zoom - 1.0) * 0.55
            site_frames.append(render_camera_view(src, sz, cx, cy, 960, 540))

        site_mp4 = args.site_out / f"{args.slug}.mp4"
        site_webm = args.site_out / f"{args.slug}.webm"
        poster = args.site_out / f"{args.slug}.webp"
        encode_frames(site_frames, site_mp4, ["-c:v", "libx264", "-preset", "slow", "-crf", "26", "-pix_fmt", "yuv420p", "-movflags", "+faststart"], fps)
        for crf in ("34", "38", "42", "46"):
            encode_frames(
                site_frames,
                site_webm,
                ["-c:v", "libvpx-vp9", "-crf", crf, "-b:v", "0", "-pix_fmt", "yuv420p", "-deadline", "good", "-cpu-used", "2", "-row-mt", "1"],
                fps,
            )
            if site_webm.stat().st_size <= 590 * 1024:
                break
        site_frames[0].save(poster, format="WEBP", quality=86)

        # Helper to render one X cut (4:5 or 1:1)
        def render_x(out_w: int, out_h: int, stage_w: int, stage_h: int, stage_y: int, key_y: int, out_path: Path) -> list[Image.Image]:
            bg_clean = make_sidelong_bg(tmp, out_w, out_h, hook=args.hook, corner_mark=True)
            stage_x = (out_w - stage_w) // 2
            radius = 20
            bg_cache: dict[tuple[int, int], tuple[Image.Image, Image.Image, int, int]] = {}

            def get_frame_layers(vw: int, vh: int) -> tuple[Image.Image, Image.Image, int, int]:
                key = (vw, vh)
                if key not in bg_cache:
                    wx = stage_x + (stage_w - vw) // 2
                    wy = stage_y + (stage_h - vh) // 2
                    shadow = make_window_shadow(out_w, out_h, wx, wy, vw, vh, radius)
                    bg_s = bg_clean.copy()
                    bg_s.alpha_composite(shadow)
                    mask = make_rounded_mask(vw, vh, radius)
                    bg_cache[key] = (bg_s, mask, wx, wy)
                return bg_cache[key]

            out_frames: list[Image.Image] = []
            for idx, src in enumerate(frames):
                t = idx / fps
                if idx in absent:
                    canvas = bg_clean.copy()
                else:
                    zoom, cx, cy = eval_camera(t, keyframes)
                    win_im = render_camera_view(src, zoom, cx, cy, stage_w, stage_h).convert("RGBA")
                    bg_s, mask, wx, wy = get_frame_layers(win_im.width, win_im.height)
                    canvas = bg_s.copy()
                    win_im.putalpha(mask)
                    canvas.alpha_composite(win_im, (wx, wy))
                for ev in key_events:
                    if ev["start"] <= t <= ev["end"]:
                        # Crisp press-in on first 80 ms
                        press = min(1.0, (t - ev["start"]) / 0.08)
                        draw_keycaps(canvas, ev["keys"], key_y, press)
                        break
                out_frames.append(canvas.convert("RGB"))
            encode_frames(out_frames, out_path, ["-c:v", "libx264", "-preset", "slow", "-crf", "22", "-pix_fmt", "yuv420p", "-movflags", "+faststart"], fps)
            return out_frames

        x_4x5_mp4 = args.x_out / f"{args.slug}-x-4x5.mp4"
        x_1x1_mp4 = args.x_out / f"{args.slug}-x-1x1.mp4"
        frames_4x5 = render_x(1080, 1350, stage_w=1008, stage_h=840, stage_y=210, key_y=1158, out_path=x_4x5_mp4)
        render_x(1080, 1080, stage_w=1008, stage_h=700, stage_y=162, key_y=952, out_path=x_1x1_mp4)

        if args.sheet_out is not None:
            make_contact_sheet(frames_4x5, args.sheet_out / f"{args.slug}-390px.png", fps=fps, tile_w=390)

        stats = {
            "slug": args.slug,
            "duration_s": round(len(frames) / fps, 2),
            "site_webm_kb": round(site_webm.stat().st_size / 1024, 1),
            "site_mp4_kb": round(site_mp4.stat().st_size / 1024, 1),
            "poster_kb": round(poster.stat().st_size / 1024, 1),
            "x_4x5_kb": round(x_4x5_mp4.stat().st_size / 1024, 1),
            "x_1x1_kb": round(x_1x1_mp4.stat().st_size / 1024, 1),
        }
        print(json.dumps(stats))


if __name__ == "__main__":
    main()
