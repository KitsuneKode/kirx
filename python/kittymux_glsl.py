"""Cache only kirX's exact shader groups. Kitty still links GLSL on the actual GPU."""
import json
from pathlib import Path
import re
import struct

DIR = Path(__file__).resolve().parents[1] / "assets/shaders"
NAMES = ("kittymux-pxbar", "kittymux-pxbar-cards")
MAX_BYTES = 1 << 20                     # a cache is about 70 KB, and enable() runs on kitty's main thread
RGB = ("HL_R", "HL_G", "HL_B")


def float32(value):
    return struct.unpack("f", struct.pack("f", float(value)))[0]


def build(output):
    from kitty.constants import version
    from kitty.shaders import slang
    import kittymux_layout as layout
    import tempfile
    with tempfile.TemporaryDirectory() as tmp:
        for name in NAMES:
            path = str(DIR / (name + ".pipeline"))
            focus = layout.panefocus_pipeline(tmp, 0x123456)
            pipeline = slang.merge_pipelines([slang.parse_pipeline(p) for p in (focus, path)])
            vertex, fragment, metadata = slang.build_custom_shader_pipeline_glsl(pipeline)
            del metadata["pipeline"]
            # Slang folds the theme's three floats into one literal vec3.
            # Substitute those constants only, and fail the build on a compiler change.
            values = pipeline["groups"][0]["vars"]
            for key in RGB:
                fragment, count = re.subn(r"\b0\.\d+\b",
                    lambda m: f"@{key}@" if float32(m[0]) == float32(values[key][1]) else m[0], fragment)
                if not count or fragment.count(f"@{key}@") != 1:
                    raise ValueError(f"unexpected GLSL for {key}")
            data = [list(version), vertex, fragment, metadata]
            (output / (name + ".glsl.json")).write_text(json.dumps(data, separators=(",", ":")))


def render(data, pipeline):
    _, vertex, fragment, metadata = data
    values = pipeline["groups"][0]["vars"]
    for key in RGB:
        kind, value = values[key]
        if kind != "float" or not 0 <= float(value) <= 1:
            raise ValueError("invalid pane colour")
        fragment = fragment.replace(f"@{key}@", format(float32(value), ".17f"))
    return vertex, fragment, dict(metadata, pipeline=pipeline)


def enable(directory):
    """Install once, delegating other shader groups and cache requests unchanged."""
    from kitty.constants import version
    from kitty.shaders import slang
    # A geninclude can belong to a new tree before kitty refreshes modules.
    # Capture that tree in the wrapper and avoid stacking wrappers on reload.
    directory = Path(directory).resolve()
    saved = slang.build_custom_shader_pipeline_glsl
    if getattr(saved, "_kirx_dir", None) == directory:
        return True
    saved = getattr(saved, "_kirx_original", saved)
    cache = {}
    for name in NAMES:
        with open(directory / (name + ".glsl.json"), "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return False
        data = json.loads(raw)
        if tuple(data[0]) != tuple(version):
            return False
        group = slang.parse_pipeline(str(directory / (name + ".pipeline")))["groups"][0]
        cache[group["shaders"]] = data

    def build_glsl(pipeline, *args, **kwargs):
        groups = pipeline["groups"]
        if len(groups) == 2 and not args and not kwargs and not pipeline["textures"]:
            focus, bar = groups
            if (focus["shaders"] == ("kittymux-panefocus",) and bar["shaders"] in cache
                    and Path(bar["pipeline_dir"]).resolve() == directory
                    and (Path(focus["pipeline_dir"]) / "kittymux-panefocus.slang").resolve() == directory / "kittymux-panefocus.slang"):
                return render(cache[bar["shaders"]], pipeline)
        return saved(pipeline, *args, **kwargs)

    build_glsl._kirx_dir = directory
    build_glsl._kirx_original = saved
    slang.build_custom_shader_pipeline_glsl = build_glsl
    return True


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    build(Path(sys.argv[1]))
