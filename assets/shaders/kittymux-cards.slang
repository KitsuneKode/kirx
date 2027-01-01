#language slang 2026
import kitty_custom_shader_types;

// Mirrored from kittymux_atlas.CardField and checked by test_cards_encode.
static const int CONTROL_MASK = 51;
static const int ACTIVE_LINE = 52;
static const int INACTIVE_LINE = 53;
static const int TITLE_INK = 54;
static const int MUTED_INK = 55;
static const int DROP_ACCENT = 56;
static const int BUTTON_SPAN = 57;
static const int DROP_TARGET = 58;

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
// Each header is an A8 coverage mask. Read down R, G, B in turn,
// first in the left margin, then the right. No filtered texture reads.
float coverage(KittyTextures t, float2 size, int width, int margin, int sampleIndex, bool modal, float4 box) {
    int halfHeight = (int(size.y) - 4) / 2;
    int run = sampleIndex / halfHeight;
    int block = run / 3;
    int x = 2 + block / 2;
    int y = int(size.y) - 5 - sampleIndex % halfHeight;
    if (x >= margin) {
        x = width - margin + block - 2 * (margin - 2);
        float2 pos = (float2(x, y) + 0.5) / size;
        if (modal && all(pos >= box.xy) && all(pos < box.xy + box.zw)) y -= halfHeight;
    } else if (block % 2 == 1) {
        y -= halfHeight;
    }
    return t.backbuffer.tex.Load(int3(x, y, 0))[run % 3];
}
float3 dimmed(float3 bg, float3 ink) {
    if (all(abs(bg - ink) < 0.0001)) return ink;
    float3 weights = float3(0.2126, 0.7152, 0.0722);
    float ground = dot(bg, weights) + 0.05;
    float source = dot(ink, weights) + 0.05;
    // Faint text and antialiased edges keep their original colour. Leave
    // headroom above 3:1 for 8-bit rounding when dimming stronger ink.
    if (max(ground, source) <= 3.15 * min(ground, source)) return ink;

    float3 soft = pow(lerp(pow(max(bg, 0.0), float3(1.0 / 2.2)), pow(max(ink, 0.0), float3(1.0 / 2.2)), 0.70), float3(2.2));
    float result = dot(soft, weights) + 0.05;
    // Interpolate in linear light only as far as the luminance bound.
    // For dissimilar hues the gamma-space mix can even increase contrast.
    bool bright = source > ground;
    if (bright ? result >= source : result <= source) return ink;
    float limit = bright ? 3.15 * ground : ground / 3.15;
    if (bright ? result < limit : result > limit)
        return lerp(ink, soft, (limit - source) / (result - source));
    return soft;
}
bool hasCards(KittyTextures t, float2 size) { return field(t, size, 0) == 2873; }
float4 paintCards(float4 color, KittyTextures t, KittyCustomShaderData d) {
    // The floating reader tags its render rectangle, never a pane's padding.
    bool modal = all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels)
                         - float4(1, 4, 3, 2)) < 0.1);
    float4 box = d.active_window_geometry;
    if (modal && all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw)) return color;
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;

    if (!hasCards(t, size)) return sidebar(color);
    float4 gap = t.backbuffer.tex.Load(int3(1, int(size.y) - 5, 0));
    gap.rgb /= max(0.001, gap.a);
    int width = int(field(t, size, 4));
    int stride = max(1, width - 4);
    int margin = int(field(t, size, 2));
    int tiles = int(field(t, size, 7));
    if (p.x < d.central_area.x * size.x) {
        if (p.y < 4 || p.y >= size.y - tiles || (p.x >= 2 && p.x < margin) || p.x >= width - margin)
            return gap;
        return sidebar(color);
    }
    float h = field(t, size, 3);
    float sc = h / 36.0;
    int n = int(field(t, size, 1));
    int i = -1;
    if (tiles > 0) {
        // The bottom inset holds only complete 32 px tiles. Partial
        // tiles and narrow rails use the exact same rectangle test.
        int pitch = max(1, width - 2 * margin);
        int index = (int(p.y) >> 5) * ((int(size.x) + 31) >> 5) + (int(p.x) >> 5);
        i = int(round(t.backbuffer.tex.Load(int3(margin + index % pitch, index / pitch, 0)).r * 15)) - 1;
    }
    if (i < 0) {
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
        int title = int(field(t, size, 40, stride));
        int strip = int(field(t, size, 41, stride));
        int row = int(q.y) - (int(h) - strip) / 2;
        float2 m = float2(d.mouse_pos.x, 1 - d.mouse_pos.y) * size;
        bool over = !modal && d.mouse_pointer_hidden == 0 && all(m >= lo) && m.x < hi.x && m.y < lo.y + h;
        float span = field(t, size, BUTTON_SPAN, stride);
        bool button = (active || over) && (int(field(t, size, CONTROL_MASK, stride)) & (1 << i)) != 0 && right < span * sc;
        if (row >= 0 && row < strip && (button || q.x < title)) {
            int index = (i * strip + row) * title + int(q.x);
            // Omit inter-button space in the atlas. Six glyphs still fit
            // the original 140 px strip on the smallest rail.
            float sampleX = span * sc - right;
            float slotX = floor(sampleX / (26 * sc));
            float local = sampleX - (slotX * 26 + 2) * sc;
            if (button)
                index = n * title * strip + row * int(field(t, size, 42, stride)) + int(slotX * 22 * sc + local);
            float mask = button && (local < 0 || local >= 22 * sc || slotX >= (span - 10) / 26) ? 0 : coverage(t, size, width, margin, index, modal, box);
            bool muted = button || q.x >= field(t, size, 43 + i, stride);
            ink.rgb = lerp(bg, sampleField(t, size, muted ? MUTED_INK : TITLE_INK, stride), mask);
        }
        if (button) {
            // Kitty supplies both the current pointer and the left press origin.
            // No hover callbacks, animation, atlas updates or extra frames.
            float slot = clamp(round((span - 13 - (hi.x - m.x) / sc) / 26), 0.0, (span - 36) / 26);
            float2 a0 = float2(hi.x - round((span - 2 - 26 * slot) * sc), lo.y + round(7 * sc));
            float2 a1 = float2(hi.x - round((span - 24 - 26 * slot) * sc), lo.y + round(29 * sc));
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
    // Integral bounds and whole device pixels at both edges of the stroke.
    float stroke = max(1.0, round(sc * (active ? 1.5 : 0.75)));
    if (dist < -stroke - 0.5) return ink;
    float3 line = sampleField(t, size, active ? ACTIVE_LINE : INACTIVE_LINE, stride);
    ink.rgb = lerp(ink.rgb, line, smoothstep(-stroke - 0.5, 0.5 - stroke, dist));
    return lerp(ink, gap, smoothstep(-0.5, 0.5, dist));
}

// Compose after the normal colour, including every fast return for terminal
// cells. A drag needs only the destination rectangle, never a second pane scan.
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 ink = paintCards(color, t, d);
    if (d.mouse_button_pressed.x < 0.5 || ink.a < 0) return ink;
    float2 size = float2(d.viewport_size_pixels);
    if (!hasCards(t, size)) return ink;
    int stride = max(1, int(field(t, size, 4)) - 4);
    int preview = int(field(t, size, DROP_TARGET, stride));
    int i = (preview >> 3) - 1;
    if (i < 0 || i >= 8) return ink;
    int k = 8 + 4 * i;
    float2 low = float2(field(t, size, k, stride), field(t, size, k + 1, stride));
    float2 high = float2(field(t, size, k + 2, stride), field(t, size, k + 3, stride));
    int edge = preview & 7;
    float2 mid = round((low + high) * 0.5);
    if (edge == 1) high.x = mid.x;
    if (edge == 2) low.x = mid.x;
    if (edge == 3) high.y = mid.y;
    if (edge == 4) low.y = mid.y;
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;
    if (any(p < low) || any(p >= high)) return ink;
    float sc = field(t, size, 3) / 36.0;
    float2 halfSize = (high - low) * 0.5;
    float rad = min(10 * sc, min(halfSize.x, halfSize.y));
    float2 delta = abs(p - (low + high) * 0.5) - halfSize + rad + 3 * sc;
    float outline = length(max(delta, 0.0)) + min(max(delta.x, delta.y), 0.0) - rad;
    float weight = (1 - smoothstep(-0.5, 0.5, outline)) * (0.053 + 0.757 * smoothstep(-2 * sc, -sc, outline));
    ink.rgb = lerp(ink.rgb, sampleField(t, size, DROP_ACCENT, stride), weight);
    return ink;
}
