#include <fcntl.h>
#include <sys/select.h>
/*
 * eow-ps5-recomp — PS5 shaderc shim for runtime/nvn/vulkan/shaders.c.
 * Pre-translated SPIR-V is served from <data_root>/shader-cache; on a cache miss,
 * if <data_root>/shaderc_bridge.txt (format "ip:port") is present, forwards GLSL
 * over LAN TCP to scripts/shaderc_tcp_bridge.py so shaders compile live and cache
 * permanently to PS5 storage (Golden Rule Stage 2 -> 0-miss offline lock).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <arpa/inet.h>
#include <errno.h>
#include <netinet/in.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/socket.h>
#include <sys/time.h>
#include <unistd.h>

#include <shaderc/shaderc.h>
#include "port_plat_ps5.h"

struct shaderc_compiler {
    int dummy;
};

struct shaderc_compile_options {
    uint32_t env_version;
    shaderc_optimization_level opt_level;
};

struct shaderc_compilation_result {
    shaderc_compilation_status status;
    uint8_t *bytes;
    size_t length;
    char *error_msg;
};

static int g_bridge_checked = 0;
static char g_bridge_host[64];
static uint16_t g_bridge_port = 0;

static void load_bridge_config(void) {
    if (__atomic_load_n(&g_bridge_checked, __ATOMIC_ACQUIRE)) return;
    const char *env = getenv("EOW_SHADERC_BRIDGE");
    char line[128] = {0};
    if (env && *env) {
        snprintf(line, sizeof(line), "%s", env);
    } else {
        const char *root = port_ps5_data_root();
        if (root && *root) {
            char cfg[320];
            snprintf(cfg, sizeof(cfg), "%s/shaderc_bridge.txt", root);
            FILE *f = fopen(cfg, "rb");
            if (f) {
                if (fgets(line, sizeof(line), f)) {
                    line[strcspn(line, "\r\n \t")] = '\0';
                }
                fclose(f);
            }
        }
    }
    if (line[0]) {
        char *colon = strchr(line, ':');
        if (colon) {
            *colon = '\0';
            int p = atoi(colon + 1);
            if (p > 0 && p < 65536) {
                snprintf(g_bridge_host, sizeof(g_bridge_host), "%s", line);
                g_bridge_port = (uint16_t)p;
                fprintf(stderr, "[eow-ps5] shaderc TCP bridge configured: %s:%u\n",
                        g_bridge_host, (unsigned)g_bridge_port);
            }
        }
    }
    __atomic_store_n(&g_bridge_checked, 1, __ATOMIC_RELEASE);
}

static int send_all(int fd, const void *buf, size_t len) {
    const uint8_t *p = (const uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t n = send(fd, p + off, len - off, 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return -1;
        }
        off += (size_t)n;
    }
    return 0;
}

static int recv_all(int fd, void *buf, size_t len) {
    uint8_t *p = (uint8_t *)buf;
    size_t off = 0;
    while (off < len) {
        ssize_t n = recv(fd, p + off, len - off, 0);
        if (n <= 0) {
            if (n < 0 && errno == EINTR) continue;
            return -1;
        }
        off += (size_t)n;
    }
    return 0;
}

shaderc_compiler_t shaderc_compiler_initialize(void) {
    load_bridge_config();
    return (shaderc_compiler_t)calloc(1, sizeof(struct shaderc_compiler));
}

void shaderc_compiler_release(shaderc_compiler_t compiler) {
    free(compiler);
}

shaderc_compile_options_t shaderc_compile_options_initialize(void) {
    return (shaderc_compile_options_t)calloc(1, sizeof(struct shaderc_compile_options));
}

void shaderc_compile_options_release(shaderc_compile_options_t options) {
    free(options);
}

void shaderc_compile_options_set_target_env(
    shaderc_compile_options_t options,
    shaderc_target_env target,
    uint32_t version) {
    (void)target;
    if (options) options->env_version = version;
}

void shaderc_compile_options_set_optimization_level(
    shaderc_compile_options_t options,
    shaderc_optimization_level level) {
    if (options) options->opt_level = level;
}

shaderc_compilation_result_t shaderc_compile_into_spv(
    const shaderc_compiler_t compiler,
    const char *source_text,
    size_t source_text_size,
    shaderc_shader_kind shader_kind,
    const char *input_file_name,
    const char *entry_point_name,
    const shaderc_compile_options_t additional_options) {
    (void)compiler;
    (void)input_file_name;
    (void)entry_point_name;
    (void)additional_options;

    shaderc_compilation_result_t res =
        (shaderc_compilation_result_t)calloc(1, sizeof(struct shaderc_compilation_result));
    if (!res) return NULL;
    res->status = shaderc_compilation_status_compilation_error;

    load_bridge_config();
    if (!g_bridge_host[0] || g_bridge_port == 0 || !source_text || source_text_size == 0) {
        res->error_msg = strdup("PS5 offline shader mode: SPIR-V not found in pre-translated cache");
        return res;
    }

    int fd = socket(AF_INET, SOCK_STREAM, 0);
    if (fd < 0) {
        res->error_msg = strdup("shaderc bridge: socket() failed");
        return res;
    }
    struct sockaddr_in sa;
    memset(&sa, 0, sizeof(sa));
    sa.sin_len = (uint8_t)sizeof(sa);
    sa.sin_family = AF_INET;
    sa.sin_port = htons(g_bridge_port);
    if (inet_pton(AF_INET, g_bridge_host, &sa.sin_addr) != 1) {
        close(fd);
        res->error_msg = strdup("shaderc bridge: invalid IP");
        return res;
    }
    int flags = fcntl(fd, F_GETFL, 0);
    (void)fcntl(fd, F_SETFL, flags | O_NONBLOCK);
    int crc = connect(fd, (struct sockaddr *)&sa, sizeof(sa));
    if (crc != 0) {
        if (errno != EINPROGRESS) {
            int ce = errno;
            close(fd);
            char emsg[128];
            snprintf(emsg, sizeof(emsg), "shaderc bridge: connect(%s:%u) failed errno=%d",
                     g_bridge_host, (unsigned)g_bridge_port, ce);
            res->error_msg = strdup(emsg);
            return res;
        }
        fd_set wfds;
        FD_ZERO(&wfds);
        FD_SET(fd, &wfds);
        struct timeval ctv = { .tv_sec = 0, .tv_usec = 15000 }; /* 15 ms connect timeout */
        int sel = select(fd + 1, NULL, &wfds, NULL, &ctv);
        int so_err = 0;
        socklen_t slen = sizeof(so_err);
        if (sel <= 0 || getsockopt(fd, SOL_SOCKET, SO_ERROR, &so_err, &slen) != 0 || so_err != 0) {
            close(fd);
            res->error_msg = strdup("shaderc bridge: connect timeout/refused");
            return res;
        }
    }
    (void)fcntl(fd, F_SETFL, flags);
    struct timeval tv = { .tv_sec = 5, .tv_usec = 0 };
    (void)setsockopt(fd, SOL_SOCKET, SO_RCVTIMEO, &tv, sizeof(tv));
    (void)setsockopt(fd, SOL_SOCKET, SO_SNDTIMEO, &tv, sizeof(tv));

    uint32_t req_hdr[2] = { (uint32_t)shader_kind, (uint32_t)source_text_size };
    if (send_all(fd, req_hdr, sizeof(req_hdr)) != 0 ||
        send_all(fd, source_text, source_text_size) != 0) {
        close(fd);
        res->error_msg = strdup("shaderc bridge: send() failed");
        return res;
    }

    uint32_t resp_hdr[2] = { 1u, 0u };
    if (recv_all(fd, resp_hdr, sizeof(resp_hdr)) != 0) {
        close(fd);
        res->error_msg = strdup("shaderc bridge: recv header failed");
        return res;
    }

    uint32_t st = resp_hdr[0];
    uint32_t plen = resp_hdr[1];
    if (plen > 0 && plen < 16u * 1024u * 1024u) {
        uint8_t *buf = (uint8_t *)malloc(plen + 1u);
        if (!buf || recv_all(fd, buf, plen) != 0) {
            free(buf);
            close(fd);
            res->error_msg = strdup("shaderc bridge: recv payload failed");
            return res;
        }
        buf[plen] = '\0';
        close(fd);
        if (st == 0u && plen >= 20u && (plen % 4u) == 0u) {
            res->status = shaderc_compilation_status_success;
            res->bytes = buf;
            res->length = plen;
        } else {
            res->error_msg = (char *)buf;
        }
        return res;
    }

    close(fd);
    res->error_msg = strdup("shaderc bridge: empty response");
    return res;
}

void shaderc_result_release(shaderc_compilation_result_t result) {
    if (!result) return;
    free(result->bytes);
    free(result->error_msg);
    free(result);
}

shaderc_compilation_status shaderc_result_get_compilation_status(
    const shaderc_compilation_result_t result) {
    return result ? result->status : shaderc_compilation_status_internal_error;
}

size_t shaderc_result_get_length(const shaderc_compilation_result_t result) {
    return result ? result->length : 0;
}

const char *shaderc_result_get_bytes(const shaderc_compilation_result_t result) {
    return (result && result->bytes) ? (const char *)result->bytes : NULL;
}

const char *shaderc_result_get_error_message(const shaderc_compilation_result_t result) {
    return (result && result->error_msg) ? result->error_msg : "unknown shaderc error";
}
