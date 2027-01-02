"""Cache only kirX's exact shader pipelines. Kitty still links GLSL on the actual GPU."""
import json
from pathlib import Path

DIR = Path(__file__).resolve().parents[1] / "assets/shaders"
NAMES = ("kittymux-pxbar", "kittymux-pxbar-cards")
MAX_BYTES = 1 << 20                     # a cache is under 200 KB, and enable() runs on kitty's main thread


def build(output):
    from kitty.constants import version
    from kitty.shaders import slang
    for name in NAMES:
        pipeline = slang.parse_pipeline(str(DIR / (name + ".pipeline")))
        vertex, fragment, metadata = slang.build_custom_shader_pipeline_glsl(pipeline)
        del metadata["pipeline"]
        data = [list(version), vertex, fragment, metadata]
        (output / (name + ".glsl.json")).write_text(json.dumps(data, separators=(",", ":")))


def enable(directory):
    """Install once, delegating other pipelines and cache requests unchanged."""
    from kitty.constants import version
    from kitty.shaders import slang
    # A geninclude can belong to a new tree before kitty refreshes modules.
    # Capture that tree in the wrapper and avoid stacking wrappers on reload.
    directory = Path(directory).resolve()
    saved = slang.build_custom_shader_pipeline_glsl
    if getattr(saved, "_kirx_dir", None) == directory:
        return True
    saved = getattr(saved, "_kirx_original", saved)
    cache = []
    for name in NAMES:
        with open(directory / (name + ".glsl.json"), "rb") as f:
            raw = f.read(MAX_BYTES + 1)
        if len(raw) > MAX_BYTES:
            return False
        data = json.loads(raw)
        if tuple(data[0]) != tuple(version):
            return False
        cache.append((slang.parse_pipeline(str(directory / (name + ".pipeline"))), data))

    def build_glsl(pipeline, *args, **kwargs):
        if not args and not kwargs:
            for shipped, (_, vertex, fragment, metadata) in cache:
                if pipeline == shipped:                     # with a shader of your own beside it, it is another program
                    return vertex, fragment, dict(metadata, pipeline=pipeline)
        return saved(pipeline, *args, **kwargs)

    build_glsl._kirx_dir = directory
    build_glsl._kirx_original = saved
    slang.build_custom_shader_pipeline_glsl = build_glsl
    return True


if __name__ == "__main__":
    import sys
    sys.path.insert(0, str(Path(__file__).resolve().parent))
    build(Path(sys.argv[1]))
