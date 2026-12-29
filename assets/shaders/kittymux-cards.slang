#language slang 2026
import kitty_custom_shader_types;

float4 sampleAt(KittyTextures t, float2 size, float2 p) {
    float4 c = t.backbuffer.Sample(float2(p.x / size.x, 1.0 - p.y / size.y));
    return float4(c.rgb/max(c.a,0.001), c.a);
}
float field(KittyTextures t, float2 size, int i) {
    float3 c = sampleAt(t, size, float2(4.5 + float(i), 0.5)).rgb;
    return dot(round(c*15.0),float3(256,16,1));
}
float3 dimmed(float3 bg, float3 ink) {
    return pow(lerp(pow(max(bg,0.0),float3(1.0/2.2)),pow(max(ink,0.0),float3(1.0/2.2)),0.70),float3(2.2));
}
public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float2 size = float2(d.viewport_size_pixels);
    float2 p = float2(t.pos.x, 1.0 - t.pos.y) * size;
    if (field(t,size,0) != 2871) return color;
    float n = field(t,size,1);
    float start = field(t,size,2);
    float h = field(t,size,3);
    float width = field(t,size,4);
    float4 gap = sampleAt(t,size,float2(3.5,3.5));
    if (p.x < width) {
        if (p.y < 1 || p.y >= start) return gap;
        return color;
    }
    float sc = h/36.0;
    float tiles = field(t,size,7);
    int first=0;
    if (tiles>0) {
        float2 uv=floor(p/8.0)+float2(0.5,start+0.5);
        int tile=int(round(sampleAt(t,size,uv).r*15.0));
        if (tile==0) return gap;
        if (tile==9) return color;
        if (tile==10) return float4(dimmed(d.background.rgb,color.rgb),color.a);
        first=tile-1;
        start+=tiles;
    }
    for (int i=first; i<8; i++) {
        if (float(i)>=n) break;
        int k=8+4*i;
        float2 lo=float2(field(t,size,k),field(t,size,k+1));
        float2 hi=float2(field(t,size,k+2),field(t,size,k+3));
        if (any(p<lo) || any(p>=hi)) continue;
        float2 a=d.active_window_geometry.xy+d.active_window_geometry.zw*0.5;
        float2 center=float2(a.x,1.0-a.y)*size;
        bool active=all(center>lo) && all(center<hi);
        float4 ink=sampleAt(t,size,p);
        float3 bg=d.background.rgb;
        float2 q=p-lo;
        float right=hi.x-p.x;
        if (q.y<h) {
            ink=float4(bg,field(t,size,6)/4095.0);
            if (q.x<width-2) ink.rgb=sampleAt(t,size,float2(q.x,start+h*i+q.y)).rgb;
            if (active && field(t,size,5)==float(i+1) && right<140*sc)
                ink.rgb=sampleAt(t,size,float2(140*sc-right,start+h*n+q.y)).rgb;
        }
        if (!active) ink.rgb=dimmed(bg,ink.rgb);
        float radius=min(10*sc,0.5*min(hi.x-lo.x,hi.y-lo.y));
        float dist=length(p-clamp(p,lo+radius,hi-radius))-radius;
        float3 line=lerp(bg,d.foreground.rgb,active ? 0.20 : 0.075);
        ink.rgb=lerp(ink.rgb,line,smoothstep(-sc-0.5,0.5-sc,dist));
        return lerp(ink,gap,smoothstep(-0.5,0.5,dist));
    }
    return gap;
}
