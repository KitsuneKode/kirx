#language slang 2026
import kitty_custom_shader_types;

// Inside the same group only: negative alpha requests the normal sidebar
// shader (including its single-card fallback). Restored before output.
float4 sidebar(float4 color) { return float4(color.rgb, -color.a - 1); }
// Keep columns 0..3 free for the row map and material samples.
float3 sampleField(KittyTextures t, float2 size, int i, int stride) {
    return t.backbuffer.tex.Load(int3(4 + i % stride, int(size.y) - 1 - i / stride, 0)).rgb;
}
float field(KittyTextures t, float2 size, int i, int stride = 4096) {
    float3 c = sampleField(t, size, i, stride);
    return dot(round(c * 15.0), float3(256, 16, 1));
}
float3 stripPixel(KittyTextures t, float2 size, int width, int strip, int y, int x) {
    return t.backbuffer.tex.Load(int3(x % width, int(size.y) - 1 - y - strip * (x / width), 0)).rgb;
}
// The wide atlas encodes the two strokes with its existing grayscale
// ramp. Read them only at an edge, leaving interior tiles on the fast path.
float3 wideLine(KittyTextures t, float2 size, bool active) {
    int base = active ? 82 : 88;
    float3 line;
    for (int j = 0; j < 3; ++j) {
        int x = base + j * 2;
        float hi = t.backbuffer.tex.Load(int3(x, int(size.y) - 1, 0)).r;
        float lo = t.backbuffer.tex.Load(int3(x + 1, int(size.y) - 1, 0)).r;
        float v = (16 * round(hi * 15) + round(lo * 15)) / 255.0;
        line[j] = v <= 0.04045 ? v / 12.92 : pow((v + 0.055) / 1.055, 2.4);
    }
    return line;
}
float3 dimmed(float3 bg, float3 ink) {
    return pow(lerp(pow(max(bg, 0.0), float3(1.0 / 2.2)), pow(max(ink, 0.0), float3(1.0 / 2.2)), 0.70), float3(2.2));
}
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    // The floating reader tags its render rectangle, never a pane's padding.
    bool modal = all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels)
                         - float4(1, 4, 3, 2)) < 0.1);
    float4 box = d.active_window_geometry;
    if (modal && all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw)) return color;
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;

    // Fixed 16 px bottom offset, independent of pane count and header scale.
    uint2 uv = uint2(t.pos * size) >> 3;
    float3 data = t.backbuffer.tex.Load(int3(uv.x, uv.y + 16, 0)).rgb;
    // Interior tiles need only one fetch. Skip gamma conversion for flat fill.
    // Both margins must be non-negative: the map fits the sidebar and
    // this pixel belongs to the terminal. A single comparison avoids branching twice.
    float margin = min(d.central_area.x - 0.125, t.pos.x - d.central_area.x);
    if (margin >= 0 && data.g - data.b > 0.99 && abs(data.r - 0.6333) < 0.05) {
        if (data.r < 0.63 || all(abs(d.background.rgb - color.rgb) < 0.0001)) return color;

        return float4(dimmed(d.background.rgb, color.rgb), color.a);
    }

    if (field(t, size, 0) != 2871) return sidebar(color);
    float4 gap = t.backbuffer.tex.Load(int3(3, int(size.y) - 4, 0));
    gap.rgb /= max(0.001, gap.a);
    float start = field(t, size, 2);
    int width = int(field(t, size, 4));
    int stride = max(1, width - 4);
    if (p.x < d.central_area.x * size.x) {
        if (p.y < 1 || (stride < 82 && p.y < (82 + stride - 1) / stride)) return gap;
        if (p.y >= start && (field(t, size, 40, stride) == 0 || p.y < field(t, size, 42, stride))) return gap;
        return sidebar(color);
    }
    int tile = int(round(data.r * 15.0));

    float h = field(t, size, 3);
    float sc = h / 36.0;
    float n = field(t, size, 1);
    int i = tile - 1;
    // Very narrow bars have no room for tiles. Only those scan rectangles.
    if (field(t, size, 7) == 0) {
        for (i = 0; i < min(8, int(n)); ++i) {
            int j = 8 + 4 * i;
            if (all(p >= float2(field(t, size, j, stride), field(t, size, j + 1, stride))) &&
                all(p < float2(field(t, size, j + 2, stride), field(t, size, j + 3, stride))))
                break;
        }
    }
    if (i < 0 || i >= int(n)) return gap;
    int k = 8 + 4 * i;
    float2 lo = float2(field(t, size, k, stride), field(t, size, k + 1, stride));
    float2 hi = float2(field(t, size, k + 2, stride), field(t, size, k + 3, stride));
    if (any(p < lo) || any(p >= hi)) return gap;
    float2 a = d.active_window_geometry.xy + d.active_window_geometry.zw * 0.5;
    float2 center = float2(a.x, 1.0 - a.y) * size;
    // The low nibble identifies the origin even on a buttonless header.
    int focused = int(field(t, size, 5));
    bool active = modal ? (focused & 15) == i + 1 : all(center > lo) && all(center < hi);
    float4 ink = color;
    float3 bg = d.background.rgb;
    float2 q = p - lo;
    float right = hi.x - p.x;
    if (q.y < h) {
        ink = float4(bg, field(t, size, 6) / 4095.0);
        int segments = int(field(t, size, 40, stride));
        int strip = segments == 0 ? int(h) : int(field(t, size, 41, stride));
        segments = max(1, segments);
        int row = int(q.y) - (int(h) - strip) / 2;
        bool visible = row >= 0 && row < strip;
        int y = int(start) + row;
        if (visible && q.x < width * segments - 2)
            ink.rgb = stripPixel(t, size, width, strip, y + strip * segments * i, int(q.x));
        if (active && focused == i + 1 && right < 140 * sc) {
            if (visible) ink.rgb = stripPixel(t, size, width, strip, y + strip * segments * int(n), int(140 * sc - right));
            // Kitty supplies both the current pointer and the left press origin.
            // No hover callbacks, animation, atlas updates or extra frames.
            float2 m = float2(d.mouse_pos.x, 1 - d.mouse_pos.y) * size;
            float slot = clamp(round((127 - (hi.x - m.x) / sc) / 26), 0.0, 4.0);
            float2 a0 = float2(hi.x - round((138 - 26 * slot) * sc), lo.y + round(7 * sc));
            float2 a1 = float2(hi.x - round((116 - 26 * slot) * sc), lo.y + round(29 * sc));
            if (!modal && d.mouse_pointer_hidden == 0 && all(m >= a0) && all(m < a1) && all(p >= a0) && all(p < a1)) {
                float2 origin = float2(d.mouse_pos.z, 1 - d.mouse_pos.w) * size;
                bool pressed = d.mouse_button_pressed.x > 0.5 && all(origin >= a0) && all(origin < a1);
                float2 edge = max(abs(p - (a0 + a1) * 0.5) - (a1 - a0) * 0.5 + 5 * sc, 0.0);
                float fill = 1 - smoothstep(5 * sc - 0.5, 5 * sc + 0.5, length(edge));
                float3 veil = dot(bg, float3(0.2126, 0.7152, 0.0722)) > 0.4 ? float3(0) : float3(1);
                float3 base = lerp(bg, veil, fill * (pressed ? 0.105 : 0.036));
                ink.rgb = saturate(base + (ink.rgb - bg) * (pressed ? 1.8 : 1.55));
            }
        }
    }
    if (!active) ink.rgb = dimmed(bg, ink.rgb);
    float radius = min(10 * sc, 0.5 * min(hi.x - lo.x, hi.y - lo.y));
    float dist = length(p - clamp(p, lo + radius, hi - radius)) - radius;
    if (dist < -sc - 0.5) return ink;
    float3 line = field(t, size, 40, stride) == 0 ? wideLine(t, size, active)
                                                : sampleField(t, size, active ? 62 : 63, stride);
    ink.rgb = lerp(ink.rgb, line, smoothstep(-sc - 0.5, 0.5 - sc, dist));
    return lerp(ink, gap, smoothstep(-0.5, 0.5, dist));
}
