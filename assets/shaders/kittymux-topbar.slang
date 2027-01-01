#language slang 2026
// Decode six pixels in the outer margin. Hover changes no Python state or PNG.
import kitty_custom_shader_types;

float field(KittyTextures t, float2 pixel, float edge, int i) {
    float3 c = t.backbuffer.tex.Load(int3(i, int(edge / pixel.y), 0)).rgb;
    return dot(round(saturate(c) * 15), float3(256, 16, 1));
}

public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 a = d.central_area;
    bool bottom = a.y > 0.001;
    float height = bottom ? a.y : 1.0 - a.w;
    float2 size = float2(d.viewport_size_pixels);
    float2 pos = float2(t.pos.x, bottom ? t.pos.y : 1.0 - t.pos.y);
    if (pos.y >= height || height * size.y < 20) return color;
    float2 pixel = 1.0 / size;
    float edge = bottom ? pixel.y * 0.5 : 1.0 - pixel.y * 0.5;
    if (field(t, pixel, edge, 0) != 2675) return color;
    if (pos.y < pixel.y && pos.x < 6 * pixel.x) {
        float4 bg = t.backbuffer.Sample(float2(7.5 * pixel.x, edge));
        return float4(bg.rgb / max(bg.a, 0.001), bg.a);
    }
    if (d.active_window_padding.x > 1) return color;
    float2 mouse = float2(d.mouse_pos.x, bottom ? d.mouse_pos.y : 1.0 - d.mouse_pos.y);
    if (mouse.y < 0 || mouse.y >= height || d.mouse_pointer_hidden != 0) return color;
    float scale = field(t, pixel, edge, 1) / 256.0;
    float start = field(t, pixel, edge, 2);
    float step = field(t, pixel, edge, 3) * 0.25;
    float count = field(t, pixel, edge, 4);
    float active = field(t, pixel, edge, 5);
    if (scale <= 0 || step < 1) return color;
    float x = mouse.x * size.x;
    float i = floor((x - start) / step);
    bool tab = i >= 0 && i < count;
    float cx = start + (i + 0.5) * step;
    if (!tab) {
        float right = size.x - 6 * scale;
        float n = floor((right - x) / (30 * scale));
        cx = n >= 0 && n < 3 ? right - (n + 0.5) * 30 * scale : 21 * scale;
        if (abs(cx - x) > 15 * scale) return color;
    }
    float2 local = (pos * size - float2(cx, height * size.y * 0.5)) / scale;
    float halfWidth = tab ? step * 0.5 / scale : 15;
    float2 q = abs(local) - float2(halfWidth - 10, 6);
    float band = saturate(9.5 - length(max(q, 0.0)));
    float lift = d.mouse_button_pressed.x > 0.5 ? 0.10 : 0.055;
    float3 ink = sqrt(max(d.foreground.rgb, float3(0.0)));
    float3 raised = lerp(sqrt(max(color.rgb, float3(0.0))), ink, lift * band);
    color.rgb = raised * raised;
    if (tab && i + 1 != active) {
        float2 v = abs(local - float2(halfWidth - 12, 0));
        float crossInk = saturate(1.6 - abs(v.x - v.y)) * saturate(4.0 - max(v.x, v.y));
        color.rgb = lerp(color.rgb, d.foreground.rgb, 0.8 * crossInk);
    }
    return color;
}
