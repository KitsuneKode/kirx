#language slang 2026
// kittymux pxbar: hover for the pixel tab bar (python/kittymux_barpx.py), which kitty shows as the OS window's background
// image through blank tab-bar cells. Column 0 of the picture is a row map: every tab row's pixels there share one marker
// colour (alternating per row), the bar's own colour everywhere else. This shader paints column 0 back to its neighbour,
// and gives the row under the pointer a rounded highlight with a close cross at its end (over a cover that hides the age);
// on the rail the highlight is the active tile's square and there is no cross. Beside the wide bar the terminal is a card
// on the bar's material; beside the rail it is not (one frame: the window's own corners and the rail's hairline), unless
// the pxcard switch picked kittymux-pxbar-card.pipeline, which sets RAIL_CARD: then the rail has the card too.
// A press darkens the band a little. Static: kitty redraws it when the pointer moves, not while it is still.
import kitty_custom_shader_types;

static const float EPS = 0.008;      // distance between gamma-encoded colours: markers 6 levels apart stay ~0.02 apart
                                     // even on a black bar (in linear RGB they were 0.002 apart there and merged)
static const float INSET = 5.0;      // logical px, matches kittymux_barpx.INSET
static const float PAD = 10.0;       // logical px, matches kittymux_barpx.PAD
static const float R = 10.0;         // logical px, the band's corner radius (kittymux_barpx.ACTIVE_R: hover and active nest)
static const float REACH = 64.0;     // logical px searched up and down the row map (taller than any row)
static const float RAIL_MAX = 130.0; // logical px, kittymux_barpx.RAIL_MAX: narrower is the rail
static const float RUN = 8.0;        // kittymux_barpx.SCALE_RUN: column 0 ends in a run of RUN × scale device px
static const float CARD_M = 5.0;     // logical px: the terminal is a card inset this far from the window's top, right, bottom
static const float CARD_R = 9.0;     // logical px: its corner radius (Rex: the content rests on the sidebar's material)
static const bool RAIL_CARD = false; // kittymux-pxbar-card.pipeline sets it (the pxcard switch): the card beside the rail too
static const float RIM_IN = 0.7;     // logical px: the card's inner rim (Rex: 0.7 pt plusLighter)
static const float IN_DARK = 0.10;   // added on a dark theme (white 0.5 at 0.2)
static const float IN_LIGHT = 0.04;  // toward white on a light one
static const float OUT_DARK = 0.40;  // the 1 pt line just outside: black at this share on dark
static const float OUT_LIGHT = 0.05; // ... and on light
static const float SHADOW_Y = 2.0;   // logical px: light theme only, a shadow this far under the card
static const float SHADOW_BLUR = 5.0;
static const float SHADOW_A = 0.07;
static const bool CARD_ON = true;    // kittymux-pxbar-compact.pipeline sets it false: compact density uses a hairline divider instead of an inset card

float3 enc(float3 c) { return pow(max(c, float3(0.0)), float3(1.0 / 2.2)); }
float3 dec(float3 c) { return pow(max(c, float3(0.0)), float3(2.2)); }
float far(float3 a, float3 b) { return distance(enc(a), enc(b)); }

float2 bar_span(KittyCustomShaderData d) {
    float4 a = d.central_area;
    if (a.x >= 0.02) return float2(0.0, a.x);       // left edge only: the picture is anchored top-left
    return float2(-1.0, -1.0);
}

// the device-pixel scale the picture was drawn at: the length of the run at the bottom of column 0, over RUN.
// returns 0.0 when no valid scale-run marker is present (e.g. during resize, fallback to cell bar, or switch-off),
// preventing oversized fallback frames or hover leftovers.
float scale_of(KittyTextures t, float2 px, float mx) {
    float3 bar = t.backbuffer.Sample(float2(mx, 1.0 - 2.0 * px.y)).rgb;
    float3 run = t.backbuffer.Sample(float2(mx, 2.5 * px.y)).rgb;
    if (far(run, bar) < EPS * 0.5) return 0.0;
    float n = 0.0;
    for (int k = 0; k < 48; k++) {
        if (far(t.backbuffer.Sample(float2(mx, (2.5 + float(k)) * px.y)).rgb, run) > EPS) break;
        n += 1.0;
    }
    if (n < 4.0 || n >= 44.0) return 0.0;
    return max(1.0, n / RUN);
}

