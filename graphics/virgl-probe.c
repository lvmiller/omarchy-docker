/*
 * External-EGL VirGL smoke probe.
 *
 * Build against virglrenderer >= 1.1.1 (callback ABI v4), EGL, and desktop GL.
 * The probe intentionally uses no DRM render node, blob resources, Venus, or
 * native-DRM renderer flags.  Its output is one JSON object on stdout.
 */
#define _POSIX_C_SOURCE 200809L

#include <epoxy/egl.h>
#include <epoxy/gl.h>
#include <virgl/virglrenderer.h>

#include <ctype.h>
#include <errno.h>
#include <fcntl.h>
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <time.h>
#include <sys/uio.h>
#include <unistd.h>

#ifndef EGL_PLATFORM_SURFACELESS_MESA
#define EGL_PLATFORM_SURFACELESS_MESA 0x31DD
#endif

#ifndef VIRGL_CHECK_VERSION
#error "virglrenderer must provide virgl-version.h and VIRGL_CHECK_VERSION"
#endif

#if VIRGL_RENDERER_CALLBACKS_VERSION < 4
#error "virglrenderer callback ABI v4 is required for external EGLDisplay support"
#endif

#if !VIRGL_CHECK_VERSION(1, 1, 1)
#error "virglrenderer >= 1.1.1 is required"
#endif

/*
 * virglrenderer only installs virglrenderer.h.  These public-protocol values
 * are copied from virglrenderer 1.3.0's src/virgl_hw.h and
 * src/gallium/include/pipe/p_defines.h:
 *   struct virgl_box { uint32_t x, y, z, w, h, d; }
 *   PIPE_TEXTURE_2D = 2; PIPE_FORMAT_R8G8B8A8_UNORM = 67.
 */
struct virgl_box {
    uint32_t x;
    uint32_t y;
    uint32_t z;
    uint32_t w;
    uint32_t h;
    uint32_t d;
};

enum {
    PROBE_PIPE_TEXTURE_2D = 2,
    PROBE_FORMAT_R8G8B8A8_UNORM = 67,
    PROBE_CONTEXT_ID = 1,
    PROBE_RESOURCE_ID = 1,
    PROBE_WIDTH = 4,
    PROBE_HEIGHT = 3,
    PROBE_FENCE_ID = 0x5647524c,
    PROBE_FENCE_TIMEOUT_MS = 5000,
};

struct probe_state {
    EGLDisplay display;
    EGLConfig config;
    EGLContext root_context;
    GLuint root_texture;
    GLuint root_fbo;
    bool egl_initialized;
    bool renderer_initialized;
    bool guest_context_created;
    bool resource_created;
    bool resource_attached;
    bool resource_context_attached;
    volatile uint32_t fence_seen;
    unsigned int callback_contexts_created;
    unsigned int callback_contexts_destroyed;
    char egl_vendor[256];
    char egl_version[256];
    char gl_vendor[256];
    char gl_renderer[256];
    char gl_version[256];
    char failure_phase[64];
    char failure_detail[384];
};

static void copy_string(char *destination, size_t size, const char *source)
{
    if (source == NULL) {
        source = "";
    }
    (void)snprintf(destination, size, "%s", source);
}

static void set_failure(struct probe_state *state, const char *phase,
                        const char *format, ...)
{
    va_list arguments;

    copy_string(state->failure_phase, sizeof(state->failure_phase), phase);
    va_start(arguments, format);
    (void)vsnprintf(state->failure_detail, sizeof(state->failure_detail),
                    format, arguments);
    va_end(arguments);
}

static bool contains_case_insensitive(const char *haystack, const char *needle)
{
    size_t needle_length;

    if (haystack == NULL || needle == NULL || *needle == '\0') {
        return false;
    }
    needle_length = strlen(needle);
    for (; *haystack != '\0'; ++haystack) {
        size_t index;
        for (index = 0; index < needle_length; ++index) {
            if (haystack[index] == '\0' ||
                tolower((unsigned char)haystack[index]) !=
                    tolower((unsigned char)needle[index])) {
                break;
            }
        }
        if (index == needle_length) {
            return true;
        }
    }
    return false;
}

