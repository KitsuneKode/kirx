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
float elapsed(KittyTextures t, KittyCustomShaderData d, float2 size, int stride, int key) {
    int start = int(field(t, size, key, stride)) * 4096 + int(field(t, size, key+1, stride));
    int seconds = int(d.timestamp_seconds) - start;
    if (seconds > 1 || seconds < 0) return 1;
    return max(0.0, float(seconds) + d.timestamp_fraction - field(t, size, key+2, stride) / 4096.0);
}
float remaining(float age, float duration) {
    float u = saturate(1 - age / duration);
    return u*u*u;
}
float pulse(float age, float initial) {
    return (1 - (1-initial) * remaining(age, .045)) * remaining(max(0.0, age - .045), .155);
}
// Match Cairo and hover: opacity is in display space. A linear-light
// mix can turn a small lift into a bright outline on dark themes.
float3 lift(float3 base, float3 fg, float amount) {
    float3 a = pow(max(base, 0.0), float3(1.0 / 2.2));
    float3 b = pow(max(fg, 0.0), float3(1.0 / 2.2));
    return pow(lerp(a, b, saturate(amount)), float3(2.2));
}
float band(float2 p, float width, float margin, float top, float bottom, float inset = 0) {
    if (p.y < top || p.y >= bottom) return 0;
    float radius = min(7.0, (bottom-top)*.5);
    float2 q = abs(p - float2(width, top + bottom)*.5) - float2(width*.5-max(8.0, margin), (bottom-top)*.5) + radius + inset;
    return 1 - smoothstep(radius-.5, radius+.5, length(max(q, 0.0)));
}
float target(KittyTextures t, float2 size, int stride, float2 p, int width, int margin, int key) {
    float top = field(t, size, key, stride), bottom = field(t, size, key+1, stride);
    float outer = band(p, width, margin, top, bottom);
    if (bottom-top < 8) return outer;
    return .24 * (outer - band(p, width, margin, top, bottom, 2));
}
float highlight(float2 p, float2 lo, float2 hi, float radius, float sc, int edge) {
    float2 mid = round((lo + hi) * 0.5);
    if (edge == 1) hi.x = mid.x;
    if (edge == 2) lo.x = mid.x;
    if (edge == 3) hi.y = mid.y;
    if (edge == 4) lo.y = mid.y;
    float2 halfSize = (hi - lo) * 0.5;
    float rad = min(radius, min(halfSize.x, halfSize.y));
    float2 delta = abs(p - (lo + hi) * 0.5) - halfSize + rad + 3 * sc;
    float outline = length(max(delta, 0.0)) + min(max(delta.x, delta.y), 0.0) - rad;
    return (1 - smoothstep(-0.5, 0.5, outline)) * (0.053 + 0.757 * smoothstep(-2 * sc, -sc, outline));
}
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    // The floating reader tags its render rectangle, never a pane's padding.
    bool modal = all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels)
                         - float4(1, 4, 3, 2)) < 0.1);
    float4 box = d.active_window_geometry;
    if (modal && all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw)) return color;
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;

    if (field(t, size, 0) != 2871) return sidebar(color);
    float4 gap = t.backbuffer.tex.Load(int3(1, int(size.y) - 5, 0));
    gap.rgb /= max(0.001, gap.a);
    int width = int(field(t, size, 4));
    int stride = max(1, width - 4);
    int margin = int(field(t, size, 2));
    int tiles = int(field(t, size, 7));
    int flags = int(field(t, size, 111, stride));
    if (p.x < d.central_area.x * size.x) {
        if (p.y < 4 || p.y >= size.y - tiles || (p.x >= 2 && p.x < margin) || p.x >= width - margin)
            return gap;
        if (flags == 0) return sidebar(color);
        float top = field(t, size, 96, stride), bottom = field(t, size, 97, stride);
        float glow = 0;
        if ((flags & 4) != 0 && p.y >= top && p.y < bottom) {
            float amount = pulse(elapsed(t, d, size, stride, 93), field(t, size, 99, stride)/4095);
            // Leave the entire text line, state and tile at their original
            // contrast. Only the rounded rim catches the light.
            float rim = band(p, width, margin, top, bottom) - band(p, width, margin, top, bottom, 2);
            float3 tint = sampleField(t, size, 56, stride);
            if (amount * rim > 0)
                color.rgb = (flags & 16) != 0 ? lerp(color.rgb, tint, rim * amount * .42)
                                               : lift(color.rgb, tint, rim * amount * .11);
        }
        if ((flags & 2) != 0) {
            float old = remaining(elapsed(t, d, size, stride, 70), .080);
            glow += (1-old) * target(t, size, stride, p, width, margin, 109);
            if (old > 0) {
                for (int j = 100; j < 109; j += 3)
                    glow += old * field(t, size, j+2, stride) / 4095 * target(t, size, stride, p, width, margin, j);
            }
        }
        if (glow > 0) color.rgb = lift(color.rgb, sampleField(t, size, 54, stride), glow);
        // While dragging, the row is a drop target. Do not paint a close
        // cross and its opaque cover over the highlight. Keep column 0 masked.
        return (flags & 8) != 0 && p.x >= 1 ? color : sidebar(color);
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
        float span = field(t, size, 57, stride);
        bool button = (active || over) && (int(field(t, size, 51, stride)) & (1 << i)) != 0 && right < span * sc;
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
            ink.rgb = lerp(bg, sampleField(t, size, muted ? 55 : 54, stride), mask);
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
    float amount = active ? 1.0 : 0.0;
    float fade = (flags & 1) != 0 ? remaining(elapsed(t, d, size, stride, 59), .120) : 0;
    if (fade > 0) amount = lerp(amount, field(t, size, 62+i, stride) / 4095.0, fade);
    if (amount < 1) ink.rgb = lerp(dimmed(bg, ink.rgb), ink.rgb, amount);
    float radius = min(10 * sc, 0.5 * min(hi.x - lo.x, hi.y - lo.y));
    float dist = length(p - clamp(p, lo + radius, hi - radius)) - radius;
    // Integral bounds and whole device pixels at both edges of the stroke.
    int preview = int(field(t, size, 58, stride));
    float prior = (flags & 2) != 0 ? remaining(elapsed(t, d, size, stride, 70), .080) : 0;
    float weight = 0;
    if ((preview >> 3) == i + 1)
        weight = (1-prior) * highlight(p, lo, hi, radius, sc, preview & 7);
    if (prior > 0) {
        for (int edge = 1; edge <= 5; ++edge) {
            int j = i*5 + edge-1;
            int packed = int(field(t, size, 73+j/2, stride));
            float old = float((packed >> (6*(j%2))) & 63) / 63;
            if (old > 0) weight += prior * old * highlight(p, lo, hi, radius, sc, edge);
        }
    }
    if ((flags & 4) != 0 && int(field(t, size, 98, stride)) == i+1) {
        // A landing stays in the gutter, clear of the terminal grid.
        float rim = smoothstep(-6 * sc, -4 * sc, dist);
        weight += remaining(elapsed(t, d, size, stride, 93), .200) * .18 * rim;
    }
    if (weight > 0) ink.rgb = lift(ink.rgb, sampleField(t, size, 54, stride), weight);
    float thick = max(1.0, round(sc * 1.5));
    float thin = max(1.0, round(sc * .75));
    if (dist < -thick - 0.5) return ink;
    float3 quiet = lerp(ink.rgb, sampleField(t, size, 53, stride), smoothstep(-thin-.5, .5-thin, dist));
    float3 bright = lerp(ink.rgb, sampleField(t, size, 52, stride), smoothstep(-thick-.5, .5-thick, dist));
    ink.rgb = lerp(quiet, bright, amount);
    return lerp(ink, gap, smoothstep(-0.5, 0.5, dist));
}
