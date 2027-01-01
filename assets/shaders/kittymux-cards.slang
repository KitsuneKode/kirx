#language slang 2026
import kitty_custom_shader_types;

// Mirrored from kittymux_atlas.CardField and checked by test_cards_encode.
static const int FORMAT_TAG = 0;
static const int PANE_COUNT = 1;
static const int INK_MARGIN = 2;
static const int HEADER_HEIGHT = 3;
static const int BAR_WIDTH = 4;
static const int FOCUSED_PANE = 5;
static const int PANE_OPACITY = 6;
static const int PILL_HEIGHT = 7;
static const int PANE_RECTS = 8;
static const int TITLE_WIDTH = 40;
static const int STRIP_HEIGHT = 41;
static const int BUTTON_WIDTH = 42;
static const int PATH_STARTS = 43;
static const int CONTROL_MASK = 51;
static const int ACTIVE_LINE = 52;
static const int INACTIVE_LINE = 53;
static const int TITLE_INK = 54;
static const int MUTED_INK = 55;
static const int QUIET_INK = 56;
static const int BUTTON_SPAN = 57;
static const int DROP_TARGET = 58;
static const int FOCUS_CLOCK = 59;
static const int FOCUS_WEIGHTS = 62;
static const int PREVIEW_CLOCK = 70;
static const int ZONE_WEIGHTS = 73;
static const int PULSE_CLOCK = 93;
static const int PULSE_TOP = 96;
static const int PULSE_BOTTOM = 97;
static const int PULSE_INK = 98;
static const int PULSE_STRENGTH = 99;
static const int OLD_BANDS = 100;
static const int TARGET_TOP = 109;
static const int TARGET_BOTTOM = 110;
static const int MOTION_FLAGS = 111;

