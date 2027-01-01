// A monitor made of software: the one Wayland client it expects is a nested Hyprland (aquamarine's Wayland backend).
//   screen SOCKET /dev/dri/renderDN LOG WxH@HZ [WxH@HZ…]     one mode per output, in the order Hyprland creates them
// It names the render node (that is where a nested Hyprland gets its allocator), takes each finished picture, waits for the
// graphics chip to finish it, and "shows" it at the next refresh of a fixed clock. Only then may Hyprland send the next one.
// It opens no card*, seat or input node, and it has no keyboard or pointer to offer.
// LOG, one line per picture: output commit ready flip changed. Times are CLOCK_MONOTONIC ns. `changed` counts the differing ones of
// every 4th pixel, one further along in each row, so no stroke of 4 pixels slips through, against the picture before it: 0 means the person would have seen nothing happen.
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <EGL/eglext.h>
#include <GL/gl.h>
#include <GL/glext.h>
#include <fcntl.h>
#include <gbm.h>
#include <linux/dma-buf.h>
#include <linux/sync_file.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/ioctl.h>
#include <sys/mman.h>
#include <sys/stat.h>
#include <sys/timerfd.h>
#include <time.h>
#include <unistd.h>
#include <wayland-server.h>

#include "dmabuf.h"
#include "xdg.h"

#define NS 1000000000LL
#define GL(ret, name, args) static ret(*name) args;
GL(GLuint, CreateShader, (GLenum))
GL(void, ShaderSource, (GLuint, GLsizei, const char *const *, const GLint *))
GL(void, CompileShader, (GLuint))
GL(GLuint, CreateProgram, (void))
GL(void, AttachShader, (GLuint, GLuint))
GL(void, LinkProgram, (GLuint))
GL(void, GetProgramiv, (GLuint, GLenum, GLint *))
GL(void, UseProgram, (GLuint))
GL(GLint, GetUniformLocation, (GLuint, const char *))
GL(void, Uniform1i, (GLint, GLint))
GL(void, ActiveTexture, (GLenum))
GL(void, GenVertexArrays, (GLsizei, GLuint *))
GL(void, BindVertexArray, (GLuint))
GL(void, GenFramebuffers, (GLsizei, GLuint *))
GL(void, BindFramebuffer, (GLenum, GLuint))
GL(void, FramebufferTexture2D, (GLenum, GLenum, GLenum, GLuint, GLint))
GL(void, GenQueries, (GLsizei, GLuint *))
GL(void, BeginQuery, (GLenum, GLuint))
GL(void, EndQuery, (GLenum))
GL(void, GetQueryObjectuiv, (GLuint, GLenum, GLuint *))
GL(void, ImageTexture, (GLenum, void *))

typedef struct Buffer {
    struct wl_resource *res;
    int planes, fd[4], w, h;
    uint32_t off[4], stride[4], fmt;
    uint64_t mod;
    EGLImageKHR image;
    GLuint tex;
} Buffer;

typedef struct Surface {
    struct wl_resource *res, *xdg, *top;
    int index, configured, attached;
    Buffer *pending, *next, *shown;       // attached, committed and waiting, on the "glass"
    struct wl_list callbacks, next_callbacks;
    int64_t commit, ready, flip, epoch, period;
    int timer;
    struct wl_event_source *fence, *tick;
} Surface;

static struct wl_display *display;
static struct wl_event_loop *loop;
static EGLDisplay egl;
static struct stat node;
static int table_fd, table_count, tops, mode_count;
static char **modes;
static FILE *out;
static GLuint fbo, query;

static int64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * NS + t.tv_nsec;
}
static void die(const char *why) {
    fprintf(stderr, "screen: %s\n", why);
    exit(1);
}
static void destroy(struct wl_client *c, struct wl_resource *r) {
    (void)c;
    wl_resource_destroy(r);
}