static bool extension_present(const char *extensions, const char *extension)
{
    size_t length;
    const char *position;

    if (extensions == NULL || extension == NULL || *extension == '\0') {
        return false;
    }
    length = strlen(extension);
    position = extensions;
    while ((position = strstr(position, extension)) != NULL) {
        const char before = position == extensions ? ' ' : position[-1];
        const char after = position[length];
        if ((before == ' ' || before == '\t') &&
            (after == ' ' || after == '\t' || after == '\0')) {
            return true;
        }
        position += length;
    }
    return false;
}

static bool hardware_d3d12_renderer(const char *renderer)
{
    static const char *const rejected[] = {
        "llvmpipe",
        "softpipe",
        "warp",
        "basic render driver",
        "swiftshader",
    };
    size_t index;

    if (!contains_case_insensitive(renderer, "d3d12")) {
        return false;
    }
    for (index = 0; index < sizeof(rejected) / sizeof(rejected[0]); ++index) {
        if (contains_case_insensitive(renderer, rejected[index])) {
            return false;
        }
    }
    return true;
}

static void print_json_string(const char *value)
{
    const unsigned char *character = (const unsigned char *)(value == NULL ? "" : value);

    putchar('"');
    while (*character != '\0') {
        switch (*character) {
        case '"':
            fputs("\\\"", stdout);
            break;
        case '\\':
            fputs("\\\\", stdout);
            break;
        case '\b':
            fputs("\\b", stdout);
            break;
        case '\f':
            fputs("\\f", stdout);
            break;
        case '\n':
            fputs("\\n", stdout);
            break;
        case '\r':
            fputs("\\r", stdout);
            break;
        case '\t':
            fputs("\\t", stdout);
            break;
        default:
            if (*character < 0x20) {
                (void)fprintf(stdout, "\\u%04x", *character);
            } else {
                putchar(*character);
            }
            break;
        }
        ++character;
    }
    putchar('"');
}

static void emit_result(const struct probe_state *state, bool success,
                        uint32_t capset1_version, uint32_t capset1_size,
                        uint32_t capset2_version, uint32_t capset2_size,
                        bool pixel_match)
{
    fputs("{\"probe\":\"virgl-external-egl\",\"success\":", stdout);
    fputs(success ? "true" : "false", stdout);
    fputs(",\"minimum_virglrenderer\":\"1.1.1 (callback ABI v4)\"", stdout);
    fputs(",\"egl_platform\":\"EGL_PLATFORM_SURFACELESS_MESA\"", stdout);
    fputs(",\"egl_vendor\":", stdout);
    print_json_string(state->egl_vendor);
    fputs(",\"egl_version\":", stdout);
    print_json_string(state->egl_version);
    fputs(",\"gl_vendor\":", stdout);
    print_json_string(state->gl_vendor);
    fputs(",\"gl_renderer\":", stdout);
    print_json_string(state->gl_renderer);
    fputs(",\"gl_version\":", stdout);
    print_json_string(state->gl_version);
    (void)fprintf(stdout,
                  ",\"external_egl_callbacks\":{\"created\":%u,\"destroyed\":%u}"
                  ",\"capsets\":{\"virgl\":{\"version\":%u,\"size\":%u},"
                  "\"virgl2\":{\"version\":%u,\"size\":%u}}"
                  ",\"resource_transfer_pixel_match\":%s"
                  ",\"renderer_fence_callback\":%s"
                  ",\"checks\":[\"surfaceless desktop GL uses a non-software D3D12 adapter\",\"D3D12 fence synchronization with stdin closed\",\"VirGL accepts caller-owned EGLDisplay and shared GL contexts\",\"VirGL capsets, texture transfer/readback, and fence callback work\"]"
                  ",\"full_guest_still_required\":[\"QEMU virtio-gpu device integration\",\"guest kernel and Mesa driver behavior\",\"Hyprland, remoting, and browser media behavior\"]"
                  ",\"features_not_requested\":[\"DRM\",\"Venus\",\"blob resources\",\"native DRM\"]",
                  state->callback_contexts_created,
                  state->callback_contexts_destroyed,
                  capset1_version, capset1_size,
                  capset2_version, capset2_size,
                  pixel_match ? "true" : "false",
                  state->fence_seen == PROBE_FENCE_ID ? "true" : "false");
    if (!success) {
        fputs(",\"failure\":{\"phase\":", stdout);
        print_json_string(state->failure_phase);
        fputs(",\"detail\":", stdout);
        print_json_string(state->failure_detail);
        putchar('}');
    }
    fputs("}\n", stdout);
}

