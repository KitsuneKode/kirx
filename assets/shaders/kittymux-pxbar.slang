#language slang 2026
// kittymux pxbar: hover for the pixel tab bar (python/kittymux_barpx.py), which kitty shows as the OS window's background
// image through blank tab-bar cells. Column 0 of the picture is a row map: every tab row's pixels there share one marker
// colour (alternating per row), the bar's own colour everywhere else. This shader paints column 0 back to its neighbour,
// and gives the row under the pointer a rounded highlight with a close cross at its end (over a cover that hides the age);
// on the rail the cross replaces the corner badge. The terminal is a rounded card of its own
// colour on the sidebar's: two tones, no outline and no shadow.
// A press darkens the band a little. Static: kitty redraws it when the pointer moves, not while it is still.
import kitty_custom_shader_types;

static const bool HAS_CARDS = false;
static const float EPS = 0.008;      // distance between gamma-encoded colours: markers 6 levels apart stay ~0.02 apart
                                     // even on a black bar (in linear RGB they were 0.002 apart there and merged)
static const float HEADER_CY = 22.0;
static const float BUTTON_HALF = 14.0;
static const float BUTTON_RADIUS = 8.0;
static const float INSET = 8.0;      // logical px, matches kittymux_barpx.INSET
static const float PAD = 16.0;       // logical px, matches kittymux_barpx.PAD
static const float R = 10.0;         // logical px, the band's corner radius (kittymux_barpx.ACTIVE_R: hover and active nest)
static const float TILE_HALF = 10.0; // logical px, half of kittymux_barpx.TILE (20 pt rounded brand tile)
static const float TILE_R = 5.5;     // logical px, kittymux_paint.TILE_R
static const float STACK_STEP = 7.0; // logical px, kittymux_paint.STACK_STEP (20 - 13)
static const float STACK_RING = 1.5; // logical px, kittymux_paint.STACK_RING (gap ring in the row's background)
static const float REACH = 96.0;     // logical px searched up and down the row map (taller than any row)
static const float RAIL_MAX = 130.0; // logical px, kittymux_barpx.RAIL_MAX: narrower is the rail
static const float RUN = 8.0;        // kittymux_barpx.SCALE_RUN: column 0 ends in a run of RUN × scale device px
static const float CARD_M = 5.0;     // logical px: the terminal is a card inset this far from the window's top, right, bottom
static const float CARD_R = 9.0;     // logical px: its corner radius (Rex: the content rests on the sidebar's material)

float3 enc(float3 c) { return pow(max(c, float3(0.0)), float3(1.0 / 2.2)); }
float3 dec(float3 c) { return pow(max(c, float3(0.0)), float3(2.2)); }
// `color` is straight, the back buffer is premultiplied: on glass a sample needs its alpha divided out
float4 straight(float4 c) { return float4(c.rgb / max(c.a, 0.001), c.a); }
float to_srgb(float c) { return c <= 0.0031308 ? 12.92 * c : 1.055 * pow(max(c, 0.0), 1.0 / 2.4) - 0.055; }
float far(float3 a, float3 b) { return distance(enc(a), enc(b)); }
// One pixel of column 0, `row` counted from the bottom. Never compare it for equality: kitty stretches the picture over the window, and
// at many widths a little of the next column is in it.
bool same(KittyTextures t, int row, float3 key) { return far(t.backbuffer.tex.Load(int3(0, row, 0)).rgb, key) <= EPS; }
float rrect_sd(float2 p, float2 center, float2 half_sz, float rad) {
    float2 q = abs(p - center) - (half_sz - rad);
    return length(max(q, float2(0.0))) + min(max(q.x, q.y), 0.0) - rad;
}

float2 bar_span(KittyCustomShaderData d) {
    float4 a = d.central_area;
    if (a.x > 0.0) return float2(0.0, a.x);       // left edge only: the picture is anchored top-left
    return float2(-1.0, -1.0);
}