// ---- pictures
static GLuint texture(Buffer *b) {
    if (b->tex)
        return b->tex;
    EGLint a[40];
    int n = 0;
#define A(k, v) a[n++] = (k), a[n++] = (EGLint)(v)
    A(EGL_WIDTH, b->w);
    A(EGL_HEIGHT, b->h);
    A(EGL_LINUX_DRM_FOURCC_EXT, b->fmt);
    static const EGLint keys[3][5] = {{EGL_DMA_BUF_PLANE0_FD_EXT, EGL_DMA_BUF_PLANE0_OFFSET_EXT, EGL_DMA_BUF_PLANE0_PITCH_EXT,
                                       EGL_DMA_BUF_PLANE0_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE0_MODIFIER_HI_EXT},
                                      {EGL_DMA_BUF_PLANE1_FD_EXT, EGL_DMA_BUF_PLANE1_OFFSET_EXT, EGL_DMA_BUF_PLANE1_PITCH_EXT,
                                       EGL_DMA_BUF_PLANE1_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE1_MODIFIER_HI_EXT},
                                      {EGL_DMA_BUF_PLANE2_FD_EXT, EGL_DMA_BUF_PLANE2_OFFSET_EXT, EGL_DMA_BUF_PLANE2_PITCH_EXT,
                                       EGL_DMA_BUF_PLANE2_MODIFIER_LO_EXT, EGL_DMA_BUF_PLANE2_MODIFIER_HI_EXT}};
    for (int i = 0; i < b->planes && i < 3; i++) {
        A(keys[i][0], b->fd[i]);
        A(keys[i][1], b->off[i]);
        A(keys[i][2], b->stride[i]);
        if (b->mod != 0x00ffffffffffffffULL) {
            A(keys[i][3], b->mod & 0xffffffff);
            A(keys[i][4], b->mod >> 32);
        }
    }
    a[n] = EGL_NONE;
    PFNEGLCREATEIMAGEKHRPROC create = (PFNEGLCREATEIMAGEKHRPROC)eglGetProcAddress("eglCreateImageKHR");
    b->image = create(egl, EGL_NO_CONTEXT, EGL_LINUX_DMA_BUF_EXT, NULL, a);
    if (!b->image)
        die("cannot read the compositor's picture");
    glGenTextures(1, &b->tex);
    glBindTexture(GL_TEXTURE_2D, b->tex);
    ImageTexture(GL_TEXTURE_2D, b->image);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    return b->tex;
}
static void gl_start(const char *path) {
    int fd = open(path, O_RDWR | O_CLOEXEC);
    struct gbm_device *gbm = fd < 0 ? NULL : gbm_create_device(fd);
    if (!gbm || stat(path, &node))
        die("cannot open the render node");
    egl = eglGetPlatformDisplay(EGL_PLATFORM_GBM_KHR, gbm, NULL);
    if (!eglInitialize(egl, NULL, NULL) || !eglBindAPI(EGL_OPENGL_API))
        die("no EGL on the render node");
    EGLint want[] = {EGL_CONTEXT_MAJOR_VERSION, 3, EGL_CONTEXT_MINOR_VERSION, 3, EGL_NONE};
    EGLContext ctx = eglCreateContext(egl, EGL_NO_CONFIG_KHR, EGL_NO_CONTEXT, want);
    if (!ctx || !eglMakeCurrent(egl, EGL_NO_SURFACE, EGL_NO_SURFACE, ctx))
        die("no OpenGL 3.3 on the render node");
    printf("screen: %s on %s\n", glGetString(GL_RENDERER), path);
    fflush(stdout);
    if (strstr((const char *)glGetString(GL_RENDERER), "llvmpipe"))
        die("software drawing: not the graphics chip");
#define LOAD(n, real)                                                                                        \
    if (!(n = (void *)eglGetProcAddress(real)))                                                              \
        die("missing " real);
    LOAD(CreateShader, "glCreateShader") LOAD(ShaderSource, "glShaderSource") LOAD(CompileShader, "glCompileShader")
    LOAD(CreateProgram, "glCreateProgram") LOAD(AttachShader, "glAttachShader") LOAD(LinkProgram, "glLinkProgram")
    LOAD(GetProgramiv, "glGetProgramiv") LOAD(UseProgram, "glUseProgram") LOAD(Uniform1i, "glUniform1i")
    LOAD(GetUniformLocation, "glGetUniformLocation") LOAD(ActiveTexture, "glActiveTexture")
    LOAD(GenVertexArrays, "glGenVertexArrays") LOAD(BindVertexArray, "glBindVertexArray")
    LOAD(GenFramebuffers, "glGenFramebuffers") LOAD(BindFramebuffer, "glBindFramebuffer")
    LOAD(FramebufferTexture2D, "glFramebufferTexture2D") LOAD(GenQueries, "glGenQueries")
    LOAD(BeginQuery, "glBeginQuery") LOAD(EndQuery, "glEndQuery") LOAD(GetQueryObjectuiv, "glGetQueryObjectuiv")
    LOAD(ImageTexture, "glEGLImageTargetTexture2DOES")
    const char *vs = "#version 330\nvoid main(){vec2 p=vec2(gl_VertexID%2,gl_VertexID/2)*4.-1.;gl_Position=vec4(p,0,1);}";
    const char *fs = "#version 330\nuniform sampler2D a,b;out vec4 c;void main(){ivec2 p=ivec2(gl_FragCoord.xy);p.x=p.x*4+p.y%4;"
                     "if(texelFetch(a,p,0).rgb==texelFetch(b,p,0).rgb)discard;c=vec4(1);}";
    GLuint prog = CreateProgram(), v = CreateShader(GL_VERTEX_SHADER), f = CreateShader(GL_FRAGMENT_SHADER), vao, target;
    ShaderSource(v, 1, &vs, NULL), CompileShader(v), AttachShader(prog, v);
    ShaderSource(f, 1, &fs, NULL), CompileShader(f), AttachShader(prog, f);
    LinkProgram(prog);
    GLint ok;
    GetProgramiv(prog, GL_LINK_STATUS, &ok);
    if (!ok)
        die("the comparing shader does not build");
    UseProgram(prog);
    Uniform1i(GetUniformLocation(prog, "b"), 1);
    GenVertexArrays(1, &vao), BindVertexArray(vao);
    GenQueries(1, &query);
    glGenTextures(1, &target);
    glBindTexture(GL_TEXTURE_2D, target);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_R8, 4096, 4096, 0, GL_RED, GL_UNSIGNED_BYTE, NULL);
    GenFramebuffers(1, &fbo), BindFramebuffer(GL_FRAMEBUFFER, fbo);
    FramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0, GL_TEXTURE_2D, target, 0);

    // the formats this chip can draw to, with their layouts: what a real screen's feedback would name
    PFNEGLQUERYDMABUFFORMATSEXTPROC formats = (PFNEGLQUERYDMABUFFORMATSEXTPROC)eglGetProcAddress("eglQueryDmaBufFormatsEXT");
    PFNEGLQUERYDMABUFMODIFIERSEXTPROC mods = (PFNEGLQUERYDMABUFMODIFIERSEXTPROC)eglGetProcAddress("eglQueryDmaBufModifiersEXT");
    EGLint fmt[256], nf = 0;
    if (!formats || !mods || !formats(egl, 256, fmt, &nf))
        die("no dmabuf formats");
    struct Entry {
        uint32_t fmt, pad;
        uint64_t mod;
    } table[4096];
    for (int i = 0; i < nf; i++) {
        EGLuint64KHR m[64];
        EGLBoolean ext[64];
        EGLint nm = 0;
        mods(egl, fmt[i], 64, m, ext, &nm);
        for (int j = 0; j < nm && table_count < 4096; j++)
            if (!ext[j])
                table[table_count++] = (struct Entry){fmt[i], 0, m[j]};
    }
    table_fd = memfd_create("formats", MFD_CLOEXEC);
    if (write(table_fd, table, table_count * 16) != table_count * 16)
        die("format table");
}
static void compare(Surface *s) {
    if (!s->shown || s->shown->w != s->next->w || s->shown->h != s->next->h)
        return;
    GLuint a = texture(s->shown), b = texture(s->next);
    ActiveTexture(GL_TEXTURE1), glBindTexture(GL_TEXTURE_2D, a);
    ActiveTexture(GL_TEXTURE0), glBindTexture(GL_TEXTURE_2D, b);
    glViewport(0, 0, s->next->w / 4, s->next->h);
    BeginQuery(GL_SAMPLES_PASSED, query);
    glDrawArrays(GL_TRIANGLES, 0, 3);
    EndQuery(GL_SAMPLES_PASSED);
    glFlush();
}