// How far from a cut or the window's edge every pixel is only text: kittymux_atlas.clear_of.
float clearOf(float2 size) { return max(24, size.y / 52); }
// The header ink beside the sidebar's rows is never wider than this: kittymux_atlas.margin_limit.
float marginLimit(float sidebar) { return max(40, sidebar * 4 / 29); }
// Inside the same group only: negative alpha requests the normal sidebar
// shader (including its single-card fallback). Restored before output.
float4 sidebar(float4 color) { return float4(color.rgb, -color.a - 1); }
// Keep columns 0..3 free for the row map and material samples.
float3 sampleField(KittyTextures t, float2 size, int i, int stride) {
    int row = 0;
    if (i >= stride) { row = i / stride; i %= stride; }        // the narrowest rail only: an integer division is slow on a laptop's GPU
    return t.backbuffer.tex.Load(int3(4 + i, int(size.y) - 1 - row, 0)).rgb;
}
float field(KittyTextures t, float2 size, int i, int stride = 4096) {
    float3 c = sampleField(t, size, i, stride);
    return dot(round(c * 15.0), float3(256, 16, 1));
}
// The row map, an entry for 8 rows of pixels. Cuts between the panes there, from the left: 1/1024 of the window, plus 1024 when a
// header, an outline or a corner is somewhere in these rows, plus 2048 when another cut follows. Python: kittymux_atlas.row_map.
float entry(KittyTextures t, float2 size, int band, int k) {
    int y = int(size.y) - 6 - band - k * ((int(size.y) >> 3) - 1);
    return dot(round(t.backbuffer.tex.Load(int3(1, y, 0)).rgb * 15), float3(256, 16, 1));
}
int band(float2 size, float2 p) { return min(int(p.y) >> 3, (int(size.y) >> 3) - 2); }
// Is p only its program's text? `apart`: a cut lies between p and x, so they are in different panes.
bool inside(KittyTextures t, float2 size, float2 p, float x, out bool apart) {
    int y = band(size, p);
    apart = false;
    [ForceUnroll]
    for (int k = 0; k < 8; ++k) {
        float v = entry(t, size, y, k);
        bool more = v >= 2048;
        if (more) v -= 2048;
        if (v >= 1024 || v < 1) return false;
        v *= size.x / 1024;
        if (abs(p.x - v) < clearOf(size)) return false;
        apart = apart || (p.x < v) != (x < v);
        if (!more) break;
        if (k == 2) ++k;
    }
    return true;
}
// The only pane p can be in. Entry 3 has a bit for each pane in these rows, and the panes are numbered from the left.
// 8: none. -1: the map could not hold these rows, try every pane.
int paneAt(KittyTextures t, float2 size, float2 p) {
    int y = band(size, p), panes = int(entry(t, size, y, 3));
    [ForceUnroll]
    for (int k = 0; k < 8; ++k) {
        int v = int(entry(t, size, y, k));
        if (v == 0) return -1;
        if (p.x < float(v & 1023) * size.x / 1024) break;
        panes &= panes - 1;
        if (v < 2048) break;
        if (k == 2) ++k;
    }
    return panes == 0 ? 8 : int(log2(float(panes & -panes)) + 0.5);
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
static const float3 weights = float3(0.2126, 0.7152, 0.0722);
// Faint text and antialiased edges keep their original colour, and so does the
// ground. Leave headroom above 3:1 for 8-bit rounding when dimming stronger ink.
bool faint(float3 bg, float3 ink) {
    float ground = dot(bg, weights) + 0.05;
    float source = dot(ink, weights) + 0.05;
    return max(ground, source) <= 3.15 * min(ground, source);
}
float3 dimmed(float3 bg, float3 ink) {
    if (faint(bg, ink)) return ink;
    float ground = dot(bg, weights) + 0.05;
    float source = dot(ink, weights) + 0.05;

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
// The sidebar's own colour, beside and between the panes.
float4 ground(KittyTextures t, float2 size) {
    float4 gap = t.backbuffer.tex.Load(int3(1, int(size.y) - 5, 0));
    return float4(gap.rgb / max(0.001, gap.a), gap.a);
}
bool hasCards(KittyTextures t, float2 size) { return all(abs(sampleField(t, size, FORMAT_TAG, 4096) * 15 - float3(11, 3, 10)) < 0.5); }
// The floating reader tags its render rectangle, never a pane's padding.
bool reader(KittyCustomShaderData d) {
    return all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels) - float4(1, 4, 3, 2)) < 0.1);
}
float4 paintCards(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 box = d.active_window_geometry, room = d.central_area;
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;
    // Most of a window is settled here, in no read or one: the focused pane's cells, and the ground of the others, are not changed,
    // whether this picture has cards or not. Reads and arithmetic are what a laptop's GPU has least of, at 165 frames a second.
    float2 rim = min(t.pos - room.xy, room.xy + room.zw - t.pos) * size;
    bool own = all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw);
    if (min(rim.x, rim.y) > clearOf(size)) {
        // The active render rectangle contains only terminal cells (reshape
        // keeps the header, outline and padding outside it), or the floating
        // reader. Neither is dimmed.
        if (own) return color;
        bool apart;
        if (inside(t, size, p, (box.x + box.z * 0.5) * size.x, apart)) {
            if (faint(d.background.rgb, color.rgb)) return color;
            // Another pane's text. Nothing but cells is this far from the focused ones in the same pane. Not with a floating
            // reader, which tags the padding: that is rare and takes the long way.
            if ((apart || any(max(box.xy - t.pos, t.pos - box.xy - box.zw) * size > 120)) &&
                !reader(d) && hasCards(t, size))
                return float4(dimmed(d.background.rgb, color.rgb), color.a);
        }
    } else {
        float ink = marginLimit(room.x * size.x);
        if (rim.x < -ink && p.x > ink && p.y > 4) return sidebar(color);
    }
    if (!hasCards(t, size)) return sidebar(color);
    if (own) return color;
    bool modal = reader(d);
    if (p.x < room.x * size.x) {
        int width = int(field(t, size, BAR_WIDTH));
        int margin = int(field(t, size, INK_MARGIN));
        if (p.y < 4 || p.x < margin || p.x >= width - margin)
            return ground(t, size);
        return sidebar(color);
    }
    // The row map never marks the strip as cells. Keep the painted pills
    // before paneAt would turn the empty area below the grid into ground.
    if (p.y >= size.y - field(t, size, PILL_HEIGHT)) return color;
    // The fields take a second row only in the narrowest rail.
    int stride = room.x * size.x > 80 ? 4096 : max(1, int(field(t, size, BAR_WIDTH)) - 4);
    float h = field(t, size, HEADER_HEIGHT);
    float sc = h / 36.0;
    int i = paneAt(t, size, p);
    float2 lo = float2(0), hi = float2(0);
    for (int j = max(0, i); j < 8; ++j) {
        int k = PANE_RECTS + 4 * j;
        lo = float2(field(t, size, k, stride), field(t, size, k + 1, stride));
        hi = float2(field(t, size, k + 2, stride), field(t, size, k + 3, stride));
        if (i < 0 && all(p >= lo) && all(p < hi)) i = j;
        if (i >= 0) break;
    }
    if (i < 0 || any(p < lo) || any(p >= hi)) return ground(t, size);
    float2 a = d.active_window_geometry.xy + d.active_window_geometry.zw * 0.5;
    float2 center = float2(a.x, 1.0 - a.y) * size;
    // The low nibble identifies the origin even on a buttonless header.
    bool active = modal ? (int(field(t, size, FOCUSED_PANE)) & 15) == i + 1 : all(center > lo) && all(center < hi);
    float4 ink = color;
    float3 bg = d.background.rgb;
    float2 q = p - lo;
    float right = hi.x - p.x;
    if (q.y < h) {
        ink = float4(bg, field(t, size, PANE_OPACITY) / 4095.0);
        int title = int(field(t, size, TITLE_WIDTH, stride));
        int strip = int(field(t, size, STRIP_HEIGHT, stride));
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
                index = int(field(t, size, PANE_COUNT)) * title * strip + row * int(field(t, size, BUTTON_WIDTH, stride)) + int(slotX * 22 * sc + local);
            float mask = button && (local < 0 || local >= 22 * sc || slotX >= (span - 10) / 26) ? 0 : coverage(t, size, int(field(t, size, BAR_WIDTH)), int(field(t, size, INK_MARGIN)), index, modal, box);
            bool muted = button || q.x >= field(t, size, PATH_STARTS + i, stride);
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
    return lerp(ink, ground(t, size), smoothstep(-0.5, 0.5, dist));
}