static virgl_renderer_gl_context create_gl_context(
    void *cookie, int scanout_index, struct virgl_renderer_gl_ctx_param *parameters)
{
    struct probe_state *state = cookie;
    EGLint attributes[9];
    size_t count = 0;
    EGLContext context;
    const char *extensions;

    (void)scanout_index;
    if (state == NULL || state->display == EGL_NO_DISPLAY ||
        state->root_context == EGL_NO_CONTEXT || parameters == NULL ||
        !eglBindAPI(EGL_OPENGL_API)) {
        return NULL;
    }

    extensions = eglQueryString(state->display, EGL_EXTENSIONS);
    if ((parameters->major_ver > 0 || parameters->minor_ver > 0 ||
         parameters->compat_ctx) &&
        !extension_present(extensions, "EGL_KHR_create_context")) {
        return NULL;
    }
    if (parameters->major_ver > 0) {
        attributes[count++] = EGL_CONTEXT_MAJOR_VERSION_KHR;
        attributes[count++] = parameters->major_ver;
        attributes[count++] = EGL_CONTEXT_MINOR_VERSION_KHR;
        attributes[count++] = parameters->minor_ver;
    }
    if (parameters->compat_ctx) {
        attributes[count++] = EGL_CONTEXT_OPENGL_PROFILE_MASK_KHR;
        attributes[count++] = EGL_CONTEXT_OPENGL_COMPATIBILITY_PROFILE_BIT_KHR;
    }
    attributes[count] = EGL_NONE;

    context = eglCreateContext(state->display, state->config, state->root_context,
                               count == 0 ? NULL : attributes);
    if (context != EGL_NO_CONTEXT) {
        ++state->callback_contexts_created;
    }
    return (virgl_renderer_gl_context)context;
}

static void destroy_gl_context(void *cookie, virgl_renderer_gl_context context)
{
    struct probe_state *state = cookie;

    if (state != NULL && context != NULL) {
        if (eglDestroyContext(state->display, (EGLContext)context)) {
            ++state->callback_contexts_destroyed;
        }
    }
}

static int make_current(void *cookie, int scanout_index,
                        virgl_renderer_gl_context context)
{
    struct probe_state *state = cookie;
    EGLContext egl_context = (EGLContext)context;

    (void)scanout_index;
    if (state == NULL) {
        return -EINVAL;
    }
    if (eglMakeCurrent(state->display, EGL_NO_SURFACE, EGL_NO_SURFACE,
                       egl_context)) {
        return 0;
    }
    return -EIO;
}

static void *get_egl_display(void *cookie)
{
    struct probe_state *state = cookie;

    return state == NULL ? NULL : state->display;
}

static void write_fence(void *cookie, uint32_t fence)
{
    struct probe_state *state = cookie;

    if (state != NULL) {
        state->fence_seen = fence;
    }
}