// the device-pixel scale the picture was drawn at: the length of the run at the bottom of column 0, over RUN.
// returns 0.0 when no valid scale-run marker is present (e.g. during resize, fallback to cell bar, or switch-off),
// preventing oversized fallback frames or hover leftovers.
float scale_of(KittyTextures t, float2 px, float mx) {
    float3 bar = t.backbuffer.Sample(float2(mx, 1.0 - 2.0 * px.y)).rgb;
    float3 run = t.backbuffer.tex.Load(int3(0, 2, 0)).rgb;
    if (far(run, bar) < EPS * 0.5) return 0.0;
    float n = 0.0;
    for (int k = 0; k < 48; k++) {
        if (!same(t, 2 + k, run)) break;
        n += 1.0;
    }
    if (n < 4.0 || n >= 44.0) return 0.0;
    return max(1.0, n / RUN);
}

// the terminal as a rounded card on the sidebar's material: outside the card (a thin margin and the corners) shows the
// sidebar picture's own colour, so the two read as one surface with the content resting on it
float4 card(float4 color, KittyTextures t, KittyCustomShaderData d, float2 span) {
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    float2 p = t.pos / px;
    float4 a = d.central_area;
    float l = a.x / px.x, r = (a.x + a.z) / px.x, b = a.y / px.y, tp = (a.y + a.w) / px.y;
    float edge = min(min(p.x - l, r - p.x), min(p.y - b, tp - p.y));
    if (edge > 40.0) return color;                                  // the card's inside: untouched, and cheap
    float sc = scale_of(t, px, px.x * 0.5);
    if (sc <= 0.0) return color;
    float m = CARD_M * sc, rad = CARD_R * sc;
    float2 lo = float2(l, b + m), hi = float2(r - m, tp - m);
    float2 c = clamp(p, lo + rad, hi - rad);
    float dist = length(p - c) - rad;                               // < 0 inside the rounded card
    float out_ = smoothstep(-0.75, 0.75, dist);
    if (dist < -1.0) return color;                                   // inside the card: untouched
    // The sidebar's plain material, one colour all the way down. Read at the very top: a floating card may cover it lower.
    float4 matc = straight(t.backbuffer.Sample(float2(span.y - 2.0 * px.x, 1.0 - 2.0 * px.y)));
    float3 rgb = dec(lerp(enc(color.rgb), enc(matc.rgb), out_));     // two tones and nothing drawn between them
    return float4(rgb, lerp(color.a, matc.a, out_));
}

