"""Build offscreen inputs with the production atlas encoder and kitty's Slang compiler."""

import io
import sys
from pathlib import Path


def shaders(root):
    """What kitty itself would compile for this checkout's `custom_shaders` line, every pipeline of it, and the floor. NAME.groups
    says where each group writes and how wide it is, in order: gpu.c runs them all, as kitty does, because a group costs a pass over the window."""
    import tempfile

    from kitty.shaders import slang
    sys.path.insert(0, str(root / "python"))
    import kittymux_layout as layout

    for name, version in (("kittymux-pxbar", (0, 50, 0)), ("kittymux-pxbar-cards", (0, 51, 1))):
        with tempfile.TemporaryDirectory() as state:
            Path(state, "pxbar-on").touch()
            Path(state, "cards-on").touch()
            lines = layout.gated_conf(version, state, slangc=True).splitlines()
            files = next(line for line in lines if line.startswith("custom_shaders ")).split()[1:]
            if name not in {Path(f).stem for f in files}:
                sys.exit(f"{root} would not load {name}: is native/cards-encode built there?")
            pipeline = slang.merge_pipelines([slang.parse_pipeline(f) for f in files])
            vert, frag, _ = slang.build_custom_shader_pipeline_glsl(pipeline, cache_dir=str(Path.cwd() / "cache"))
        Path(name + ".vert").write_text(vert)
        Path(name + ".frag").write_text(frag)
        Path(name + ".groups").write_text("".join(f"{str(g['output_texture']).rpartition('.')[2]} {g['viewport_size'][0]}\n" for g in pipeline["groups"]))
    # The floor: what kitty's own copy of the window costs.
    Path("copy.vert").write_text(vert)
    Path("copy.frag").write_text("""#version 330
uniform sampler2D backbuffer_0; in vec2 texcoord_0; out vec4 colour;
vec3 srgb(vec3 x) { return mix(12.92 * x, 1.055 * pow(x, vec3(1. / 2.4)) - .055, step(vec3(.0031308), x)); }
void main() { vec4 c = texture(backbuffer_0, texcoord_0); colour = vec4(srgb(c.rgb / c.a) * c.a, c.a); }
""")
    Path("copy.groups").write_text("default 1\n")


def images(root):
    sys.path.insert(0, str(root / "python"))
    from PIL import Image
    import kittymux_cards as cards
    import kittymux_atlas as atlas
    import kittymux_theme as theme
    import kittymux_paint as paint
    from kittymux_paint import cairo

    w, h, side, scale = 2560, 1600, 320, 4 / 3
    pal = theme.from_colors(dict(background=0x0D1117, foreground=0xE6EDF3, color4=0x4C9DF3))
    bounds = (side, 0, w, h)
    for count in (1, 4, 8):
        cols = max(1, count // 2)
        dx, dy = (w - side) // cols, h if count == 1 else h // 2
        panes = []
        for i in range(count):
            x, y = side + i % cols * dx, i // cols * dy
            rect = cards.card((x, y, x + dx, y + dy), bounds, scale)
            panes.append((i + 1, rect, i == 0, "Claude Code", "~/code/web", "claude"))
        packing = atlas.plan(side, h, w, scale, scale, count)
        sf = cairo.ImageSurface(cairo.FORMAT_ARGB32, side, h)
        cr = cairo.Context(sf)
        cr.set_source_rgba(*paint.rgb(pal.bar))
        cr.paint()
        data = cards.encode(sf, (scale, packing, panes, pal.bg, 1.0, w, None), pal, paint.Resources(), h, scale, {})
        image = Image.new("RGBA", (w, h), f"#{pal.bg:06x}")
        image.paste(Image.open(io.BytesIO(data)).convert("RGBA"), (0, 0))
        for y in range(80, h - 20, 24):
            image.paste((200, 205, 210, 255), (side + 40, y, w - 60, y + 9))
        Path(f"in-{count}.raw").write_bytes(image.tobytes())


if __name__ == "__main__":
    images(Path(sys.argv[1]))
