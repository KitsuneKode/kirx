// Time kitty's compiled custom shader on a real GPU, off screen (EGL device, no window, no display server). Every group is run as
// kitty runs it: one pass over the window after the other, in 16-bit colour, and the last one to the screen's 8 bits.
#define _GNU_SOURCE
#define GL_GLEXT_PROTOTYPES
#define EGL_EGLEXT_PROTOTYPES
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/gl.h>
#include <GL/glext.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <unistd.h>
static char *rd(const char *p, long *n) {
    FILE *f = fopen(p, "rb");
    if (!f) {
        perror(p);
        exit(2);
    }
    fseek(f, 0, 2);
    long l = ftell(f);
    rewind(f);
    if (l < 0 || l > 64 * 1024 * 1024)
        exit(2);
    char *b = malloc(l + 1);
    if (!b)
        exit(2);
    if (fread(b, 1, l, f) != (size_t)l)
        exit(2);
    b[l] = 0;
    if (n)
        *n = l;
    fclose(f);
    return b;
}
static GLuint sh(GLenum t, const char *p) {
    GLuint s = glCreateShader(t);
    const char *c = rd(p, 0);
    glShaderSource(s, 1, &c, 0);
    free((void *)c);
    glCompileShader(s);
    GLint ok;
    glGetShaderiv(s, GL_COMPILE_STATUS, &ok);
    if (!ok) {
        char l[4000];
        glGetShaderInfoLog(s, 4000, 0, l);
        puts(l);
        exit(3);
    }
    return s;
}
static int cmp(const void *a, const void *b) {
    double x = *(double *)a, y = *(double *)b;
    return (x > y) - (x < y);
}
static GLuint P, U;
static unsigned char ub[4096];
static void set(const char *n, const void *v, int sz) {
    GLuint i;
    glGetUniformIndices(P, 1, &n, &i);
    if (i == GL_INVALID_INDEX)
        return;
    GLint o;
    glGetActiveUniformsiv(P, 1, &i, GL_UNIFORM_OFFSET, &o);
    if (o < 0 || (size_t)(o + sz) > sizeof ub)
        exit(3);
    memcpy(ub + o, v, sz);
}
// What start_os_window_rendering and run_custom_end_shader do in kitty/shaders.c.
static int groups, skipped, keeps = -1; // and the group that writes the texture that stays from one frame to the next
static GLuint input, colour[4], target[4]; // two layers to go back and forth between, the kept one, the screen
enum { KEPT = 2, SCREEN = 3 };
static int load_groups(const char *shader) {
    char line[80], name[200];
    snprintf(name, sizeof name, "%s.groups", shader);
    FILE *f = fopen(name, "r");
    if (!f)
        return 0;
    for (float width; fscanf(f, "%79s %f", line, &width) == 2;) {
        if (!strcmp(line, "persist") && width == 1)
            keeps = groups;
        else if (strcmp(line, "persist") && strcmp(line, "default"))
            return 0;
        skipped |= (width < 1) << groups++; // a group without a pixel
    }
    fclose(f);
    return groups;
}
static GLuint texture(int w, int h, GLint format, const void *px) {
    GLuint t;
    glGenTextures(1, &t);
    glBindTexture(GL_TEXTURE_2D, t);
    glTexImage2D(GL_TEXTURE_2D, 0, format, w, h, 0, GL_RGBA, GL_UNSIGNED_BYTE, px);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    return t;
}
static int setup(int w, int h, const void *px) {
    if (input) {
        glDeleteTextures(1, &input);
        glDeleteTextures(4, colour);
        glDeleteFramebuffers(4, target);
    }
    input = texture(w, h, GL_SRGB8_ALPHA8, px);
    glGenFramebuffers(4, target);
    glViewport(0, 0, w, h);
    for (int i = 0; i < 4; i++) {
        colour[i] = texture(w, h, i == SCREEN ? GL_RGBA8 : GL_RGBA16, 0);
        glBindFramebuffer(GL_FRAMEBUFFER, target[i]);
        glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, colour[i], 0);
        if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE)
            return 0;
        glClearColor(.5, .5, .5, 1); // a new texture can hold anything: nothing may take this for its own
        glClear(GL_COLOR_BUFFER_BIT);
    }
    return 1;
}
// One frame: CHANGED when the focus, a tab or the cards moved, STORED 0.2 s later when that is kept, REST from then on.
enum { REST, STORED, CHANGED };
static void frame(int moment) {
    int layer = 0;
    GLuint from = input;
    for (int g = 0; g < groups; g++) {
        if ((g == keeps && moment == REST) || skipped >> g & 1)
            continue;
        int to = g == groups - 1 ? SCREEN : g == keeps ? KEPT : layer;
        glActiveTexture(GL_TEXTURE1);
        glBindTexture(GL_TEXTURE_2D, g == keeps ? from : colour[KEPT]);
        glActiveTexture(GL_TEXTURE0);
        glBindTexture(GL_TEXTURE_2D, from);
        glBindFramebuffer(GL_FRAMEBUFFER, target[to]);
        glUniform1i(glGetUniformLocation(P, "group_0"), g);
        glUniform1i(glGetUniformLocation(P, "convert_to_srgb_0"), to == SCREEN);
        glUniform1f(glGetUniformLocation(P, "animation_progress_0"), moment != CHANGED);
        glDrawArrays(GL_TRIANGLE_FAN, 0, 4);
        if (to == layer) {
            from = colour[layer];
            layer = !layer;
        }
    }
}
static double timed(GLuint query, int moment) {
    GLuint64 ns;
    glBeginQuery(GL_TIME_ELAPSED, query);
    frame(moment);
    glEndQuery(GL_TIME_ELAPSED);
    glFinish();
    glGetQueryObjectui64v(query, GL_QUERY_RESULT, &ns);
    return ns / 1e6;
}
// compare.py: draw every scene of a list once ("WIDTH HEIGHT INPUT COUNT", then COUNT lines "uniform a b c d") and print a hash of
// its pixels. With a directory in CARDS_GPU_OUT also keep them. CARDS_GPU_MOMENT=changed: the frame in which the cards moved.
// CARDS_GPU_MOMENT=lost: a frame at rest, and what was kept is gone.
static int scenes(const char *list, GLuint buffer) {
    FILE *f = fopen(list, "r");
    int w, h, count, n = 0;
    char input[400], name[80], path[500];
    if (!f)
        return 2;
    while (fscanf(f, "%d %d %399s %d", &w, &h, input, &count) == 4) {
        long length;
        unsigned char *px = (void *)rd(input, &length);
        if (w < 1 || h < 1 || w > 8192 || h > 8192 || length != (long)w * h * 4)
            return 2;
        memset(ub, 0, sizeof ub);
        unsigned size[] = {w, h};
        set("viewport_size_pixels_0", size, 8);
        for (int i = 0; i < count; i++) {
            float a[4];
            if (fscanf(f, "%79s %f %f %f %f", name, a, a + 1, a + 2, a + 3) != 5)
                return 2;
            set(name, a, strcmp(name, "mouse_pointer_hidden_0") ? 16 : 4);
        }
        glBindBuffer(GL_UNIFORM_BUFFER, buffer);
        glBufferData(GL_UNIFORM_BUFFER, sizeof ub, ub, GL_STATIC_DRAW);
        if (!setup(w, h, px))
            return 3;
        const char *moment = getenv("CARDS_GPU_MOMENT");
        if (!moment)
            frame(STORED);
        frame(moment && !strcmp(moment, "changed") ? CHANGED : REST);
        if (getenv("CARDS_GPU_TIME")) { // print the median of 100 frames instead
            double took[100];
            GLuint query;
            glGenQueries(1, &query);
            for (int i = -20; i < 100; i++) {
                double ms = timed(query, REST);
                if (i >= 0)
                    took[i] = ms;
            }
            qsort(took, 100, sizeof(double), cmp);
            printf("%d %.2f\n", n++, took[50]);
            free(px);
            continue;
        }
        glReadPixels(0, 0, w, h, GL_RGBA, GL_UNSIGNED_BYTE, px);
        if (glGetError() != GL_NO_ERROR)
            return 3;
        unsigned long long hash = 1469598103934665603ull;
        for (long i = 0; i < length; i++)
            hash = (hash ^ px[i]) * 1099511628211ull;
        printf("%d %016llx\n", n, hash);
        if (getenv("CARDS_GPU_OUT")) {
            snprintf(path, sizeof path, "%s/%d.raw", getenv("CARDS_GPU_OUT"), n);
            FILE *o = fopen(path, "wb");
            if (!o || fwrite(px, 1, length, o) != (size_t)length || fclose(o))
                return 2;
        }
        n++;
        free(px);
    }
    fclose(f);
    return n ? 0 : 2;
}
int main(int c, char **v) { // device panes shader gap_ms, or: device scenes LIST shader
    EGLDeviceEXT d[16];
    EGLint n = 0;
    PFNEGLQUERYDEVICESEXTPROC q = (void *)eglGetProcAddress("eglQueryDevicesEXT");
    PFNEGLGETPLATFORMDISPLAYEXTPROC gp = (void *)eglGetProcAddress("eglGetPlatformDisplayEXT");
    if (c != 2 && c != 5)
        return 2;
    if (!q || !gp || !q(16, d, &n))
        return 77;
    int k = atoi(v[1]);
    if (k < 0 || k >= n || k >= 16)
        return 77;
    EGLDisplay D = gp(EGL_PLATFORM_DEVICE_EXT, d[k], 0);
    if (!eglInitialize(D, 0, 0)) {
        return 77;
    }
    eglBindAPI(EGL_OPENGL_API);
    EGLint ca[] = {EGL_SURFACE_TYPE, EGL_PBUFFER_BIT, EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT, EGL_NONE};
    EGLConfig cf;
    EGLint nc = 0;
    eglChooseConfig(D, ca, &cf, 1, &nc);
    EGLint xa[] = {EGL_CONTEXT_MAJOR_VERSION,
                   3,
                   EGL_CONTEXT_MINOR_VERSION,
                   3,
                   EGL_CONTEXT_OPENGL_PROFILE_MASK,
                   EGL_CONTEXT_OPENGL_CORE_PROFILE_BIT,
                   EGL_NONE};
    EGLContext X = eglCreateContext(D, nc ? cf : 0, 0, xa);
    if (X == EGL_NO_CONTEXT || !eglMakeCurrent(D, 0, 0, X)) {
        return 77;
    }
    const char *renderer = (const char *)glGetString(GL_RENDERER);
    if (!renderer || strcasestr(renderer, "llvmpipe") || strcasestr(renderer, "softpipe") ||
        strcasestr(renderer, "swrast"))
        return 77;
    if (c == 2) {
        printf("device %d: %s\n", k, renderer);
        return 0;
    }
    int W = 2560, H = 1600;
    char f[200];
    int list = !strcmp(v[2], "scenes"), np = list ? 4 : atoi(v[2]);
    const char *shader = v[list ? 4 : 3];
    if (np != 1 && np != 4 && np != 8)
        return 2;
    char file[32];
    snprintf(file, sizeof(file), "in-%d.raw", np);
    GLuint vao;
    glGenVertexArrays(1, &vao);
    glBindVertexArray(vao);
    P = glCreateProgram();
    snprintf(f, 200, "%s.vert", shader);
    glAttachShader(P, sh(GL_VERTEX_SHADER, f));
    snprintf(f, 200, "%s.frag", shader);
    glAttachShader(P, sh(GL_FRAGMENT_SHADER, f));
    glLinkProgram(P);
    GLint ok;
    glGetProgramiv(P, GL_LINK_STATUS, &ok);
    if (!ok)
        return puts("link"), 3;
    glUseProgram(P);
    long length = W * H * 4;
    unsigned char *src = list ? calloc(1, length) : (void *)rd(file, &length), *fl = malloc(W * H * 4);
    if (!src || !fl || length != W * H * 4)
        return 2;
    for (int y = 0; y < H; y++)
        memcpy(fl + (H - 1 - y) * W * 4, src + y * W * 4, W * 4);
    if (!load_groups(shader) || !setup(W, H, fl))
        return fputs("no groups or no 16-bit colour\n", stderr), 3;
    float sr[] = {0, 1, 1, 0}, de[] = {-1, 1, 1, -1};
    float bg[] = {.004, .0056, .0086, 1}, fg[] = {.79, .85, .9, 1};
    int ff = 320;
    float side = (float)ff / W;
    int col = np < 2 ? 1 : np / 2;
    float cw = (1 - side) / col, ch = np < 2 ? 1 : .5;
    float aw[] = {side + .01, 1 - ch + .02, cw - .02, ch - .06}, ce[] = {side, 0, 1 - side, 1},
          mo[] = {.6, .5, .6, .5};
    unsigned sz[] = {W, H};
    set("src_rect_0", sr, 16);
    set("dest_rect_0", de, 16);
    set("background_0", bg, 16);
    set("foreground_0", fg, 16);
    set("active_window_geometry_0", aw, 16);
    set("central_area_0", ce, 16);
    set("mouse_pos_0", mo, 16);
    set("viewport_size_pixels_0", sz, 8);
    glGenBuffers(1, &U);
    glBindBuffer(GL_UNIFORM_BUFFER, U);
    glBufferData(GL_UNIFORM_BUFFER, 4096, ub, GL_STATIC_DRAW);
    glBindBufferBase(GL_UNIFORM_BUFFER, 0, U);
    glUniformBlockBinding(P, glGetUniformBlockIndex(P, "block_KittyCustomShaderData_0"), 0);
    glUniform1i(glGetUniformLocation(P, "backbuffer_0"), 0);
    glUniform1i(glGetUniformLocation(P, "persist_0"), 1);
    GLint L = glGetUniformLocation(P, "viewport_0");
    if (L >= 0)
        glUniform4f(L, 0, 0, 1, 1);
    L = glGetUniformLocation(P, "active_groups_0");
    if (L >= 0) {
        GLuint i;
        const char *nm = "active_groups_0";
        glGetUniformIndices(P, 1, &nm, &i);
        GLint ty;
        glGetActiveUniformsiv(P, 1, &i, GL_UNIFORM_TYPE, &ty);
        if (ty == GL_UNSIGNED_INT)
            glUniform1ui(L, ~0u);
        else if (ty == GL_UNSIGNED_INT_VEC4)
            glUniform4ui(L, ~0u, ~0u, ~0u, ~0u);
        else
            glUniform1i(L, -1);
    }
    if (list)
        return scenes(v[3], U);
    GLuint qy;
    glGenQueries(1, &qy);
    int gap = atoi(v[4]), N = gap ? 40 : 300;
    int moment = getenv("CARDS_GPU_MOMENT") ? atoi(getenv("CARDS_GPU_MOMENT")) : REST;
    double r[300];
    for (int i = -20; i < N; i++) {
        double ms = timed(qy, i == -20 ? STORED : moment);
        if (i >= 0)
            r[i] = ms;
        if (gap && i >= 0)
            usleep(gap * 1000);
    }
    // A disabled or bypassed shader can be very fast. Require the atlas
    // metadata to be masked and the header above the first pane to have ink.
    if (!strcmp(v[3], "kittymux-pxbar-cards")) {
        unsigned char strip[200 * 48 * 4], marker[4];
        glReadPixels(4, H - 1, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, marker);
        glReadPixels(ff + 24, H - 59, 200, 48, GL_RGBA, GL_UNSIGNED_BYTE, strip);
        int bright = 0;
        for (size_t j = 0; j < sizeof(strip); j += 4)
            bright += strip[j] > 120;
        if (marker[0] > 100 || !bright) {
            fputs("Missing cards or exposed metadata\n", stderr);
            return 3;
        }
    }
    qsort(r, N, sizeof(double), cmp);
    if (glGetError() != GL_NO_ERROR || r[N / 2] <= 0) {
        fputs("OpenGL query failed\n", stderr);
        return 3;
    }
    printf("%s %d %s %d %.4f %.4f\n", renderer, np, v[3], gap, r[N / 2], r[N * 95 / 100]);
    return 0;
}