// `level`: how much of the row's highlight and its cross is there.
// Every value held across the loops below takes registers the laptop's chip does not have: see tests/probe_cards_gpu.sh.
float4 bar(float4 color, KittyTextures t, KittyCustomShaderData d, float level) {
    // The floating reader tags its render rectangle, never a pane's padding.
    bool modal = (d.active_window_padding.x > 1 && d.active_window_padding.x < 2) || all(abs(d.active_window_padding.yzw * float3(d.viewport_size_pixels.yxy)
                         - float3(4, 3, 2)) < 0.1);
    float4 box = d.active_window_geometry;
    if (modal && all(t.pos >= box.xy) && all(t.pos < box.xy + box.zw)) return color;
    float2 span = bar_span(d);
    if (span.x < 0.0) return color;
    if (t.pos.x > span.y) return card(color, t, d, span);
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    if (t.pos.x < px.x) color = straight(t.backbuffer.Sample(t.pos + float2(px.x, 0.0)));     // hide the row map
    float2 m = d.mouse_pos.xy;
    if (modal || d.mouse_pointer_hidden != 0.0 || m.x < 0.0 || m.x > span.y || m.y < 0.0 || m.y > 1.0) return color;
    float mx = px.x * 0.5;
    float sc = scale_of(t, px, mx);
    if (sc <= 0.0) return color;
    // Same hit boxes as _header and kittymux_rail.controls. No preview texture is needed.
    float2 logical = float2(d.viewport_size_pixels) / sc;
    float2 mouse = float2(m.x, 1.0 - m.y) * logical;
    float width = span.y * logical.x;
    bool compact = width < RAIL_MAX;
    bool footer = compact && logical.y >= 240 && mouse.y >= logical.y - 108;
    if (mouse.y < 2.0 * HEADER_CY || footer) {
        float cx = compact ? width * 0.5 : (mouse.x < 37 ? 23 : width - (mouse.x < width - 39 ? 55 : 23));
        float2 center = float2(cx, HEADER_CY);
        if (footer) {
            float last = logical.y - HEADER_CY;
            center.y = last - 32 * clamp(round((last - mouse.y) / 32), 0.0, 2.0);
        }
        if (any(mouse < center - BUTTON_HALF) || any(mouse >= center + BUTTON_HALF)) return color;
        float2 pos = float2(t.pos.x, 1.0 - t.pos.y) * logical;
        float edge = rrect_sd(pos, center, float2(BUTTON_HALF), BUTTON_RADIUS) * sc;
        if (edge >= 0.5) return color;
        float2 origin = float2(d.mouse_pos.z, 1.0 - d.mouse_pos.w) * logical;
        bool down = d.mouse_button_pressed.x > 0.5 && all(abs(origin - center) < BUTTON_HALF);
        float3 ground = straight(t.backbuffer.tex.Load(int3(1, int(d.viewport_size_pixels.y) - 5, 0))).rgb;      // one colour all the way down
        bool pale = dot(ground, float3(0.2126, 0.7152, 0.0722)) > 0.4;
        float3 shade = pale ? float3(0) : float3(1);
        float3 surface = lerp(enc(ground), shade, down ? 0.14 : 0.08);
        float3 highlighted = dec(saturate(surface + (enc(color.rgb) - enc(ground)) * 1.45));
        return float4(lerp(color.rgb, highlighted, 1.0 - smoothstep(-0.5, 0.5, edge)), color.a);
    }
    // Compact bands are 40 units high (allow a device pixel for rounding).
    // Compare the column directly, before looking for its edges.
    // Alternating markers can only repeat beyond the neighbouring band.
    float reach = compact ? 40 * sc + 1 : REACH * sc;
    if (m.y < (4.0 + RUN * sc) * px.y) return color;                               // the scale run, not a row
    if (abs(t.pos.y - m.y) / px.y > reach) return color;
    float start = min(width - 20, width * 0.5 + 2);
    bool beside = mouse.x >= start && mouse.x < start + 20;       // over the rail's close button, left to right
    int height = int(d.viewport_size_pixels.y);
    int row = clamp(height - 1 - int(mouse.y * sc), 0, height - 1);
    float3 key = t.backbuffer.tex.Load(int3(0, row, 0)).rgb;
    if (compact && !same(t, int(t.pos.y * height), key)) return color;
    float3 bar = t.backbuffer.Sample(float2(mx, 1.0 - 2.0 * px.y)).rgb;             // the header's top edge: plain bar
    if (far(key, bar) < EPS * 0.5) return color;                                    // a header, a label or a gap
    int up = 0, down = 0;
    for (int k = 1; k <= int(reach); k++) {
        if (up == 0 && (row + k >= height || !same(t, row + k, key))) up = k;
        if (down == 0 && (row < k || !same(t, row - k, key))) down = k;
        if (up != 0 && down != 0) break;
    }
    if (up == 0 || down == 0) return color;
    float top = float(row + up) * px.y, bot = float(row - down + 1) * px.y;
    if (t.pos.y >= top || t.pos.y < bot) return color;
    float2 p = t.pos / px;
    bool rail = compact;
    float r0 = R * sc;
    float x0 = INSET * sc, x1 = span.y / px.x - INSET * sc, y0 = bot / px.y, y1 = top / px.y;
    float mid = span.y / px.x * 0.5;
    float gutter = min(floor(8 * sc), max(floor(4 * sc), floor(mid - 21 * sc)));     // kittymux_atlas.margin: the pane cards cover it
    if (rail) {
        float halfWidth = min(19.0 * sc, mid - gutter);
        x0 = mid - halfWidth; x1 = mid + halfWidth;
    }
    float2 q = float2(max(max(x0 + r0 - p.x, p.x - (x1 - r0)), 0.0), max(max(y0 + r0 - p.y, p.y - (y1 - r0)), 0.0));
    float inside = 1.0 - smoothstep(r0 - 0.75, r0 + 0.75, length(q));
    bool light = dot(bar, float3(0.2126, 0.7152, 0.0722)) > 0.4;
    float3 veil = light ? float3(0.0) : float3(1.0);
    // in gamma-encoded space, like the picture's own cards (cairo paints the active card's veil 0.085 in sRGB): the hover is
    // about half that step, a press a little more; linear-light lerps looked brighter than the active card on a dark bar
    float lift = (light ? 0.028 : 0.045) * (d.mouse_button_pressed.x > 0.5 ? 1.6 : 1.0) * level;
    float3 e = enc(color.rgb), eb = enc(bar);
    float3 ink = (e - eb) * 0.3 * inside * level;                           // a settled title lifts toward full strength under the pointer
    float3 hi = dec(clamp(lerp(e, veil, lift * inside) + ink, 0.0, 1.0));
    // Rounded brand tiles never carry state and never move: mask the tile interiors out of hover/press while letting
    // the 1.5 pt gap rings between stacked tiles take the row's current hover/press background.
    float tile_cov = 0.0;
    float rt = TILE_R * sc;
    float2 thalf = float2(TILE_HALF * sc, TILE_HALF * sc);
    if (rail) {
        float sd = rrect_sd(p, float2(mid, y1 - 20 * sc), float2(13 * sc), 7.15 * sc);
        tile_cov = 1.0 - smoothstep(-0.5, 0.5, sd);
        hi = lerp(hi, color.rgb, tile_cov);
        float2 badge = float2(min(mid + 12 * sc, 2 * mid - gutter - 8 * sc), y1 - 9 * sc);
        float2 rel = (p - badge) / sc;
        bool hot = beside && y1 < d.mouse_pos.y / px.y + 20 * sc;
        float disk = (1 - smoothstep(7.6, 8.4, length(rel))) * level;
        float arm = 1 - smoothstep(2.1, 2.9, max(abs(rel.x), abs(rel.y)));
        float mark = arm * (1 - smoothstep(0.45, 1.65, abs(abs(rel.x) - abs(rel.y))));
        float3 face = dec(lerp(eb, veil, hot ? 0.32 : 0.21));
        return float4(lerp(hi, lerp(face, veil, mark), disk), lerp(color.a, 1.0, disk));
    }
    float dg = abs(to_srgb(key.g) - to_srgb(bar.g)) * 255.0;
    int stack_n = clamp(int(round(dg / 6.0)), 1, 5);
    float cy = max(y1 - 16.0 * sc, (y0 + y1) * 0.5);               // y grows UP: max is the top line (the tile and end mark slot)
    for (int k = 0; k < 5; k++) {
        if (k >= stack_n) break;
        float2 tc = float2((PAD + float(k) * STACK_STEP + TILE_HALF) * sc, cy);
        float sd = rrect_sd(p, tc, thalf, rt);
        if (sd <= 0.5) {
            tile_cov = 1.0 - smoothstep(-0.5, 0.5, sd);
            break;
        }
        if (k < stack_n - 1 && sd <= STACK_RING * sc + 0.5) {
            tile_cov = 0.0;                                         // inside the front tile's gap ring: show hover/press row bg
            break;
        }
    }
    hi = lerp(hi, color.rgb, tile_cov);
    // the close cross, in the top line of the row (a two-line row keeps its second line); every size in logical px × sc
    float cx = x1 - (PAD - INSET + 4.0) * sc;
    float2 r = (p - float2(cx, cy)) / sc;
    // Match this row's own surface (active card or bar) so hovering an active row never leaves a darker square around ×,
    // and feather the left edge of the cover so wider end marks (age, percent, wave) dissolve cleanly without jagged scraps.
    float4 row_px = straight(t.backbuffer.Sample(float2((x0 + 5.0 * sc) * px.x, (y1 - 5.0 * sc) * px.y)));
    float3 row_base = row_px.rgb;
    float3 base_ink = (enc(row_base) - eb) * 0.3 * level;
    float3 cover_col = dec(clamp(lerp(enc(row_base), veil, lift) + base_ink, 0.0, 1.0));
    float cover_x = smoothstep(-20.0, -12.0, r.x) * (1.0 - smoothstep(10.0, 12.0, r.x));
    float cover_y = 1.0 - smoothstep(9.0, 10.5, abs(r.y));
    float cover = cover_x * cover_y * inside * level;
    hi = lerp(hi, cover_col, cover);
    float alpha = lerp(color.a, row_px.a, cover);                  // on glass the hidden mark's own density goes with it
    // the cross itself (the mockup's 10 px glyph, stroke 1.6): arms 3 px from the centre, a ~1.3 px line, muted until the
    // pointer is on its own 18 px square, which then lifts a step like a button
    float2 mr = (d.mouse_pos.xy / px - float2(cx, cy)) / sc;
    bool hot = abs(mr.x) < 9.0 && abs(mr.y) < 9.0;
    if (hot) {
        float2 qs = max(abs(r) - float2(9.0 - 5.0), 0.0);
        float sq = 1.0 - smoothstep(5.0 - 0.75 / sc, 5.0 + 0.75 / sc, length(qs));
        hi = lerp(hi, dec(clamp(lerp(enc(row_base), veil, lift * 2.2) + base_ink, 0.0, 1.0)), sq * inside);
    }
    float d1 = abs(r.x - r.y) * 0.7071, d2 = abs(r.x + r.y) * 0.7071;
    float arm = 1.0 - smoothstep(3.0, 3.0 + 0.9 / sc, max(abs(r.x), abs(r.y)));       // round-ish ends, no hard square cut
    float on = arm * (1.0 - smoothstep(0.62 - 0.45 / sc, 0.62 + 0.45 / sc, min(d1, d2))) * level;
    float3 cross_ink = lerp(bar, veil, light ? (hot ? 0.92 : 0.76) : (hot ? 0.82 : 0.5));   // linear light: half way to black still reads as pale
    hi = lerp(hi, cross_ink, on);
    return float4(hi, lerp(alpha, 1.0, on));
}

