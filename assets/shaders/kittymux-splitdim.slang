#language slang 2026
// kittymux splitdim (kittymux-splitdim.pipeline): Rex's split focus, in a kitty window.
// Panes you are not in keep KEEP of their contrast against the background (Rex: pane.contentOpacity 0.7). The pane you
// are in gets a RIM device-px line on the edges it shares with another pane (Rex: a 0.7 pt plusLighter stroke, white 0.1
// on dark; a darker stroke on light), never on the window's outer edges. With one pane showing nothing changes at all.
// Unlike kitty's `inactive_text_alpha`, this never dims a pane alone in its tab and never runs while the window is unfocused.
import kitty_custom_shader_types;

static const float KEEP = 0.72;      // share of a sibling pane's contrast kept
static const float RIM = 1.0;        // device px
static const float RIM_DARK = 0.10;  // added to the active pane's shared edges on a dark background (encoded space)
static const float RIM_LIGHT = 0.07; // taken from them on a light one
static const float SLACK = 3.0;      // device px: the active pane counts as filling the area when this close to its edges

float3 enc(float3 c) { return pow(max(c, float3(0.0)), float3(1.0 / 2.2)); }
float3 dec(float3 c) { return pow(max(c, float3(0.0)), float3(2.2)); }

public float4
fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 a = d.central_area;
    if (any(t.pos < a.xy) || any(t.pos > a.xy + a.zw)) return color;        // the tab bar is not a pane
    float4 g = d.active_window_geometry;
    if (g.z <= 0.0 || g.w <= 0.0) return color;                             // no active window drawn this frame
    float2 px = 1.0 / float2(d.viewport_size_pixels);
    float2 lo = (g.xy - d.active_window_padding.xy) / px;                   // the active pane with its padding, device px
    float2 hi = (g.xy + g.zw + d.active_window_padding.zw) / px;
    float2 alo = a.xy / px, ahi = (a.xy + a.zw) / px;
    bool4 shared = bool4(lo.x - alo.x > SLACK, lo.y - alo.y > SLACK, ahi.x - hi.x > SLACK, ahi.y - hi.y > SLACK);
    if (!any(shared)) return color;                                         // one pane showing (or stack layout, or an overlay)
    float2 p = t.pos / px;
    float3 bg = enc(d.background.rgb);
    float3 c = enc(color.rgb);
    if (any(p < lo) || any(p > hi)) {
        return float4(dec(lerp(bg, c, KEEP)), color.a);                    // a sibling: steps back toward the background
    }
    bool rim = (shared.x && p.x - lo.x < RIM) || (shared.y && p.y - lo.y < RIM)
            || (shared.z && hi.x - p.x < RIM) || (shared.w && hi.y - p.y < RIM);
    if (!rim) return color;
    bool light = dot(bg, float3(0.2126, 0.7152, 0.0722)) > 0.5;
    c = light ? c - RIM_LIGHT : c + RIM_DARK;
    return float4(dec(clamp(c, 0.0, 1.0)), color.a);
}
