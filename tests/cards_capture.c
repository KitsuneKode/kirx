// Linux/glibc probe for the isolated smoke_cards Xvfb only.
#define _GNU_SOURCE
#include <GL/glx.h>
#include <link.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <unistd.h>

static typeof(glXGetProcAddress) *lookup;
static typeof(glXSwapBuffers) *swap;
// Only enabled by smoke_cards in its private Xvfb. Sample before each GLX swap.
static void capture(void) {
    if (!lookup || access(getenv("CARDS_RECORD"), F_OK))
        return;
    typeof(glGetIntegerv) *get = (typeof(get))lookup((const GLubyte *)"glGetIntegerv");
    typeof(glReadPixels) *read_pixels = (typeof(read_pixels))lookup((const GLubyte *)"glReadPixels");
    GLint v[4];
    get(GL_VIEWPORT, v);
    if (v[2] > 4096 || v[2] < 100 || v[3] < 80)
        return;
    int above = getenv("KMX_ABOVE") && *getenv("KMX_ABOVE");
    int rows = above ? v[3] : 80;
    if (rows > 4096)
        return;
    unsigned char *buf = malloc(rows * 4 * v[2]);
    if (!buf)
        return;
    read_pixels(0, v[3] - rows, v[2], rows, GL_RGBA, GL_UNSIGNED_BYTE, buf);
    FILE *f = fopen(getenv("CARDS_FRAMES_OUT"), "ab");
    if (f) {
        if (above) {
            struct timespec ts;
            clock_gettime(CLOCK_MONOTONIC, &ts);
            double t = ts.tv_sec + ts.tv_nsec * 1e-9;
            fwrite(&t, sizeof(t), 1, f);
            fwrite(v + 3, sizeof(int), 1, f);
        }
        fwrite(v + 2, sizeof(int), 1, f);
        fwrite(buf, 4 * v[2], rows, f);
        fclose(f);
    }
    free(buf);
}

static void present(Display *d, GLXDrawable win) {
    const char *log = getenv("KMX_PRESENT_LOG");
    if (!log || !*log)
        capture();
    swap(d, win);
    // A separate pass for cadence. Never block a timed swap on pixel readback.
    if (log && *log && !access(getenv("CARDS_RECORD"), F_OK)) {
        struct timespec ts;
        clock_gettime(CLOCK_MONOTONIC, &ts);
        FILE *f = fopen(log, "a");
        if (f) {
            fprintf(f, "%.9f\n", ts.tv_sec + ts.tv_nsec * 1e-9);
            fclose(f);
        }
    }
}
unsigned int la_version(unsigned int version) { return version; }
unsigned int la_objopen(struct link_map *map, Lmid_t ns, uintptr_t *cookie) {
    (void)map;
    (void)ns;
    (void)cookie;
    return LA_FLG_BINDTO | LA_FLG_BINDFROM;
}
uintptr_t la_symbind64(Elf64_Sym *sym, unsigned int ndx, uintptr_t *ref, uintptr_t *def, unsigned int *flags,
                       const char *name) {
    (void)ndx;
    (void)ref;
    (void)def;
    (void)flags;
#define WATCH(n, slot, hook)                                                                                 \
    if (!strcmp(name, #n)) {                                                                                 \
        slot = (typeof(slot))sym->st_value;                                                                  \
        return (uintptr_t)hook;                                                                              \
    }
    WATCH(glXGetProcAddress, lookup, sym->st_value)
    WATCH(glXGetProcAddressARB, lookup, sym->st_value)
    WATCH(glXSwapBuffers, swap, present)
    return sym->st_value;
}
