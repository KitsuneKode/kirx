// Linux/glibc probe for the isolated Xvfb process only. Observe GLX dispatch and
// libpng without rebuilding kitty. Report intervals on CLOCK_MONOTONIC (ns).
#define _GNU_SOURCE
#include <dlfcn.h>

#include <png.h>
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
static __thread long copies, begin;
static __thread png_rw_ptr reader;
static typeof(png_set_read_fn) *set_reader;
static typeof(png_destroy_read_struct) *destroy;
static void read_input(png_structp p, png_bytep data, size_t n) {
    long t = now();
    reader(p, data, n);
    copies += now() - t;
}
void png_set_read_fn(png_structp p, void *io, png_rw_ptr fn) {
    if (!set_reader) set_reader = dlsym(RTLD_NEXT, "png_set_read_fn");
    reader = fn;
    copies = 0;
    begin = now();
    set_reader(p, io, fn ? read_input : NULL);
}
void png_destroy_read_struct(png_structpp p, png_infopp i, png_infopp e) {
    if (!destroy) destroy = dlsym(RTLD_NEXT, "png_destroy_read_struct");
    destroy(p, i, e);
    if (begin) record("png", begin, now()-begin, copies);
    begin = 0;
}
