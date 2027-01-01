#language slang 2026
import kitty_custom_shader_types;

// Only the reader's actual bounds change. Never scale or resample glyphs.
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 box = d.active_window_geometry;
    bool modal = all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels)
                         - float4(1, 4, 3, 2)) < 0.1);
    if (!modal || any(t.pos < box.xy) || any(t.pos >= box.xy + box.zw)) return color;
    // The card's text and its background arrive together at full contrast.
    // Only the outer padding fades over the previous picture.
    float2 inset = min(t.pos - box.xy, box.xy + box.zw - t.pos) * float2(d.viewport_size_pixels);
    if (min(inset.x, inset.y) >= 6) return color;
    float4 before = t.persist.tex.Load(int3(int2(t.pos * float2(d.viewport_size_pixels)), 0));
    float u = 1 - t.animation_progress;
    float4 blend = lerp(float4(color.rgb * color.a, color.a), before, u*u*u);
    return float4(blend.rgb / max(0.001, blend.a), blend.a);
}