// ---- the refresh clock
static int on_tick(int fd, uint32_t mask, void *data) {
    (void)mask;
    Surface *s = data;
    uint64_t n;
    if (read(fd, &n, 8) != 8 || !s->next)
        return 0;
    int first = !s->shown || s->shown->w != s->next->w || s->shown->h != s->next->h;
    compare(s);
    if (s->shown)
        wl_buffer_send_release(s->shown->res);
    s->shown = s->next, s->next = NULL;
    struct wl_resource *r, *tmp;
    wl_resource_for_each_safe(r, tmp, &s->next_callbacks) {
        wl_callback_send_done(r, s->flip / 1000000);
        wl_resource_destroy(r);
    }
    wl_display_flush_clients(display);
    GLuint changed = 1;
    if (!first)
        GetQueryObjectuiv(query, GL_QUERY_RESULT, &changed);
    fprintf(out, "%d %ld %ld %ld %u\n", s->index, s->commit, s->ready, s->flip, changed);
    fflush(out);
    return 0;
}
static int on_ready(int fd, uint32_t mask, void *data) {
    (void)mask;
    Surface *s = data;
    struct sync_fence_info fence[8] = {0};
    struct sync_file_info info = {.num_fences = 8, .sync_fence_info = (uintptr_t)fence};
    s->ready = s->commit;      // the kernel's own stamp of when the chip finished
    if (!ioctl(fd, SYNC_IOC_FILE_INFO, &info))
        for (unsigned i = 0; i < info.num_fences; i++)
            if ((int64_t)fence[i].timestamp_ns > s->ready)
                s->ready = fence[i].timestamp_ns;
    wl_event_source_remove(s->fence);
    s->fence = NULL;
    close(fd);
    int64_t flip = s->epoch + ((s->ready - s->epoch) / s->period + 1) * s->period;
    if (flip <= s->flip)
        flip = s->flip + s->period;
    s->flip = flip;
    struct itimerspec at = {.it_value = {flip / NS, flip % NS}};
    timerfd_settime(s->timer, TFD_TIMER_ABSTIME, &at, NULL);
    return 0;
}

