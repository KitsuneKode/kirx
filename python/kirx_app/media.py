"""Deterministic stills, GIFs and difference crops from Rex's formatted cells."""
import hashlib
from io import BytesIO
import json
import os
from pathlib import Path
import re

from . import screen

FONT = Path(__file__).resolve().parents[2] / "assets/fonts/LiberationMono-Regular.ttf"
LIMIT = 8 * 1024 * 1024
CELL = (9, 18)
MAX_PIXELS = 4_000_000


def color(css, fallback, colors):
    if not css:
        return colors[fallback]
    if match := re.fullmatch(r"var\(--vt-palette-(\d+)\)", css):
        n = int(match[1])
        if n < 16:
            return colors[f"color{n}"]
        if n < 232:
            # Standard xterm 6x6x6 cube followed by the grayscale ramp.
            return tuple(0 if not x else 55 + 40*x for x in ((n-16)//36, (n-16)//6 % 6, (n-16) % 6))
        if n < 256:
            return (8 + 10*(n-232),) * 3
        return colors[fallback]
    return css.replace(" ", "")


def region(value, height):
    if not value:
        return 1, height
    match = re.fullmatch(r"(\d+)-(\d+)", value)
    if not match or not 1 <= int(match[1]) <= int(match[2]) <= height:
        raise ValueError(f"expected --rows FIRST-LAST within 1-{height}")
    return int(match[1]), int(match[2])


def render(frame, rows=None, font=None):
    from PIL import Image, ImageDraw, ImageFont
    from kittymux_themes import BUILTINS

    cols, height = frame["size"]
    first, last = region(rows, height)
    w, h = CELL
    if cols * w * (last-first+1) * h > MAX_PIXELS:
        raise ValueError("picture too large, select fewer rows")
    colors = BUILTINS[0].colors
    image = Image.new("RGB", (cols*w, (last-first+1)*h), colors["background"])
    draw = ImageDraw.Draw(image)
    face = ImageFont.truetype(str(font or FONT), 15, layout_engine=ImageFont.Layout.BASIC)
    strong = face if font else ImageFont.truetype(str(FONT.with_name("LiberationMono-Bold.ttf")), 15,
                                                  layout_engine=ImageFont.Layout.BASIC)
    for i, runs in enumerate(screen.spans(frame["html"])[first-1:last]):
        x, y = 0, i*h
        for part, style in runs:
            fg = color(style.get("color"), "foreground", colors)
            bg = color(style.get("background-color"), "background", colors)
            if "invert(" in style.get("filter", ""):
                fg, bg = bg, fg
            bold = int(style.get("font-weight") == "bold")
            for char in part:
                advance = max(0, screen.width(char)) * w
                if x >= image.width:
                    break
                if advance:
                    draw.rectangle((x, y, x+advance-1, y+h-1), fill=bg)
                if char in "▀▄█▌▐":
                    draw.rectangle((x + (w//2 if char == "▐" else 0), y + (h//2 if char == "▄" else 0),
                                    x + (w//2 if char == "▌" else w)-1, y + (h//2 if char == "▀" else h)-1), fill=fg)
                elif char != " ":
                    draw.text((x if advance else max(0, x-w), y), char, font=strong if bold else face, fill=fg)
                if "underline" in style.get("text-decoration", ""):
                    draw.line((x, y+h-2, x+advance-1, y+h-2), fill=fg)
                x += advance
    if frame.get("cursor"):
        col, row = frame["cursor"]
        x, y = (col-1)*w, (row-first)*h
        draw.rectangle((x, y, x+w-1, y+h-1), outline=colors["cursor"])
    return image


def write(path, payload):
    if len(payload) > LIMIT:
        raise ValueError("capture exceeds 8 MiB")
    with os.fdopen(os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600), "wb") as f:
        f.write(payload)
    return dict(path=str(path), bytes=len(payload), sha256=hashlib.sha256(payload).hexdigest())


def png(path, image, rows=None, boxes=None):
    from PIL.PngImagePlugin import PngInfo
    info = PngInfo()
    if boxes:
        info.add_text("kirx_boxes", json.dumps(boxes))
    if rows:
        info.add_text("kirx_rows", rows)
    buf = BytesIO()
    image.save(buf, format="PNG", pnginfo=info)
    return dict(write(path, buf.getvalue()), pixels=list(image.size))


def compare(path, frame, rows, font, crop):
    from PIL import Image, ImageChops
    if path.stat().st_size > LIMIT:
        raise ValueError("reference exceeds 8 MiB")
    with Image.open(path, formats=["PNG"]) as source:
        if source.width * source.height > MAX_PIXELS:
            raise ValueError("reference too large")
        old = source.convert("RGB")
        rows = rows or source.info.get("kirx_rows")
        boxes = screen.regions({"placements": json.loads(source.info.get("kirx_boxes", "[]"))})
        new = render(frame, rows, font)
    if old.size == new.size:
        delta = ImageChops.difference(old, new)
        start, _ = region(rows, frame["size"][1])
        for x, y, cols, lines in boxes + screen.regions(frame):
            left, top = (x-1)*CELL[0], (y-start)*CELL[1]
            delta.paste(0, (left, top, left+cols*CELL[0], top+lines*CELL[1]))
        box = delta.getbbox()
        if not box:
            return dict(matched=True, path=str(path))
        x, y, r, b = box
        w, h = CELL
        box = (max(0, (x//w-1)*w), (y//h)*h,
               min(new.width, ((r+w-1)//w+1)*w), ((b+h-1)//h)*h)
    else:
        box = (0, 0, new.width, new.height)
    output = crop or path.with_suffix(".diff.png")
    if not crop and output.exists():
        for index in range(2, 102):
            output = path.with_suffix(f".diff-{index}.png")
            if not output.exists():
                break
    return dict(png(output, new.crop(box)), matched=False, box=list(box))


def movie(path, frames, rows, font):
    from PIL import Image
    from kittymux_themes import BUILTINS
    images = []
    pixels = 0
    for frame in frames:
        image = render(frame, rows, font)
        pixels += image.width * image.height
        if pixels > 24_000_000:
            raise ValueError("recording too large, select fewer rows")
        images.append(image)
    size = tuple(map(max, zip(*(image.size for image in images))))
    if size[0] * size[1] * len(images) > 24_000_000:
        raise ValueError("recording exceeds frame budget")
    for i, image in enumerate(images):
        if image.size != size:
            images[i] = Image.new("RGB", size, BUILTINS[0].colors["background"])
            images[i].paste(image)
    buf = BytesIO()
    images[0].save(buf, format="GIF", save_all=True, append_images=images[1:], duration=200, loop=0, optimize=True)
    return dict(write(path, buf.getvalue()), frames=len(images), pixels=list(size))


def cast(path, frames, rows):
    cols, height = frames[0]["size"]
    first, last = region(rows, height)
    events = [dict(version=2, width=cols, height=last-first+1)]
    for i, frame in enumerate(frames):
        lines = ["".join(text for text, _ in runs) for runs in screen.spans(frame["html"])[first-1:last]]
        text = "\r\n".join(re.sub(r"[\x00-\x1f\x7f-\x9f]", "", line) for line in lines)
        events.append([i/5, "o", "\033[2J\033[H" + text])
    return write(path, "".join(json.dumps(event) + "\n" for event in events).encode())


def export(req, frames):
    path = Path(req["file"])
    rows, font = req.get("rows"), req.get("font")
    try:
        if req["op"] == "compare":
            return compare(path, frames[0], rows, font, req.get("crop"))
        if req["op"] == "shot":
            return png(path, render(frames[0], rows, font), rows, screen.regions(frames[0]))
        if path.suffix == ".cast":
            return cast(path, frames, rows)
        return movie(path, frames, rows, font)
    except ImportError as exc:
        raise ValueError("install Pillow for PNG and GIF output") from exc
