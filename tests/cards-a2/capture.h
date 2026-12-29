// Only enabled by smoke_cards in its private Xvfb. Sample before each GLX swap.
static void capture(void) {
    if (!lookup || access(getenv("CARDS_RECORD"), F_OK)) return;
    typeof(glGetIntegerv) *get = (typeof(get))lookup((const GLubyte*)"glGetIntegerv");
    typeof(glReadPixels) *read_pixels = (typeof(read_pixels))lookup((const GLubyte*)"glReadPixels");
    GLint v[4];
    get(GL_VIEWPORT,v);
    if (v[2] > 4096 || v[2] < 100 || v[3] < 80) return;
    unsigned char *buf = malloc(80*4*v[2]);
    if (!buf) return;
    read_pixels(0,v[3]-80,v[2],80,GL_RGBA,GL_UNSIGNED_BYTE,buf);
    FILE *f = fopen(getenv("CARDS_FRAMES_OUT"),"ab");
    if (f) {
        fwrite(v+2,sizeof(int),1,f);
        fwrite(buf,4*v[2],80,f);
        fclose(f);
    }
    free(buf);
}