// ---- wl_surface
static void gone(struct wl_resource *r) { wl_list_remove(wl_resource_get_link(r)); }
static void surface_attach(struct wl_client *c, struct wl_resource *r, struct wl_resource *b, int32_t x, int32_t y) {
    (void)c, (void)x, (void)y;
    Surface *s = wl_resource_get_user_data(r);
    s->pending = b ? wl_resource_get_user_data(b) : NULL;
    s->attached = 1;
}
static void surface_damage(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h) {
    (void)c, (void)r, (void)x, (void)y, (void)w, (void)h;
}
static void surface_frame(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    Surface *s = wl_resource_get_user_data(r);
    struct wl_resource *cb = wl_resource_create(c, &wl_callback_interface, 1, id);
    wl_resource_set_implementation(cb, NULL, NULL, gone);
    wl_list_insert(s->callbacks.prev, wl_resource_get_link(cb));
}
static void surface_region(struct wl_client *c, struct wl_resource *r, struct wl_resource *region) {
    (void)c, (void)r, (void)region;
}
static void surface_int(struct wl_client *c, struct wl_resource *r, int32_t v) { (void)c, (void)r, (void)v; }
static void surface_offset(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y) { (void)c, (void)r, (void)x, (void)y; }
static void surface_commit(struct wl_client *c, struct wl_resource *r) {
    (void)c;
    Surface *s = wl_resource_get_user_data(r);
    if (s->top && !s->configured) {
        s->configured = 1;
        s->index = tops++;
        int w, h;
        double hz;
        if (sscanf(modes[s->index < mode_count ? s->index : mode_count - 1], "%dx%d@%lf", &w, &h, &hz) != 3)
            die("a mode is WIDTHxHEIGHT@HZ");
        s->period = (int64_t)(NS / hz);
        s->epoch = now();
        struct wl_array states;
        wl_array_init(&states);
        xdg_toplevel_send_configure(s->top, w, h, &states);
        xdg_surface_send_configure(s->xdg, 1);
        return;
    }
    if (!s->attached || !s->pending || !s->top)
        return;
    s->attached = 0;
    if (s->next) {       // aquamarine keeps one picture in flight; anything else would make the numbers a lie
        fprintf(stderr, "screen: a second picture before the first was shown\n");
        wl_buffer_send_release(s->next->res);
        if (s->fence) {
            wl_event_source_remove(s->fence);
            s->fence = NULL;
        }
    }
    s->next = s->pending;
    s->commit = now();
    wl_list_insert_list(s->next_callbacks.prev, &s->callbacks);
    wl_list_init(&s->callbacks);
    struct dma_buf_export_sync_file sync = {.flags = DMA_BUF_SYNC_READ, .fd = -1};
    if (ioctl(s->next->fd[0], DMA_BUF_IOCTL_EXPORT_SYNC_FILE, &sync))
        die("the kernel gives no fence for the picture");
    s->fence = wl_event_loop_add_fd(loop, sync.fd, WL_EVENT_READABLE, on_ready, s);
}
static const struct wl_surface_interface surface_impl = {
    .destroy = destroy, .attach = surface_attach, .damage = surface_damage, .frame = surface_frame, .set_opaque_region = surface_region,
    .set_input_region = surface_region, .commit = surface_commit, .set_buffer_transform = surface_int, .set_buffer_scale = surface_int,
    .damage_buffer = surface_damage, .offset = surface_offset};
