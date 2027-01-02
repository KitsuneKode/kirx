#language slang 2026
import kitty_custom_shader_types;

// How far from a cut or the window's edge every pixel is only text: kittymux_atlas.clear_of.
float clearOf(float2 size) { return max(24, size.y / 52); }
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
// What the row map says about p: only its program's text is here; a cut lies between p and x, so they are in different panes; and
// how many of the panes in these rows are left of p. Entries after the first cut to the right of p are not read.
// -1: the map could not hold these rows, and every pane has to be tried.
struct Place { bool text; bool apart; int before; };
Place place(KittyTextures t, float2 size, int y, float2 p, float x) {
    Place at = { true, false, 0 };
    float clear = clearOf(size);
    [ForceUnroll]
    for (int k = 0; k < 8; ++k) {
        int v = int(entry(t, size, y, k));
        if (v == 0) return { false, false, -1 };
        float cut = float(v & 1023) * size.x / 1024;
        if ((v & 1024) != 0 || abs(p.x - cut) < clear) at.text = false;
        if ((p.x < cut) != (x < cut)) at.apart = true;
        if (p.x < cut) break;
        ++at.before;
        if (v < 2048) break;
        if (k == 2) ++k;
    }
    return at;
}
// The pane with so many to its left. Entry 3 has a bit for each pane in these rows, and the panes are numbered from the left. 8: none.
int paneAt(KittyTextures t, float2 size, int y, int before) {
    int panes = int(entry(t, size, y, 3));
    [ForceUnroll]
    for (int k = 0; k < 7; ++k) if (k < before) panes &= panes - 1;
    return panes == 0 ? 8 : int(log2(float(panes & -panes)) + 0.5);
}
// Each header is an A8 coverage mask. Read down R, G, B in turn,
// first in the left margin, then the right. No filtered texture reads.
// Whole-number divisions are done in floats (exact here, and an integer division is many times slower on a laptop's GPU).
int over(int a, int b) { return int((float(a) + 0.5) / float(b)); }
float coverage(KittyTextures t, float2 size, int width, int margin, int sampleIndex, bool modal, float4 box) {
    int halfHeight = (int(size.y) - 4) >> 1;
    int run = over(sampleIndex, halfHeight);
    int block = over(run, 3);
    int x = 2 + (block >> 1);
    int y = int(size.y) - 5 - (sampleIndex - run * halfHeight);
    if (x >= margin) {
        x = width - margin + block - 2 * (margin - 2);
        float2 pos = (float2(x, y) + 0.5) / size;
        if (modal && all(pos >= box.xy) && all(pos < box.xy + box.zw)) y -= halfHeight;
    } else if ((block & 1) == 1) {
        y -= halfHeight;
    }
    return t.backbuffer.tex.Load(int3(x, y, 0))[run - 3 * block];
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
bool hasCards(KittyTextures t, float2 size) { return all(abs(sampleField(t, size, 0, 4096) * 15 - float3(11, 3, 8)) < 0.5); }
// The floating reader tags its render rectangle, never a pane's padding.
bool reader(KittyCustomShaderData d) {
    return all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels) - float4(1, 4, 3, 2)) < 0.1);
}
static const bool STORE = false;     // the group that runs only when a header, an outline or the focus moved: it keeps what it finds
// What a pixel shows: `add`, plus `keep` of the terminal's own colour there, which is muted first when `dim`. keep < 0: not ours.
struct Layer { float3 add; float a; float keep; bool dim; };
static const Layer LEFT = { float3(0), 0, -1, false };
Layer constant(float4 c) { return { c.rgb, c.a, 0, false }; }
// Every pixel the slow way.
Layer drawn(float4 color, KittyTextures t, KittyCustomShaderData d, float2 size, float2 p) {
    float4 box = d.active_window_geometry, room = d.central_area;
    int y = band(size, p);
    if (!hasCards(t, size)) return LEFT;
    bool modal = reader(d);
    if (p.x < room.x * size.x) {
        int width = int(field(t, size, 4));
        int margin = int(field(t, size, 2));
        if (p.y < 4 || p.x < margin || p.x >= width - margin)
            return constant(ground(t, size));
        return LEFT;
    }
    // The fields take a second row only in the narrowest rail.
    int stride = room.x * size.x > 80 ? 4096 : max(1, int(field(t, size, 4)) - 4);
    float h = field(t, size, 3);
    float sc = h / 36.0;
    Place at = place(t, size, y, p, 0);
    int i = at.before < 0 ? -1 : paneAt(t, size, y, at.before);
    float2 lo = float2(0), hi = float2(0);
    for (int j = max(0, i); j < 8; ++j) {
        int k = 8 + 4 * j;
        lo = float2(field(t, size, k, stride), field(t, size, k + 1, stride));
        hi = float2(field(t, size, k + 2, stride), field(t, size, k + 3, stride));
        if (i < 0 && all(p >= lo) && all(p < hi)) i = j;
        if (i >= 0) break;
    }
    if (i < 0 || any(p < lo) || any(p >= hi)) return constant(ground(t, size));
    float2 a = d.active_window_geometry.xy + d.active_window_geometry.zw * 0.5;
    float2 center = float2(a.x, 1.0 - a.y) * size;
    // The low nibble identifies the origin even on a buttonless header.
    bool active = modal ? (int(field(t, size, 5)) & 15) == i + 1 : all(center > lo) && all(center < hi);
    Layer ink = { float3(0), color.a, 1, !active };
    float3 bg = d.background.rgb;
    float2 q = p - lo;
    float right = hi.x - p.x;
    if (q.y < h) {
        ink = { bg, field(t, size, 6) / 4095.0, 0, false };
        int title = int(field(t, size, 40, stride));
        int strip = int(field(t, size, 41, stride));
        int row = int(q.y) - (int(h) - strip) / 2;
        bool button = active && right < 140 * sc && int(field(t, size, 5)) == i + 1;
        if (row >= 0 && row < strip && (button || q.x < title)) {
            int index = (i * strip + row) * title + int(q.x);
            if (button)
                index = int(field(t, size, 1)) * title * strip + row * int(field(t, size, 42, stride)) + int(140 * sc - right);
            float mask = coverage(t, size, int(field(t, size, 4)), int(field(t, size, 2)), index, modal, box);
            bool muted = button || q.x >= field(t, size, 43 + i, stride);
            ink.add = lerp(bg, sampleField(t, size, muted ? 55 : 54, stride), mask);
        }
        if (!active) ink.add = dimmed(bg, ink.add);
    }
    float radius = min(10 * sc, 0.5 * min(hi.x - lo.x, hi.y - lo.y));
    float dist = length(p - clamp(p, lo + radius, hi - radius)) - radius;
    // Integral bounds and whole device pixels at both edges of the stroke.
    float stroke = max(1.0, round(sc * (active ? 1.5 : 0.75)));
    if (dist < -stroke - 0.5) return ink;
    float s = smoothstep(-stroke - 0.5, 0.5 - stroke, dist), o = smoothstep(-0.5, 0.5, dist);
    float4 outside = ground(t, size);
    ink.add = lerp(lerp(ink.add, sampleField(t, size, active ? 52 : 53, stride), s), outside.rgb, o);
    ink.keep *= (1 - s) * (1 - o);
    ink.a = lerp(ink.a, outside.a, o);
    return ink;
}
// The header button under the pointer. Kitty supplies both the current pointer and the left press origin.
// No hover callbacks, animation, atlas updates or extra frames.
float3 lit(float3 ink, KittyTextures t, KittyCustomShaderData d, float2 size, float2 p, float2 m) {
    int i = int(field(t, size, 5)) - 1;
    if (i < 0 || i > 7 || reader(d)) return ink;             // no room for buttons, or the floating reader is up
    int stride = d.central_area.x * size.x > 80 ? 4096 : max(1, int(field(t, size, 4)) - 4);
    float top = field(t, size, 9 + 4 * i, stride), end = field(t, size, 10 + 4 * i, stride), sc = field(t, size, 3) / 36.0;
    float slot = clamp(round((127 - (end - m.x) / sc) / 26), 0.0, 4.0);
    float2 a0 = float2(end - round((138 - 26 * slot) * sc), top + round(7 * sc));
    float2 a1 = float2(end - round((116 - 26 * slot) * sc), top + round(29 * sc));
    if (any(m < a0) || any(m >= a1) || any(p < a0) || any(p >= a1)) return ink;
    float2 origin = float2(d.mouse_pos.z, 1 - d.mouse_pos.w) * size;
    bool pressed = d.mouse_button_pressed.x > 0.5 && all(origin >= a0) && all(origin < a1);
    float2 edge = max(abs(p - (a0 + a1) * 0.5) - (a1 - a0) * 0.5 + 5 * sc, 0.0);
    float fill = 1 - smoothstep(5 * sc - 0.5, 5 * sc + 0.5, length(edge));
    float3 bg = d.background.rgb;
    float3 veil = dot(bg, weights) > 0.4 ? float3(0) : float3(1);
    float3 base = lerp(bg, veil, fill * (pressed ? 0.105 : 0.036));
    return saturate(base + (ink - bg) * (pressed ? 1.8 : 1.55));
}
// kitty gives each window a part of one texture that grows with the largest window, and then it starts again with anything in it.
// A kept pixel carries this, so that one from before is not taken for ours.
float mark(KittyCustomShaderData d) { return 0.1 + 0.8 * frac(dot(d.src_rect, float4(0, 577.3, 911.7, 0))); }
// A Layer as it comes back from the kept texture. The frame that shows a change goes through this too, so that nothing moves by a
// step of 255 when the kept one takes over.
Layer rounded(Layer l, float3 color, float3 bg) {
    if (l.keep < 0) return l;
    if (l.keep > 0 && l.keep < 1) {
        float part = floor(l.keep * 127) / 127;
        l.add += (l.dim ? dimmed(bg, color) : color) * (l.keep - part);
        l.a = round(saturate(l.a) * 127) / 127;
        l.keep = part;
        if (part == 0) l.a = max(l.a, 1 / 127.0);
    } else if (l.keep == 0) {
        l.a = round(saturate(l.a) * 255) / 255;
    }
    l.add = round(saturate(l.add) * 65535) / 65535;
    return l;
}
// A Layer in 4 x 16 bits. Alpha (never 0, or the colour is lost): 1 the terminal's colour, 2 the same muted, both with the mark in
// place of a colour; 32768 and up a colour of its own, 7 bits of mark and 8 of alpha; between them 7 bits of alpha, `dim` and 7 of `keep`.
float4 stored(Layer l, bool edge, KittyCustomShaderData d) {
    float code = l.dim ? 2 : 1;
    if (edge) code = max(1, round(l.a * 127)) * 256 + round(l.keep * 127) + (l.dim ? 128 : 0);
    else if (l.keep == 0) code = 32768 + 256 * round(mark(d) * 127) + round(l.a * 255);
    else l.add = float3(mark(d));
    code /= 65535;
    return float4(l.add / code, code);
}
static const bool NOTHING = false;   // the group without a pixel (kittymux-pxbar-cards.pipeline)
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    if (NOTHING) return color;
    float4 box = d.active_window_geometry, room = d.central_area;
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;
    // A passive Preview preserves the real active window and its focus.
    if (!STORE && d.active_window_padding.x >= 2.0) {
        float4 peek = round((d.active_window_padding - float4(2, 0, 0, 0)) * size.xyxy);
        if (all(p >= peek.xy) && all(p < peek.zw)) return color;
    }
    bool own = all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw);
    Layer l = { float3(0), 1, 1, false };
    bool known = false, edge = false;                            // edge: part of an outline's or a corner's soft rim
    if (STORE) {
        if (t.animation_progress < 0.99) discard;
        known = own && reader(d);                                // the floating reader covers what it is over, the sidebar too
    } else {
        // At rest a laptop's GPU runs at a third of its clock. There 100 instructions for every pixel of a 2560x1600 window are 2.7 ms of
        // each frame and a texture read is 1 ms, and code that does not run costs too (it decides how many pixels go at once).
        // The active render rectangle contains only terminal cells (reshape keeps the header, outline and padding outside it), or the
        // floating reader. Neither is dimmed. Without cards the outline lies on the last few pixels of a pane that has no padding.
        float2 edge = clearOf(size) / size, rim = 6 / size;
        if (all(t.pos >= max(box.xy + rim, room.xy + edge)) && all(t.pos < min(box.xy + box.zw - rim, room.xy + room.zw - edge))) return color;
        if (t.animation_progress >= 1) {
            float4 kept = t.persist.tex.Load(int3(int2(t.pos * size), 0));
            float code = round(kept.a * 65535), high = floor(code / 256);
            known = true;
            if (code >= 32768 && abs(high - 128 - mark(d) * 127) < 0.75) {
                l = { kept.rgb, (code - 256 * high) / 255, 0, false };
            } else if (code > 255 && code < 32768) {
                float rest = code - 256 * high;
                l = { kept.rgb, high / 127, 0, rest >= 128 };
                l.keep = (l.dim ? rest - 128 : rest) / 127;
            } else {
                l.dim = code == 2;
                known = code >= 1 && code <= 2 && abs(kept.r - mark(d)) <= 0.001;
            }
        }
    }
    if (!known) {
        if (!hasCards(t, size)) return STORE ? float4(0) : sidebar(color);
        float2 rim = min(t.pos - room.xy, room.xy + room.zw - t.pos) * size, away = max(box.xy - t.pos, t.pos - box.xy - box.zw) * size;
        if (min(rim.x, rim.y) > clearOf(size) && !reader(d)) {
            // Most of a window is only text, and two or three reads say so. Nothing but cells is 120 px from the focused ones in
            // the same pane.
            Place at = place(t, size, band(size, p), p, (box.x + box.z * 0.5) * size.x);
            l.dim = at.text && (at.apart || any(away > 120));
            known = at.text && (own || l.dim);
        }
        if (!known) {
            l = drawn(color, t, d, size, p);
            edge = l.keep > 0 && l.keep < 1;
            l = rounded(l, color.rgb, d.background.rgb);
        }
    }
    if (STORE) return stored(l, edge, d);
    if (p.x < room.x * size.x && l.keep != 0) return sidebar(color);
    if (own) return color;
    if (l.keep == 0) {
        float2 m = float2(d.mouse_pos.x, 1 - d.mouse_pos.y) * size;
        if (d.mouse_pointer_hidden == 0 && all(abs(p - m) < 96)) l.add = lit(l.add, t, d, size, p, m);
        return float4(l.add, l.a);
    }
    if (l.keep < 1) color.a = l.a;
    if (l.dim) color.rgb = dimmed(d.background.rgb, color.rgb);
    return float4(l.add + color.rgb * l.keep, color.a);
}