static bool check_root_fbo(struct probe_state *state)
{
    static const unsigned char expected[] = {17, 93, 201, 255};
    unsigned char readback[sizeof(expected)] = {0};

    glGenTextures(1, &state->root_texture);
    glBindTexture(GL_TEXTURE_2D, state->root_texture);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MIN_FILTER, GL_NEAREST);
    glTexParameteri(GL_TEXTURE_2D, GL_TEXTURE_MAG_FILTER, GL_NEAREST);
    glTexImage2D(GL_TEXTURE_2D, 0, GL_RGBA8, 1, 1, 0, GL_RGBA,
                 GL_UNSIGNED_BYTE, NULL);
    glGenFramebuffers(1, &state->root_fbo);
    glBindFramebuffer(GL_FRAMEBUFFER, state->root_fbo);
    glFramebufferTexture2D(GL_FRAMEBUFFER, GL_COLOR_ATTACHMENT0,
                           GL_TEXTURE_2D, state->root_texture, 0);
    if (glCheckFramebufferStatus(GL_FRAMEBUFFER) != GL_FRAMEBUFFER_COMPLETE) {
        return false;
    }
    glClearColor(17.0f / 255.0f, 93.0f / 255.0f, 201.0f / 255.0f, 1.0f);
    glClear(GL_COLOR_BUFFER_BIT);
    /* QEMU closes its chardevs before EGL teardown: fd 0 must not become
     * the D3D12 NULL-event synchronous-wait sentinel. */
    if (close(STDIN_FILENO) != 0) {
        return false;
    }
    glFinish();
    glReadPixels(0, 0, 1, 1, GL_RGBA, GL_UNSIGNED_BYTE, readback);
    glBindFramebuffer(GL_FRAMEBUFFER, 0);
    return glGetError() == GL_NO_ERROR &&
           memcmp(readback, expected, sizeof(expected)) == 0;
}

static bool fill_capset(uint32_t capset, uint32_t *maximum_version,
                        uint32_t *maximum_size)
{
    void *caps;

    *maximum_version = 0;
    *maximum_size = 0;
    virgl_renderer_get_cap_set(capset, maximum_version, maximum_size);
    if (*maximum_size == 0) {
        return capset != 1;
    }
    caps = calloc(1, *maximum_size);
    if (caps == NULL) {
        return false;
    }
    virgl_renderer_fill_caps(capset, *maximum_version, caps);
    free(caps);
    return true;
}

static bool wait_for_fence(struct probe_state *state)
{
    struct timespec sleep_time = {.tv_sec = 0, .tv_nsec = 1000000};
    unsigned int elapsed;

    for (elapsed = 0; elapsed < PROBE_FENCE_TIMEOUT_MS; ++elapsed) {
        virgl_renderer_poll();
        if (state->fence_seen == PROBE_FENCE_ID) {
            return true;
        }
        (void)nanosleep(&sleep_time, NULL);
    }
    return false;
}