static void surface_gone(struct wl_resource *r) {
    Surface *s = wl_resource_get_user_data(r);
    if (s->fence)
        wl_event_source_remove(s->fence);
    wl_event_source_remove(s->tick);
    close(s->timer);
    s->next = s->shown = s->pending = NULL;      // kept, not freed: a few bytes, and callbacks may still be linked to it
}
static Surface *surfaces[64];
static int surface_total;
static void region_rect(struct wl_client *c, struct wl_resource *r, int32_t x, int32_t y, int32_t w, int32_t h) {
    (void)c, (void)r, (void)x, (void)y, (void)w, (void)h;
}
static const struct wl_region_interface region_impl = {.destroy = destroy, .add = region_rect, .subtract = region_rect};
static void create_surface(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    Surface *s = calloc(1, sizeof *s);
    if (surface_total == 64)
        die("too many surfaces");
    surfaces[surface_total++] = s;
    s->res = wl_resource_create(c, &wl_surface_interface, wl_resource_get_version(r), id);
    wl_list_init(&s->callbacks), wl_list_init(&s->next_callbacks);
    s->timer = timerfd_create(CLOCK_MONOTONIC, TFD_CLOEXEC | TFD_NONBLOCK);
    s->tick = wl_event_loop_add_fd(loop, s->timer, WL_EVENT_READABLE, on_tick, s);
    wl_resource_set_implementation(s->res, &surface_impl, s, surface_gone);
}
static void create_region(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    wl_resource_set_implementation(wl_resource_create(c, &wl_region_interface, wl_resource_get_version(r), id), &region_impl, NULL, NULL);
}
static const struct wl_compositor_interface compositor_impl = {.create_surface = create_surface, .create_region = create_region};

