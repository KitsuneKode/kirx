#language slang 2026
import kitty_custom_shader_types;

// Coordinates in this fixture are framebuffer pixels from the top left.
float3 atlas(KittyTextures t, float2 size, float2 p) {
    return t.backbuffer.Sample(float2(p.x / size.x, 1.0 - p.y / size.y)).rgb;
}
float field(KittyTextures t, float2 size, int i) {
    float3 c = atlas(t, size, float2(4.5 + float(i), 900.5));
    float3 v = round(c * 15.0);
    return dot(v, float3(256,16,1));
}
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;
    float n = field(t, size, 0);
    if (n != 4 && n != 8) return color;
    float3 gap = atlas(t, size, float2(12.5, 500.5));
    if (p.x < d.central_area.x * size.x) {
        if (p.y >= 700) return float4(gap,1);
        return color;
    }
    // Each 8x8 tile intersects at most one pane because gaps are at least 8px.
    float2 uv = floor(p/8.0) + float2(0.5,700.5);
    int tile = int(round(atlas(t,size,uv).r * 15.0));
    if (tile == 9) return color;
    if (tile == 10) return float4(lerp(d.background.rgb,color.rgb,0.70),color.a);
    if (tile > 0 && tile <= int(n)) {
        int i = tile - 1;
        int k = 1 + i * 4;
        float2 lo = float2(field(t,size,k), field(t,size,k+1));
        float2 hi = float2(field(t,size,k+2), field(t,size,k+3));
        if (any(p < lo) || any(p >= hi)) return float4(gap,1);
        float2 a = d.active_window_geometry.xy + d.active_window_geometry.zw * 0.5;
        float2 center = float2(a.x, 1.0-a.y) * size;
        bool active = all(center > lo) && all(center < hi);
        float3 bg = d.background.rgb;
        float3 ink = color.rgb;
        float2 q = p - lo;
        if (q.y < 36) {
            ink = bg;
            if (q.x < 300) ink = atlas(t,size,float2(q.x,1000+36*i+q.y));
            if (active && hi.x-p.x < 140) ink = atlas(t,size,float2(140-hi.x+p.x,1300+q.y));
        }
        if (!active) ink = lerp(bg, ink, 0.70);
        float dist = length(p - clamp(p,lo+10,hi-10)) - 10;
        float3 border = lerp(bg,d.foreground.rgb,active ? 0.21 : 0.055);
        ink = lerp(ink,border,smoothstep(-1.5,-0.5,dist));
        return float4(lerp(ink,gap,smoothstep(-0.5,0.5,dist)),1);
    }
    return float4(gap,1);
}