int main(void)
{
    struct probe_state state = {
        .display = EGL_NO_DISPLAY,
        .root_context = EGL_NO_CONTEXT,
    };
    struct virgl_renderer_callbacks callbacks = {
        .version = 4,
        .write_fence = write_fence,
        .create_gl_context = create_gl_context,
        .destroy_gl_context = destroy_gl_context,
        .make_current = make_current,
        .get_egl_display = get_egl_display,
    };
    EGLint egl_major = 0;
    EGLint egl_minor = 0;
    EGLint configuration_count = 0;
    const EGLint configuration_attributes[] = {
        EGL_SURFACE_TYPE, EGL_PBUFFER_BIT,
        EGL_RENDERABLE_TYPE, EGL_OPENGL_BIT,
        EGL_RED_SIZE, 8,
        EGL_GREEN_SIZE, 8,
        EGL_BLUE_SIZE, 8,
        EGL_ALPHA_SIZE, 8,
        EGL_NONE,
    };
    const char *egl_extensions;
    struct virgl_renderer_resource_create_args resource = {
        .handle = PROBE_RESOURCE_ID,
        .target = PROBE_PIPE_TEXTURE_2D,
        .format = PROBE_FORMAT_R8G8B8A8_UNORM,
        .bind = VIRGL_RES_BIND_SAMPLER_VIEW,
        .width = PROBE_WIDTH,
        .height = PROBE_HEIGHT,
        .depth = 1,
        .array_size = 1,
        .last_level = 0,
        .nr_samples = 0,
        .flags = 0,
    };
    struct virgl_renderer_resource_info resource_info = {0};
    struct virgl_box box = {
        .x = 0,
        .y = 0,
        .z = 0,
        .w = PROBE_WIDTH,
        .h = PROBE_HEIGHT,
        .d = 1,
    };
    unsigned char expected[PROBE_WIDTH * PROBE_HEIGHT * 4];
    unsigned char backing[sizeof(expected)];
    struct iovec iov = {
        .iov_base = backing,
        .iov_len = sizeof(backing),
    };
    uint32_t capset1_version = 0;
    uint32_t capset1_size = 0;
    uint32_t capset2_version = 0;
    uint32_t capset2_size = 0;
    bool pixel_match = false;
    bool success = false;
    int result;
    size_t pixel;
    /* Reserve stdin before EGL can allocate device descriptors, including
     * when this probe was invoked with standard input already closed. */
    if (fcntl(STDIN_FILENO, F_GETFD) < 0) {
        if (errno != EBADF || open("/dev/null", O_RDONLY) != STDIN_FILENO) {
            set_failure(&state, "probe-stdin", "cannot reserve standard input");
            goto cleanup;
        }
    }


    if (!epoxy_has_egl_extension(EGL_NO_DISPLAY, "EGL_EXT_platform_base") ||
        !epoxy_has_egl_extension(EGL_NO_DISPLAY, "EGL_MESA_platform_surfaceless")) {
        set_failure(&state, "egl-platform",
                    "Mesa surfaceless EGL client extensions are unavailable");
        goto cleanup;
    }
    state.display = eglGetPlatformDisplayEXT(EGL_PLATFORM_SURFACELESS_MESA,
                                             EGL_DEFAULT_DISPLAY, NULL);
    if (state.display == EGL_NO_DISPLAY) {
        set_failure(&state, "egl-display", "eglGetPlatformDisplayEXT returned EGL_NO_DISPLAY (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    if (!eglInitialize(state.display, &egl_major, &egl_minor)) {
        set_failure(&state, "egl-initialize", "eglInitialize failed (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    state.egl_initialized = true;
    copy_string(state.egl_vendor, sizeof(state.egl_vendor),
                eglQueryString(state.display, EGL_VENDOR));
    copy_string(state.egl_version, sizeof(state.egl_version),
                eglQueryString(state.display, EGL_VERSION));
    egl_extensions = eglQueryString(state.display, EGL_EXTENSIONS);
    if (!extension_present(egl_extensions, "EGL_KHR_surfaceless_context")) {
        set_failure(&state, "egl-extensions",
                    "EGL_KHR_surfaceless_context is unavailable");
        goto cleanup;
    }
    if (!eglBindAPI(EGL_OPENGL_API)) {
        set_failure(&state, "egl-bind-api", "eglBindAPI(EGL_OPENGL_API) failed (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    if (!eglChooseConfig(state.display, configuration_attributes, &state.config,
                         1, &configuration_count) || configuration_count != 1) {
        set_failure(&state, "egl-config", "eglChooseConfig failed (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    state.root_context = eglCreateContext(state.display, state.config,
                                          EGL_NO_CONTEXT, NULL);
    if (state.root_context == EGL_NO_CONTEXT) {
        set_failure(&state, "egl-root-context", "eglCreateContext failed (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    if (!eglMakeCurrent(state.display, EGL_NO_SURFACE, EGL_NO_SURFACE,
                        state.root_context)) {
        set_failure(&state, "egl-root-current", "eglMakeCurrent failed (0x%x)",
                    eglGetError());
        goto cleanup;
    }
    copy_string(state.gl_vendor, sizeof(state.gl_vendor),
                (const char *)glGetString(GL_VENDOR));
    copy_string(state.gl_renderer, sizeof(state.gl_renderer),
                (const char *)glGetString(GL_RENDERER));
    copy_string(state.gl_version, sizeof(state.gl_version),
                (const char *)glGetString(GL_VERSION));
    if (state.gl_vendor[0] == '\0' || state.gl_renderer[0] == '\0' ||
        state.gl_version[0] == '\0') {
        set_failure(&state, "gl-identity", "desktop OpenGL identity is unavailable");
        goto cleanup;
    }
    if (!hardware_d3d12_renderer(state.gl_renderer)) {
        set_failure(&state, "hardware-renderer",
                    "GL_RENDERER is not a D3D12 hardware adapter: %s",
                    state.gl_renderer);
        goto cleanup;
    }
    if (!check_root_fbo(&state)) {
        set_failure(&state, "root-fbo", "desktop GL FBO clear/readback failed");
        goto cleanup;
    }

    result = virgl_renderer_init(&state, 0, &callbacks);
    if (result != 0) {
        set_failure(&state, "virgl-init", "virgl_renderer_init failed (%d)", result);
        goto cleanup;
    }
    state.renderer_initialized = true;
    if (!fill_capset(1, &capset1_version, &capset1_size) ||
        capset1_version == 0) {
        set_failure(&state, "virgl-capset", "VirGL capset 1 could not be filled");
        goto cleanup;
    }
    if (!fill_capset(2, &capset2_version, &capset2_size)) {
        set_failure(&state, "virgl-capset", "VirGL2 capset could not be filled");
        goto cleanup;
    }
    result = virgl_renderer_context_create(PROBE_CONTEXT_ID,
                                           sizeof("virgl-probe") - 1,
                                           "virgl-probe");
    if (result != 0) {
        set_failure(&state, "virgl-context", "virgl_renderer_context_create failed (%d)",
                    result);
        goto cleanup;
    }
    state.guest_context_created = true;
    result = virgl_renderer_resource_create(&resource, NULL, 0);
    if (result != 0) {
        set_failure(&state, "virgl-resource", "virgl_renderer_resource_create failed (%d)",
                    result);
        goto cleanup;
    }
    state.resource_created = true;
    result = virgl_renderer_resource_attach_iov(PROBE_RESOURCE_ID, &iov, 1);
    if (result != 0) {
        set_failure(&state, "virgl-resource-backing",
                    "virgl_renderer_resource_attach_iov failed (%d)", result);
        goto cleanup;
    }
    state.resource_attached = true;
    virgl_renderer_ctx_attach_resource(PROBE_CONTEXT_ID, PROBE_RESOURCE_ID);
    state.resource_context_attached = true;
    result = virgl_renderer_resource_get_info(PROBE_RESOURCE_ID, &resource_info);
    if (result != 0 || resource_info.width != PROBE_WIDTH ||
        resource_info.height != PROBE_HEIGHT) {
        set_failure(&state, "virgl-resource-info",
                    "resource information is invalid (result=%d width=%u height=%u)",
                    result, resource_info.width, resource_info.height);
        goto cleanup;
    }
    for (pixel = 0; pixel < PROBE_WIDTH * PROBE_HEIGHT; ++pixel) {
        expected[pixel * 4 + 0] = (unsigned char)(17 + pixel * 13);
        expected[pixel * 4 + 1] = (unsigned char)(93 + pixel * 7);
        expected[pixel * 4 + 2] = (unsigned char)(201 - pixel * 11);
        expected[pixel * 4 + 3] = 255;
    }
    memcpy(backing, expected, sizeof(backing));
    result = virgl_renderer_transfer_write_iov(PROBE_RESOURCE_ID,
                                                PROBE_CONTEXT_ID, 0,
                                                PROBE_WIDTH * 4, 0, &box, 0,
                                                NULL, 0);
    if (result != 0) {
        set_failure(&state, "virgl-transfer-write",
                    "virgl_renderer_transfer_write_iov failed (%d)", result);
        goto cleanup;
    }
    memset(backing, 0, sizeof(backing));
    result = virgl_renderer_transfer_read_iov(PROBE_RESOURCE_ID,
                                               PROBE_CONTEXT_ID, 0,
                                               PROBE_WIDTH * 4, 0, &box, 0,
                                               NULL, 0);
    if (result != 0) {
        set_failure(&state, "virgl-transfer-read",
                    "virgl_renderer_transfer_read_iov failed (%d)", result);
        goto cleanup;
    }
    pixel_match = memcmp(backing, expected, sizeof(backing)) == 0;
    if (!pixel_match) {
        set_failure(&state, "virgl-readback",
                    "VirGL resource readback did not match uploaded changing pixels");
        goto cleanup;
    }
    result = virgl_renderer_create_fence(PROBE_FENCE_ID, PROBE_CONTEXT_ID);
    if (result != 0) {
        set_failure(&state, "virgl-fence-create",
                    "virgl_renderer_create_fence failed (%d)", result);
        goto cleanup;
    }
    if (!wait_for_fence(&state)) {
        set_failure(&state, "virgl-fence-wait",
                    "renderer fence callback did not arrive within %u ms",
                    PROBE_FENCE_TIMEOUT_MS);
        goto cleanup;
    }
    success = true;

cleanup:
    if (state.resource_context_attached) {
        virgl_renderer_ctx_detach_resource(PROBE_CONTEXT_ID, PROBE_RESOURCE_ID);
    }
    if (state.resource_attached) {
        struct iovec *detached_iov = NULL;
        int detached_count = 0;
        virgl_renderer_resource_detach_iov(PROBE_RESOURCE_ID, &detached_iov,
                                           &detached_count);
        if (detached_iov != &iov || detached_count != 1) {
            success = false;
            if (state.failure_phase[0] == '\0') {
                set_failure(&state, "virgl-resource-cleanup",
                            "resource backing detach returned unexpected mapping");
            }
        }
    }
    if (state.resource_created) {
        virgl_renderer_resource_unref(PROBE_RESOURCE_ID);
    }
    if (state.guest_context_created) {
        virgl_renderer_context_destroy(PROBE_CONTEXT_ID);
    }
    if (state.renderer_initialized) {
        virgl_renderer_cleanup(&state);
    }
    if (state.display != EGL_NO_DISPLAY && state.root_context != EGL_NO_CONTEXT) {
        (void)eglMakeCurrent(state.display, EGL_NO_SURFACE, EGL_NO_SURFACE,
                             state.root_context);
        if (state.root_fbo != 0) {
            glDeleteFramebuffers(1, &state.root_fbo);
        }
        if (state.root_texture != 0) {
            glDeleteTextures(1, &state.root_texture);
        }
        (void)eglMakeCurrent(state.display, EGL_NO_SURFACE, EGL_NO_SURFACE,
                             EGL_NO_CONTEXT);
        (void)eglDestroyContext(state.display, state.root_context);
    }
    if (state.egl_initialized) {
        (void)eglTerminate(state.display);
    }
    if (!success && state.failure_phase[0] == '\0') {
        set_failure(&state, "unknown", "probe stopped without a recorded failure");
    }
    emit_result(&state, success, capset1_version, capset1_size,
                capset2_version, capset2_size, pixel_match);
    return success ? EXIT_SUCCESS : EXIT_FAILURE;
}
