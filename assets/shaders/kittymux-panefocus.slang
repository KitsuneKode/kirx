#language slang 2026
// kittymux panefocus: Rex's "highlight active pane edges". In a tab with splits, the pane you are in gets a rounded outline in
// the highlight colour (HL_R/G/B, written by the geninclude from your active_border_color) and its corners are rounded off to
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

static const float HL_R = 0.38;
static const float HL_G = 0.58;
static const float HL_B = 1.0;
static const float LINE = 1.5;       // device px
static const float R = 10.0;         // device px: the outline's corner radius (Rex's pane radius)
static const float SLACK = 3.0;

float3 enc(float3 c) { return pow(max(c, float3(0.0)), float3(1.0 / 2.2)); }
float3 dec(float3 c) { return pow(max(c, float3(0.0)), float3(2.2)); }

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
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
    // The next pass draws its own outline for an active pane atlas. The
    // native title padding can otherwise put a second line in a neighbour.
    if (a.x > 0.0) {
        float3 tag = t.backbuffer.tex.Load(int3(4, int(d.viewport_size_pixels.y) - 1, 0)).rgb;
        if (dot(round(tag * 15.0), float3(256, 16, 1)) == 2871) return color;
    }
    float dist = smooth_rect(p, lo, hi, R);
    float3 bg = enc(d.background.rgb);
    float3 e = enc(color.rgb);
    float out_ = smoothstep(-0.6, 0.6, dist);
    e = lerp(e, bg, out_);                                          // round the pane's corners off into the gap
    float ring = 1.0 - smoothstep(LINE * 0.5 - 0.6, LINE * 0.5 + 0.6, abs(dist + LINE * 0.5));
    e = lerp(e, float3(HL_R, HL_G, HL_B), ring);
    return float4(dec(clamp(e, 0.0, 1.0)), color.a);
}
