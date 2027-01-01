// What one frame costs kitty, seen from inside the private kitty of the feel rig (LD_AUDIT, glibc only; no product code changes).
// KMX_KITTY_FRAMES gets one line per picture: begin swap returned done gpu_ms (ns of CLOCK_MONOTONIC, except the last).
//   begin   the first drawing call of the picture (program, framebuffer, clear)
//   swap    kitty hands it over; returned: eglSwapBuffers is back
//   done    the chip has finished it: done - begin is the frame's whole cost
//   gpu_ms  time between the chip's first and last work on it (GL_TIMESTAMP at both ends)
// Not seen: kitty's work before it draws (reading keys, parsing, laying out the sidebar). The latency numbers include that.
// KMX_SLOW_MS=20 waits that long before each swap: the control that the rig must notice.
#define _GNU_SOURCE
#include <EGL/egl.h>
#include <GL/gl.h>
#include <GL/glext.h>
#include <link.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>

#define RING 64
typedef void (*Proc)(void);
static Proc (*lookup)(const char *);
static EGLBoolean (*swap_real)(EGLDisplay, EGLSurface);
static PFNGLQUERYCOUNTERPROC counter;
static PFNGLGENQUERIESPROC gen;
static PFNGLGETQUERYOBJECTUI64VPROC result;
static PFNGLGETQUERYOBJECTIVPROC state;
static PFNGLGETINTEGER64VPROC get64;
static PFNGLUSEPROGRAMPROC use_real;
static PFNGLBINDFRAMEBUFFERPROC bind_real;
static void (*clear_real)(GLbitfield);
static struct {
    int64_t begin, swap, back, offset;
    GLuint q[2];
} ring[RING];
static unsigned head, tail, open_frame;
static FILE *out;

static int64_t now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000LL + t.tv_nsec;
}
static void begin(void) {
    if (open_frame || !counter)
        return;
    open_frame = 1;
    ring[head % RING].begin = now();
    if (!ring[head % RING].q[0])
        gen(2, ring[head % RING].q);
    GLint64 chip = 0;      // the chip's clock beside ours, each time: they drift
    get64(GL_TIMESTAMP, &chip);
    ring[head % RING].offset = now() - chip;
    counter(ring[head % RING].q[0], GL_TIMESTAMP);
}
static void use(GLuint p) { begin(); use_real(p); }
static void bind(GLenum t, GLuint f) { begin(); bind_real(t, f); }
static void clear(GLbitfield m) { begin(); clear_real(m); }

static Proc find(const char *name) {
    Proc p = lookup(name);
#define WRAP(n, slot, hook)                                                                                  \
    if (!strcmp(name, n)) {                                                                                  \
        slot = (typeof(slot))p;                                                                              \
        return (Proc)hook;                                                                                   \
    }
    WRAP("glUseProgram", use_real, use)
    WRAP("glBindFramebuffer", bind_real, bind)
    WRAP("glClear", clear_real, clear)
    return p;
}
static EGLBoolean swap(EGLDisplay d, EGLSurface s) {
    if (!out) {
        out = fopen(getenv("KMX_KITTY_FRAMES"), "w");
        counter = (PFNGLQUERYCOUNTERPROC)lookup("glQueryCounter");
        gen = (PFNGLGENQUERIESPROC)lookup("glGenQueries");
        result = (PFNGLGETQUERYOBJECTUI64VPROC)lookup("glGetQueryObjectui64v");
        state = (PFNGLGETQUERYOBJECTIVPROC)lookup("glGetQueryObjectiv");
        get64 = (PFNGLGETINTEGER64VPROC)lookup("glGetInteger64v");
        return swap_real(d, s);
    }
    const char *slow = getenv("KMX_SLOW_MS");
    if (slow && *slow) {
        struct timespec t = {0, atol(slow) * 1000000L};
        nanosleep(&t, NULL);
    }
    if (!open_frame)
        return swap_real(d, s);
    unsigned i = head % RING;
    counter(ring[i].q[1], GL_TIMESTAMP);
    ring[i].swap = now();
    EGLBoolean ok = swap_real(d, s);
    ring[i].back = now();
    open_frame = 0;
    head++;
    while (tail < head) {      // only answers that are there: asking for more would stall the picture being measured
        unsigned j = tail % RING;
        GLint ready = 0;
        state(ring[j].q[1], GL_QUERY_RESULT_AVAILABLE, &ready);
        if (!ready && head - tail < RING - 1)
            break;
        GLuint64 a = 0, b = 0;
        result(ring[j].q[0], GL_QUERY_RESULT, &a);
        result(ring[j].q[1], GL_QUERY_RESULT, &b);
        fprintf(out, "%ld %ld %ld %ld %.3f\n", ring[j].begin, ring[j].swap, ring[j].back, (int64_t)b + ring[j].offset, (b - a) / 1e6);
        tail++;
    }
    fflush(out);
    return ok;
}

unsigned int la_version(unsigned int version) { return version; }
unsigned int la_objopen(struct link_map *map, Lmid_t ns, uintptr_t *cookie) {
    (void)map, (void)ns, (void)cookie;
    return LA_FLG_BINDTO | LA_FLG_BINDFROM;
}
uintptr_t la_symbind64(Elf64_Sym *sym, unsigned int ndx, uintptr_t *from, uintptr_t *to, unsigned int *flags, const char *name) {
    (void)ndx, (void)from, (void)to, (void)flags;
    if (!strcmp(name, "eglGetProcAddress")) {
        lookup = (typeof(lookup))sym->st_value;
        return (uintptr_t)find;
    }
    if (!strcmp(name, "eglSwapBuffers")) {
        swap_real = (typeof(swap_real))sym->st_value;
        return (uintptr_t)swap;
    }
    return sym->st_value;
}
