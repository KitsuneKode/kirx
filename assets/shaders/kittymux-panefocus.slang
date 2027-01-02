#language slang 2026
// kittymux panefocus: Rex's "highlight active pane edges". In a tab with splits, the pane you are in gets a rounded outline in
// the text's own colour, faint (INK), and its corners are rounded off to
// the gap, so it reads as a card among the others. With one pane showing nothing changes (the terminal card frames it).
// kitty's own square border on that pane is turned off in card mode (active_border_color none).
import kitty_custom_shader_types;

// Twin of kittymux_paint.rrect for non-pill surfaces. Only corners
// need the fourth norm. Divide by its gradient to keep the stroke
// and antialiasing band one device pixel wide on the diagonal too.
float smooth_rect(float2 p, float2 lo, float2 hi, float radius) {
    float2 edge = min(p - lo, hi - p);
    float reach = min(1.55 * radius, 0.5 * min(hi.x - lo.x, hi.y - lo.y));
    if (max(edge.x, edge.y) >= reach) return -min(edge.x, edge.y);
    float2 q = reach - edge;
    float2 sq = q * q;
    float norm = sqrt(length(sq));
    float2 cube = sq * q;
    return (norm - reach) * (norm * norm * norm) * rsqrt(max(dot(cube, cube), 1e-12));
}

static const bool HAS_CARDS = false; // in one group after kittymux-cards: only what that one left to us (a negative alpha)
static const float INK = 0.28;       // the outline: this much of the text's colour over the background's (kittymux_layout.FOCUS_INK)
static const float LINE = 1.5;       // device px
static const float R = 10.0;         // device px: the outline's corner radius (Rex's pane radius)
static const float SLACK = 3.0;

float3 enc(float3 c) { return pow(max(c, float3(0.0)), float3(1.0 / 2.2)); }
float3 dec(float3 c) { return pow(max(c, float3(0.0)), float3(2.2)); }

float3 to_srgb(float3 c) { return lerp(12.92 * c, 1.055 * pow(max(c, float3(0.0)), float3(1.0 / 2.4)) - 0.055, step(float3(0.0031308), c)); }

float4 outline(float4 color, KittyTextures t, KittyCustomShaderData d) {
    // The pane-card shader draws its own focus border.
    if (all(abs(d.active_window_padding * float4(d.viewport_size_pixels, d.viewport_size_pixels)
                - float4(1, 4, 3, 2)) < 0.1)) return color;
    bool modal = d.active_window_padding.x > 1;
    float4 a = d.central_area;
    if (any(t.pos < a.xy) || any(t.pos > a.xy + a.zw)) return color;
    float4 g = d.active_window_geometry;
    if (g.z <= 0.0 || g.w <= 0.0) return color;
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    float2 lo = round((g.xy - d.active_window_padding.xy) / px);
    float2 hi = round((g.xy + g.zw + d.active_window_padding.zw) / px);
    if (modal) {
        if (all(t.pos >= g.xy) && all(t.pos < g.xy + g.zw)) return color;
        // The overlay carries the origin pane's outer box. Keep the outline
        // stationary even when the menu opens over a different pane.
        lo = round(d.active_window_padding.xy / px) - float2(d.viewport_size_pixels.x + 1, 0);
        hi = round(d.active_window_padding.zw / px);
    }
    float2 alo = a.xy / px, ahi = (a.xy + a.zw) / px;
    bool split = lo.x - alo.x > SLACK || lo.y - alo.y > SLACK || ahi.x - hi.x > SLACK || ahi.y - hi.y > SLACK;
    if (!split) return color;                                       // one pane: the card is the frame
    float2 p = t.pos / px;
    if (any(p < lo - 1.0) || any(p > hi + 1.0)) return color;
    float dist = smooth_rect(p, lo, hi, R);                          // < 0 inside the rounded pane
    float3 bg = enc(d.background.rgb);
    float3 e = enc(color.rgb);
    float out_ = smoothstep(-0.6, 0.6, dist);
    e = lerp(e, bg, out_);                                          // round the pane's corners off into the gap
    float ring = 1.0 - smoothstep(LINE * 0.5 - 0.6, LINE * 0.5 + 0.6, abs(dist + LINE * 0.5));
    e = lerp(e, lerp(to_srgb(d.background.rgb), to_srgb(d.foreground.rgb), INK), ring);
    return float4(dec(clamp(e, 0.0, 1.0)), color.a);
}

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    if (!HAS_CARDS) return outline(color, t, d);
    if (color.a >= 0) return color;
    float4 c = outline(float4(color.rgb, -color.a - 1), t, d);
    return float4(c.rgb, -c.a - 1);
}
