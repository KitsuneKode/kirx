// Linux/glibc probe for the isolated Xvfb process only. Observe GLX dispatch and
// libpng without rebuilding kitty. Report intervals on CLOCK_MONOTONIC (ns).
#define _GNU_SOURCE
#include <link.h>
#include <GL/glx.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static long now(void) {
    struct timespec t;
    clock_gettime(CLOCK_MONOTONIC, &t);
    return t.tv_sec * 1000000000L + t.tv_nsec;
}
static void record(const char *name, long start, long span, long extra) {
    static FILE *file;
    if (!file) file = fopen(getenv("A2_TRACE"), "a");
    if (file) {
        fprintf(file, "%ld %s %ld %ld\n", start, name, span, extra);
        fflush(file);
    }
}
static typeof(glXGetProcAddress) *lookup;
static typeof(glTexImage2D) *upload;
static typeof(glXSwapBuffers) *swap;
static typeof(glFinish) *finish;
static typeof(glDrawArrays) *draw;
static long last, duration;
static void texture(GLenum target, GLint level, GLint format, GLsizei w, GLsizei h,
                    GLint border, GLenum external, GLenum type, const void *data) {
    long t = now();
    upload(target, level, format, w, h, border, external, type, data);
    if (data && h == 1440) record("upload", t, now()-t, w);
}
static void quad(GLenum mode, GLint first, GLsizei count) {
    if (count != 4 || !getenv("A2_FENCE")[0]) { draw(mode, first, count); return; }
    finish();
    last = now();
    draw(mode, first, count);
    finish();
    duration = now() - last;
}
#ifdef CARDS_FRAMES
#include "capture.h"
#endif
static void present(Display *d, GLXDrawable win) {
#ifdef CARDS_FRAMES
    capture();
#endif
    long t = now();
    swap(d, win);
    record("swap", t, now()-t, duration);
    duration = 0;
}
static __GLXextFuncPtr proc(const GLubyte *s) {
    __GLXextFuncPtr p = lookup(s);
    if (!strcmp((const char*)s, "glTexImage2D")) {
        upload = (typeof(upload))p;
        return (__GLXextFuncPtr)texture;
    }
    if (!strcmp((const char*)s, "glDrawArrays")) {
        finish = (typeof(finish))lookup((const GLubyte*)"glFinish");
        draw = (typeof(draw))p;
        return (__GLXextFuncPtr)quad;
    }
    return p;
}
unsigned int la_version(unsigned int version) { return version; }
unsigned int la_objopen(struct link_map *map, Lmid_t ns, uintptr_t *cookie) {
    (void)map; (void)ns; (void)cookie;
    return LA_FLG_BINDTO | LA_FLG_BINDFROM;
}
uintptr_t la_symbind64(Elf64_Sym *sym, unsigned int ndx, uintptr_t *ref,
                       uintptr_t *def, unsigned int *flags, const char *name) {
    (void)ndx; (void)ref; (void)def; (void)flags;
#define WATCH(n, slot, hook) if (!strcmp(name, #n)) { slot = (typeof(slot))sym->st_value; return (uintptr_t)hook; }
    WATCH(glXGetProcAddress, lookup, proc)
    WATCH(glXGetProcAddressARB, lookup, proc)
    WATCH(glXSwapBuffers, swap, present)
    return sym->st_value;
}