// the terminal as a rounded card on the sidebar's material: outside the card (a thin margin and the corners) shows the
// sidebar picture's own colour at that height, so the two read as one surface with the content resting on it
float4 card(float4 color, KittyTextures t, KittyCustomShaderData d, float2 span) {
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    float2 p = t.pos / px;
    float4 a = d.central_area;
    float l = a.x / px.x, r = (a.x + a.z) / px.x, b = a.y / px.y, tp = (a.y + a.w) / px.y;
    float edge = min(min(p.x - l, r - p.x), min(p.y - b, tp - p.y));
    if (edge > 40.0) return color;                                  // the card's inside: untouched, and cheap
    float sc = scale_of(t, px, px.x * 0.5);
    if (sc <= 0.0) return color;
    if (!CARD_ON) return color;                                      // compact density: no inset terminal card
    if (!RAIL_CARD && span.y / px.x < RAIL_MAX * sc) return color;  // beside the rail: no card, one frame (unless pxcard)
    float m = CARD_M * sc, rad = CARD_R * sc;
    float2 lo = float2(l, b + m), hi = float2(r - m, tp - m);
    float2 c = clamp(p, lo + rad, hi - rad);
    float dist = length(p - c) - rad;                               // < 0 inside the rounded card
    float out_ = smoothstep(-0.75, 0.75, dist);
    float bevel = RIM_IN * sc;
    if (dist < -(bevel + 1.0)) return color;                         // inside the card's inner rim: untouched
    float4 matc = t.backbuffer.Sample(float2(span.y - 2.0 * px.x, t.pos.y));     // the sidebar's plain material at this height
    float3 mat = matc.rgb;
    bool light = dot(mat, float3(0.2126, 0.7152, 0.0722)) > 0.4;
    float3 e = enc(lerp(color.rgb, mat, out_));
    // Rex's pane strokes (MaterialStyles panesWithoutGlass): a light inner rim a little under a point wide, a dark 1 pt line
    // just outside; on a light theme a soft shadow under the card instead of a strong outline. Encoded space, like the picture.
    float inner = smoothstep(-bevel - 0.5, -bevel + 0.5, dist) * (1.0 - smoothstep(-0.5, 0.5, dist));
    float outer = smoothstep(-0.5, 0.5, dist) * (1.0 - smoothstep(sc - 0.5, sc + 0.5, dist));
    if (light) {
        float2 cs = clamp(p + float2(0.0, SHADOW_Y * sc), lo + rad, hi - rad);  // y grows up: the shadow is the card moved down
        float ds = length(p + float2(0.0, SHADOW_Y * sc) - cs) - rad;
        float shade = (1.0 - smoothstep(0.0, SHADOW_BLUR * sc, ds)) * SHADOW_A * out_;
        e = lerp(e, float3(0.0), shade + outer * OUT_LIGHT);
        e = lerp(e, float3(1.0), inner * IN_LIGHT);
    } else {
        e = lerp(e, float3(0.0), outer * OUT_DARK);
        e = e + inner * IN_DARK;
    }
    float3 rgb = dec(clamp(e, 0.0, 1.0));
    return float4(rgb, lerp(color.a, matc.a, out_));
}

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float2 span = bar_span(d);
    if (span.x < 0.0) return color;
    if (t.pos.x > span.y) return card(color, t, d, span);
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    if (t.pos.x < px.x) color = t.backbuffer.Sample(t.pos + float2(px.x, 0.0));     // hide the row map
    float2 m = d.mouse_pos.xy;
    if (d.mouse_pointer_hidden != 0.0 || m.x < 0.0 || m.x > span.y || m.y < 0.0 || m.y > 1.0) return color;
    float mx = px.x * 0.5;
    float sc = scale_of(t, px, mx);
    if (sc <= 0.0) return color;
    float reach = REACH * sc;
    if (m.y < (4.0 + RUN * sc) * px.y) return color;                               // the scale run, not a row
    if (abs(t.pos.y - m.y) / px.y > reach) return color;
    float3 key = t.backbuffer.Sample(float2(mx, m.y)).rgb;
    float3 bar = t.backbuffer.Sample(float2(mx, 1.0 - 2.0 * px.y)).rgb;             // the header's top edge: plain bar
    if (far(key, bar) < EPS * 0.5) return color;                                    // a header, a label or a gap
    float up = 0.0, down = 0.0;
    for (int k = 1; k <= int(reach); k++) {
        if (up == 0.0 && far(t.backbuffer.Sample(float2(mx, m.y + k * px.y)).rgb, key) > EPS) up = k;
        if (down == 0.0 && far(t.backbuffer.Sample(float2(mx, m.y - k * px.y)).rgb, key) > EPS) down = k;
        if (up != 0.0 && down != 0.0) break;
    }
    if (up == 0.0 || down == 0.0) return color;
    float top = m.y + (up - 1.0) * px.y, bot = m.y - (down - 1.0) * px.y;
    if (t.pos.y > top + px.y * 0.5 || t.pos.y < bot - px.y * 0.5) return color;
    float2 p = t.pos / px;
    bool rail = span.y / px.x < RAIL_MAX * sc;
    float r0 = (rail ? 8.0 : R) * sc;
    float x0 = INSET * sc, x1 = span.y / px.x - INSET * sc, y0 = bot / px.y, y1 = top / px.y;
    if (rail) {                                                     // the rail's tile: kittymux_barpx draws the active one the same square
        float mid = span.y / px.x * 0.5;
        x0 = mid - 15.0 * sc; x1 = mid + 15.0 * sc; y0 += 3.0 * sc; y1 -= 3.0 * sc;
    }
    float2 q = float2(max(max(x0 + r0 - p.x, p.x - (x1 - r0)), 0.0), max(max(y0 + r0 - p.y, p.y - (y1 - r0)), 0.0));
    float inside = 1.0 - smoothstep(r0 - 0.75, r0 + 0.75, length(q));
    bool light = dot(bar, float3(0.2126, 0.7152, 0.0722)) > 0.4;
    float3 veil = light ? float3(0.0) : float3(1.0);
    // in gamma-encoded space, like the picture's own cards (cairo paints the active card's veil 0.085 in sRGB): the hover is
    // about half that step, a press a little more; linear-light lerps looked brighter than the active card on a dark bar
    float lift = (light ? 0.028 : 0.045) * (d.mouse_button_pressed.x > 0.5 ? 1.6 : 1.0);
    float3 e = enc(color.rgb), eb = enc(bar);
    float3 ink = (e - eb) * 0.3 * inside;                           // a settled title lifts toward full strength under the pointer
    float3 hi = dec(clamp(lerp(e, veil, lift * inside) + ink, 0.0, 1.0));
    // the close cross, in the top line of the row (a two-line row keeps its second line); every size in logical px × sc
    if (rail) return float4(hi, color.a);                          // the rail: the tile is the whole row, no cross over it
    float cx = x1 - (PAD - INSET + 6.0) * sc, cy = max(y1 - 15.0 * sc, (y0 + y1) * 0.5);   // y grows UP: max is the top line (the end mark's slot)
    float2 r = (p - float2(cx, cy)) / sc;
    // Match this row's own surface (active card or bar) so hovering an active row never leaves a darker square around ×,
    // and feather the left edge of the cover so wider end marks (age, percent, wave) dissolve cleanly without jagged scraps.
    float3 row_base = t.backbuffer.Sample(float2((x0 + 5.0 * sc) * px.x, (y1 - 5.0 * sc) * px.y)).rgb;
    float3 base_ink = (enc(row_base) - eb) * 0.3;
    float3 cover_col = dec(clamp(lerp(enc(row_base), veil, lift) + base_ink, 0.0, 1.0));
    float cover_x = smoothstep(-20.0, -12.0, r.x) * (1.0 - smoothstep(10.0, 12.0, r.x));
    float cover_y = 1.0 - smoothstep(9.0, 10.5, abs(r.y));
    hi = lerp(hi, cover_col, cover_x * cover_y * inside);
    // the cross itself (the mockup's 10 px glyph, stroke 1.6): arms 3 px from the centre, a ~1.3 px line, muted until the
    // pointer is on its own 18 px square, which then lifts a step like a button
    float2 mr = (m / px - float2(cx, cy)) / sc;
    bool hot = abs(mr.x) < 9.0 && abs(mr.y) < 9.0;
    if (hot) {
        float2 qs = max(abs(r) - float2(9.0 - 5.0), 0.0);
        float sq = 1.0 - smoothstep(5.0 - 0.75 / sc, 5.0 + 0.75 / sc, length(qs));
        hi = lerp(hi, dec(clamp(lerp(enc(row_base), veil, lift * 2.2) + base_ink, 0.0, 1.0)), sq * inside);
    }
    float d1 = abs(r.x - r.y) * 0.7071, d2 = abs(r.x + r.y) * 0.7071;
    float arm = 1.0 - smoothstep(3.0, 3.0 + 0.9 / sc, max(abs(r.x), abs(r.y)));       // round-ish ends, no hard square cut
    float on = arm * (1.0 - smoothstep(0.62 - 0.45 / sc, 0.62 + 0.45 / sc, min(d1, d2)));
    float3 cross_ink = lerp(bar, veil, hot ? 0.82 : 0.5);
    hi = lerp(hi, cross_ink, on);
    return float4(hi, color.a);
}
