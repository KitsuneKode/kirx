// Linux/glibc probe for the private kitty of smoke_cost.sh only: counts frames and the bytes handed to GL.
#define _GNU_SOURCE
#include <GL/glx.h>
#include <fcntl.h>
#include <link.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#include <sys/mman.h>
#include <unistd.h>

// frames, texture uploads, texture bytes, buffer bytes
static volatile uint64_t *n;
static typeof(glXGetProcAddress) *lookup;
static typeof(glXSwapBuffers) *swap;
static typeof(glTexImage2D) *image2d;
static typeof(glTexSubImage2D) *sub2d;
static void (*storage)(GLenum, GLsizeiptr, const void *, GLenum);

__attribute__((constructor)) static void start(void) {
    int fd = open(getenv("CARDS_FRAMES_OUT"), O_RDWR | O_CREAT, 0600);
    if (fd < 0 || ftruncate(fd, 64))
        abort();
    n = mmap(NULL, 64, PROT_READ | PROT_WRITE, MAP_SHARED, fd, 0);
    close(fd);
    if (n == MAP_FAILED)
        abort();
}
static void texture(GLsizei w, GLsizei h, GLenum format, const void *data) {
    if (!data)
        return;
    n[1]++;
    n[2] += (uint64_t)w * h * (format == GL_RED ? 1 : format == GL_RGB ? 3 : 4);
}
static void count_image(GLenum t, GLint l, GLint i, GLsizei w, GLsizei h, GLint b, GLenum f, GLenum k, const void *d) {
    texture(w, h, f, d);
    image2d(t, l, i, w, h, b, f, k, d);
}
static void count_sub(GLenum t, GLint l, GLint x, GLint y, GLsizei w, GLsizei h, GLenum f, GLenum k, const void *d) {
    texture(w, h, f, d);
    sub2d(t, l, x, y, w, h, f, k, d);
}
static void count_buffer(GLenum t, GLsizeiptr size, const void *d, GLenum use) {
    n[3] += size;
    storage(t, size, d, use);
}
static void present(Display *d, GLXDrawable win) {
    n[0]++;
    swap(d, win);
}
static __GLXextFuncPtr find(const GLubyte *name) {
    __GLXextFuncPtr real = lookup(name);
#define GIVE(text, slot, hook)                                                                               \
    if (real && !strcmp((const char *)name, text)) {                                                         \
        slot = (typeof(slot))real;                                                                           \
        return (__GLXextFuncPtr)hook;                                                                        \
    }
    GIVE("glTexImage2D", image2d, count_image)
    GIVE("glTexSubImage2D", sub2d, count_sub)
    GIVE("glBufferData", storage, count_buffer)
    return real;
}
unsigned int la_version(unsigned int version) { return version; }
unsigned int la_objopen(struct link_map *map, Lmid_t ns, uintptr_t *cookie) {
    (void)map, (void)ns, (void)cookie;
    return LA_FLG_BINDTO | LA_FLG_BINDFROM;
}
uintptr_t la_symbind64(Elf64_Sym *sym, unsigned int ndx, uintptr_t *ref, uintptr_t *def, unsigned int *flags,
                       const char *name) {
    (void)ndx, (void)ref, (void)def, (void)flags;
    if (!strcmp(name, "glXGetProcAddress") || !strcmp(name, "glXGetProcAddressARB")) {
        lookup = (typeof(lookup))sym->st_value;
        return (uintptr_t)find;
    }
    if (!strcmp(name, "glXSwapBuffers")) {
        swap = (typeof(swap))sym->st_value;
        return (uintptr_t)present;
    }
    return sym->st_value;
}
