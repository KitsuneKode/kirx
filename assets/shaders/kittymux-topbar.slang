#language slang 2026
// The two clear margins carry the per-pixel hit map and icon-only title ink.
// See kittymux_tabhover.py. No Python mouse callback or animation loop.
import kitty_custom_shader_types;

struct Strip {
    int width;
    int screen;
    int height;
    int band;
    bool bottom;

    int3 address(int x, int n) {
        int y = n < band ? n : height - 1 - (n - band);
        return int3(x, bottom ? y : screen - 1 - y, 0);
    }
    float3 sampleAt(KittyTextures t, int index) {
        return t.backbuffer.tex.Load(address(index % width, index / width)).rgb;
    }
    int field(KittyTextures t, int index) {
        return int(dot(round(saturate(sampleAt(t, index)) * 15), float3(256, 16, 1)));
    }
}

float rounded(float2 p, float2 halfSize, float radius) {
    float2 q = abs(p) - halfSize + radius;
    return saturate(radius + 0.5 - length(max(q, 0.0)));
}

public float4 fragment_main(float4 color, KittyTextures t, KittyCustomShaderData d) {
    float4 a = d.central_area;
    bool bottom = a.y > 0.001;
    float2 size = float2(d.viewport_size_pixels);
    int height = int(round((bottom ? a.y : 1.0 - a.w) * size.y));
    float2 pos = float2(t.pos.x, bottom ? t.pos.y : 1.0 - t.pos.y) * size;
    float2 mouse = float2(d.mouse_pos.x, bottom ? d.mouse_pos.y : 1.0 - d.mouse_pos.y) * size;
    bool hover = mouse.y >= 0 && mouse.y < height && mouse.x >= 0 && mouse.x < size.x &&
                 d.mouse_pointer_hidden == 0 && d.active_window_padding.x <= 1;
    if (height < 20 || (pos.y >= height && (!hover || pos.y > height * 6))) return color;
    Strip bar = { int(size.x), int(size.y), height, 1, bottom };
    if (bar.field(t, 0) != 2675) return color;
    bar.band = bar.field(t, 2);
    if (pos.y < bar.band || (pos.y < height && pos.y >= height - bar.band)) {
        float4 bg = t.backbuffer.tex.Load(bar.address(1, 0) + int3(0, bottom ? height / 2 : -height / 2, 0));
        color = float4(bg.rgb / max(bg.a, 0.001), bg.a);
    }
    if (!hover) return color;
    float scale = float(bar.field(t, 1)) / 256.0;
    if (scale <= 0) return color;
    int slot = mouse.x < 5 ? 0 : bar.field(t, int(mouse.x));
    int j = bar.width + (slot - 1) * 8;
    float cx = 0;
    float halfWidth = 15;
    bool active = false;
    if (slot > 0) {
        int flags = bar.field(t, j + 1);
        active = (flags & 2) != 0;
        halfWidth = float(bar.field(t, j + 2)) / (2.0 * scale);
        cx = float(bar.field(t, j) + (flags & 1) * 4096) + halfWidth * scale;
    } else {
        float right = size.x - 6 * scale;
        float n = floor((right - mouse.x) / (30 * scale));
        cx = n >= 0 && n < 3 ? right - (n + 0.5) * 30 * scale : 21 * scale;
        if (abs(cx - mouse.x) > 15 * scale) return color;
    }

    if (pos.y >= height) {
        if (slot == 0 || d.mouse_button_pressed.x > 0.5) return color;
        int w = bar.field(t, j + 5);
        if (w <= 0) return color;
        int h = bar.field(t, j + 6);
        float l = clamp(round(cx - w * .5), 16 * scale, size.x - w - 16 * scale);
        float2 p = float2(pos.x - l, pos.y - height - round(8 * scale));
        if (bottom) p.y = h - p.y;
        float2 halfSize = float2(w, h) * .5;
        float band = rounded((p - halfSize) / scale, halfSize / scale + float2(9, 5), 7);
        if (band <= 0) return color;
        float3 bg = lerp(d.background.rgb, d.foreground.rgb, .045);
        float alpha = 0;
        if (all(p >= 0) && p.x < w && p.y < h) {
            int stride = bar.field(t, j + 7);
            float ratio = float(bar.field(t, 3)) / 4095.0;
            int offset = bar.field(t, j + 3) + 4096 * bar.field(t, j + 4);
            int sampleIndex = offset + int(p.y * ratio) * stride + int(p.x * ratio);
            int index = bar.width + bar.field(t, 4) * 8 + sampleIndex / 6;
            float3 values = bar.sampleAt(t, index);
            int pair = int(round(values[(sampleIndex / 2) % 3] * 255.0 / 4.0));
            alpha = float((pair >> ((sampleIndex % 2) * 3)) & 7) / 7.0;
        }
        return lerp(color, float4(lerp(bg, d.foreground.rgb, alpha), 1), band);
    }
    float2 local = (pos - float2(cx, height * 0.5)) / scale;
    float fill = rounded(local, float2(halfWidth - 1, 15), 9);
    float lift = d.mouse_button_pressed.x > 0.5 ? 0.10 : 0.055;
    float3 raised = lerp(sqrt(max(color.rgb, float3(0.0))), sqrt(max(d.foreground.rgb, float3(0.0))), lift * fill);
    color.rgb = raised * raised;
    if (slot > 0 && !active) {
        float2 v = abs(local - float2(halfWidth - 12, 0));
        float crossInk = saturate(1.6 - abs(v.x - v.y)) * saturate(4.0 - max(v.x, v.y));
        color.rgb = lerp(color.rgb, d.foreground.rgb, 0.8 * crossInk);
    }
    return color;
}