// ---- xdg_shell: one size, never moved
static void top_title(struct wl_client *c, struct wl_resource *r, const char *t) { (void)c, (void)r, (void)t; }
static const struct xdg_toplevel_interface top_impl = {.destroy = destroy, .set_title = top_title, .set_app_id = top_title};
static void top_gone(struct wl_resource *r) { ((Surface *)wl_resource_get_user_data(r))->top = NULL; }
static void get_toplevel(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    Surface *s = wl_resource_get_user_data(r);
    s->top = wl_resource_create(c, &xdg_toplevel_interface, wl_resource_get_version(r), id);
    wl_resource_set_implementation(s->top, &top_impl, s, top_gone);
}
static void ack(struct wl_client *c, struct wl_resource *r, uint32_t serial) { (void)c, (void)r, (void)serial; }
static const struct xdg_surface_interface xdg_surface_impl = {.destroy = destroy, .get_toplevel = get_toplevel, .ack_configure = ack,
                                                              .set_window_geometry = region_rect};
static void get_xdg_surface(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *surface) {
    Surface *s = wl_resource_get_user_data(surface);
    s->xdg = wl_resource_create(c, &xdg_surface_interface, wl_resource_get_version(r), id);
    wl_resource_set_implementation(s->xdg, &xdg_surface_impl, s, NULL);
}
static const struct xdg_wm_base_interface shell_impl = {.destroy = destroy, .get_xdg_surface = get_xdg_surface, .pong = ack};