// What kittymux_motion.py says about the sidebar. The whole of its code is beside `Move` in kittymux-cards.slang.
static const int BAR = 2, HOVER = 3, LIGHT = 4, LAND = 6, DROP = 7;
float left(float age, float lasts) {
    float u = saturate(1.0 - age / lasts);
    return u * u * u;
}
float since(KittyCustomShaderData d, int start) {
    float at = float(d.timestamp_seconds & 3) * 1024 + d.timestamp_fraction * 1024 - float(start);
    if (at < 0) at += 4096;
    return at > 3584 ? 0 : at / 1024;
}

// DROP and LAND: the quiet plate where a pane would land, or just did, in the text's own colour. Accent would say "needs you".
// .y top, right's low 4 bits, strength; .z left, right's high 8 bits; .w bottom; the number is the corner's radius - 10.
float plate(KittyCustomShaderData d, float2 p) {
    // One side after the other: most of the window is not in it, and is done after the first or the second.
    float2 size = float2(d.viewport_size_pixels), lo, hi;
    int z = int(d.active_window_padding.z * size.x + 0.5), y = int(d.active_window_padding.y * size.y + 0.5);
    lo.x = float(z & 4095);
    if (p.x < lo.x) return 0;
    hi.x = float((z >> 12) << 4 | ((y >> 12) & 15));
    if (p.x >= hi.x) return 0;
    lo.y = float(y & 4095);
    if (p.y < lo.y) return 0;
    hi.y = float(int(d.active_window_padding.w * size.y + 0.5) & 4095);
    if (p.y >= hi.y) return 0;
    int w = int(round(d.active_window_padding.x * size.x));
    float strength = ((w >> 16) & 7) == DROP ? float((y >> 16) & 15) / 15 : left(since(d, w & 4095), 0.18);
    if (all(p - lo > 48) && all(hi - p > 48)) return 0.07 * strength;      // most of it: no corner and no line is near
    float2 halfSize = (hi - lo) * 0.5;
    float rad = min(float(((w >> 12) & 15) + 10), min(halfSize.x, halfSize.y)), line = rad * 0.15;
    float2 q = abs(p - (lo + hi) * 0.5) - halfSize + rad;
    float edge = length(max(q, 0.0)) + min(max(q.x, q.y), 0.0) - rad;
    return strength * (1 - smoothstep(-0.5, 0.5, edge)) * (0.07 + 0.33 * smoothstep(-line - 0.5, 0.5 - line, edge));
}

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    if (!HAS_CARDS) return bar(color, t, d, 1.0);
    float2 size = float2(d.viewport_size_pixels);
    float word = d.active_window_padding.x * size.x;
    // The panes are done. One test for them and for the plate over them: a second one costs every frame at rest 0.1 ms.
    bool over = word > float((1 << 20) + (LAND << 16)) - 1;
    if (color.a >= 0 && !over) return color;
    if (color.a >= 0) {
        float amount = plate(d, float2(t.pos.x, 1.0 - t.pos.y) * size);
        float3 c = lerp(sqrt(max(color.rgb, 0.0)), sqrt(max(d.foreground.rgb, 0.0)), amount);
        return amount > 0 ? float4(c * c, color.a) : color;        // one way out: a second does not fit the registers
    }
    color.a = -color.a - 1;
    float level = 1.0;
    if (word >= 1048575 && t.pos.x <= d.central_area.x) {
        int w = int(round(word)), kind = (w >> 16) & 7;
        float number = float((w >> 12) & 15), age = since(d, w & 4095);
        int2 more = int2(round(d.active_window_padding.yz * size.yx));
        float y0 = float(more.y & 4095), y1 = float(more.x & 4095), y = (1.0 - t.pos.y) * size.y;      // a row, from the top
        // Squares for the eye's curve: a power is long code, and a software renderer keeps all of it in kitty's memory.
        float3 ink = float3(0.0), e = sqrt(max(color.rgb, 0.0));
        float amount = 0.0;
        float4 plain = straight(t.backbuffer.tex.Load(int3(1, int(size.y) - 5, 0)));
        if (kind == BAR) {
            color = lerp(color, plain, left(age, 0.16));
        } else if (kind == HOVER) {
            // The row the pointer is on comes up, and the surface of the one it left goes out, both from where they were.
            float k = left(age, 0.12);
            level = 1.0 - (1.0 - number / 15) * k;
            bool light = dot(d.background.rgb, float3(0.2126, 0.7152, 0.0722)) > 0.4;
            ink = light ? float3(0.0) : float3(1.0);
            amount = (light ? 0.028 : 0.045) * k * float(more.y >> 12) / 15;
        } else if (kind == LIGHT) {
            int tone = int(round(d.active_window_padding.w * size.y));
            ink = float3(int3(tone >> 13, tone >> 6, tone) & int3(63, 127, 63)) / float3(63, 127, 63);
            float up = saturate(1.0 - age / 0.045);
            amount = 0.3 * (age < 0.045 ? 1.0 - up * up * up : left(age - 0.045, 0.155));
            // Only the row's surface: its tile and its name keep their colours.
            amount *= 1.0 - smoothstep(0.12, 0.3, distance(e, sqrt(plain.rgb)));
        }
        if (amount > 0.0 && y >= y0 && y < y1) {
            float sc = 1.0 + float(more.x >> 12) / 32, side = d.central_area.x * size.x;
            float2 halfSize = float2(side < RAIL_MAX * sc ? min(19 * sc, side * 0.5 - 4 * sc) : side * 0.5 - INSET * sc, (y1 - y0) * 0.5);
            float edge = rrect_sd(float2(t.pos.x * size.x, y), float2(side * 0.5, (y0 + y1) * 0.5), halfSize, R * sc);
            e = lerp(e, ink, amount * (1.0 - smoothstep(-0.5, 0.5, edge)));
            color.rgb = e * e;
        }
    }
    return bar(color, t, d, level);
}