// Compose after the normal colour, including every fast return for terminal
// cells. A drag needs only the destination rectangle, never a second pane scan.
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 ink = paintCards(color, t, d);
    if (d.mouse_button_pressed.x < 0.5 || ink.a < 0) return ink;
    float2 size = float2(d.viewport_size_pixels);
    if (!hasCards(t, size)) return ink;
    int stride = max(1, int(field(t, size, BAR_WIDTH)) - 4);
    int preview = int(field(t, size, DROP_TARGET, stride));
    int i = (preview >> 3) - 1;
    if (i < 0 || i >= 8) return ink;
    int k = PANE_RECTS + 4 * i;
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
    float sc = field(t, size, HEADER_HEIGHT) / 36.0;
    float2 halfSize = (high - low) * 0.5;
    float rad = min(10 * sc, min(halfSize.x, halfSize.y));
    float2 delta = abs(p - (low + high) * 0.5) - halfSize + rad + 3 * sc;
    float outline = length(max(delta, 0.0)) + min(max(delta.x, delta.y), 0.0) - rad;
    float weight = (1 - smoothstep(-0.5, 0.5, outline)) * (0.053 + 0.757 * smoothstep(-2 * sc, -sc, outline));
    // Mix in display space so dark and light ground get the same quiet lift.
    float3 base = pow(max(ink.rgb, 0.0), float3(1.0 / 2.2));
    float3 tint = pow(sampleField(t, size, TITLE_INK, stride), float3(1.0 / 2.2));
    ink.rgb = pow(lerp(base, tint, weight), float3(2.2));
    return ink;
}