// ---- linux-dmabuf
static const struct wl_buffer_interface buffer_impl = {.destroy = destroy};
static void buffer_gone(struct wl_resource *r) {
    Buffer *b = wl_resource_get_user_data(r);
    for (int i = 0; i < surface_total; i++) {
        Surface *s = surfaces[i];
        if (s->shown == b)
            s->shown = NULL;
        if (s->next == b)
            s->next = NULL;
        if (s->pending == b)
            s->pending = NULL;
    }
    if (b->tex)
        glDeleteTextures(1, &b->tex);
    if (b->image)
        ((PFNEGLDESTROYIMAGEKHRPROC)eglGetProcAddress("eglDestroyImageKHR"))(egl, b->image);
    for (int i = 0; i < b->planes; i++)
        close(b->fd[i]);
    free(b);
}
static void params_add(struct wl_client *c, struct wl_resource *r, int32_t fd, uint32_t plane, uint32_t off, uint32_t stride,
                       uint32_t hi, uint32_t lo) {
    (void)c;
    Buffer *b = wl_resource_get_user_data(r);
    if (plane >= 4 || (int)plane != b->planes)
        die("planes out of order");
    b->fd[plane] = fd, b->off[plane] = off, b->stride[plane] = stride, b->mod = (uint64_t)hi << 32 | lo;
    b->planes++;
}
static void params_immed(struct wl_client *c, struct wl_resource *r, uint32_t id, int32_t w, int32_t h, uint32_t fmt, uint32_t flags) {
    (void)flags;
    Buffer *b = wl_resource_get_user_data(r);
    wl_resource_set_user_data(r, NULL);
    b->w = w, b->h = h, b->fmt = fmt;
    b->res = wl_resource_create(c, &wl_buffer_interface, 1, id);
    wl_resource_set_implementation(b->res, &buffer_impl, b, buffer_gone);
}
static const struct zwp_linux_buffer_params_v1_interface params_impl = {.destroy = destroy, .add = params_add, .create_immed = params_immed};
static void create_params(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    struct wl_resource *p = wl_resource_create(c, &zwp_linux_buffer_params_v1_interface, wl_resource_get_version(r), id);
    wl_resource_set_implementation(p, &params_impl, calloc(1, sizeof(Buffer)), NULL);
}
static const struct zwp_linux_dmabuf_feedback_v1_interface feedback_impl = {.destroy = destroy};
static void get_feedback(struct wl_client *c, struct wl_resource *r, uint32_t id) {
    struct wl_resource *f = wl_resource_create(c, &zwp_linux_dmabuf_feedback_v1_interface, wl_resource_get_version(r), id);
    wl_resource_set_implementation(f, &feedback_impl, NULL, NULL);
    struct wl_array dev, idx;
    wl_array_init(&dev), wl_array_init(&idx);
    *(dev_t *)wl_array_add(&dev, sizeof(dev_t)) = node.st_rdev;
    for (int i = 0; i < table_count; i++)
        *(uint16_t *)wl_array_add(&idx, 2) = i;
    zwp_linux_dmabuf_feedback_v1_send_format_table(f, table_fd, table_count * 16);
    zwp_linux_dmabuf_feedback_v1_send_main_device(f, &dev);
    zwp_linux_dmabuf_feedback_v1_send_tranche_target_device(f, &dev);
    zwp_linux_dmabuf_feedback_v1_send_tranche_flags(f, 0);
    zwp_linux_dmabuf_feedback_v1_send_tranche_formats(f, &idx);
    zwp_linux_dmabuf_feedback_v1_send_tranche_done(f);
    zwp_linux_dmabuf_feedback_v1_send_done(f);
    wl_array_release(&dev), wl_array_release(&idx);
}
static void surface_feedback(struct wl_client *c, struct wl_resource *r, uint32_t id, struct wl_resource *s) {
    (void)s;
    get_feedback(c, r, id);
}
static const struct zwp_linux_dmabuf_v1_interface dmabuf_impl = {.destroy = destroy, .create_params = create_params,
                                                                 .get_default_feedback = get_feedback, .get_surface_feedback = surface_feedback};

// ---- globals
static void seat_bind(struct wl_client *c, void *data, uint32_t version, uint32_t id) {
    (void)data;
    struct wl_resource *r = wl_resource_create(c, &wl_seat_interface, version, id);
    wl_resource_set_implementation(r, NULL, NULL, NULL);
    wl_seat_send_capabilities(r, 0);      // no keyboard and no pointer, ever
}
static void bind(struct wl_client *c, void *data, uint32_t version, uint32_t id) {
    const void *impl = data;
    const struct wl_interface *face = impl == &compositor_impl ? &wl_compositor_interface
                                      : impl == &shell_impl    ? &xdg_wm_base_interface
                                                               : &zwp_linux_dmabuf_v1_interface;
    wl_resource_set_implementation(wl_resource_create(c, face, version, id), impl, NULL, NULL);
}

int main(int argc, char **argv) {
    if (argc < 5)
        die("usage: screen SOCKET RENDER_NODE LOG WxH@HZ…");
    modes = argv + 4, mode_count = argc - 4;
    out = fopen(argv[3], "w");
    if (!out)
        die("cannot write the log");
    gl_start(argv[2]);
    display = wl_display_create();
    loop = wl_display_get_event_loop(display);
    wl_display_init_shm(display);
    wl_global_create(display, &wl_compositor_interface, 6, (void *)&compositor_impl, bind);
    wl_global_create(display, &wl_seat_interface, 9, NULL, seat_bind);
    wl_global_create(display, &xdg_wm_base_interface, 6, (void *)&shell_impl, bind);
    wl_global_create(display, &zwp_linux_dmabuf_v1_interface, 4, (void *)&dmabuf_impl, bind);
    if (wl_display_add_socket(display, argv[1]))
        die("cannot open the socket");
    wl_display_run(display);
    return 0;
}
