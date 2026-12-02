/*
 * eow-ps5-recomp — Self-contained PS5 platform layer for EoWRecomp.
 * Implements both EoWRecomp's runtime/platform.h and port_plat_ps5.h core helpers:
 *   - Calibrated TSC clock via sceKernelReadTsc() (~11.8 ns vs ~20.3 us clock_gettime)
 *   - Multi-storage data root discovery (/app0/eow_data_root.txt -> /mnt/ext1 -> /mnt/ext0 -> /mnt/usb0 -> /data)
 *   - Per-user PS5 save directory isolation via sceUserServiceGetInitialUser()
 *   - Clean exit/re-exec via sceSystemServiceLoadExec("exit", NULL) / "/app0/eboot.bin"
 *   - 64 KiB demand-commit guest VA via ps5/port_mem_ps5.c + rt_fault_watch hook
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <errno.h>
#include <fcntl.h>
#include <pthread.h>
#include <signal.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <unistd.h>

#include <ps5platform/kernel.h>
#include <ps5platform/klog.h>

#include "port_plat_ps5.h"
#include "platform.h"

/* External PS5 kernel/system service symbols (provided by PS5 SDK stubs) */
extern uint64_t sceKernelReadTsc(void);
extern uint64_t sceKernelGetTscFrequency(void);
extern int32_t sceKernelUsleep(uint32_t microseconds);
extern int32_t scePthreadRename(pthread_t thread, const char *name);
extern int32_t scePthreadSetprio(pthread_t thread, int prio);
extern int32_t sceSystemServiceHideSplashScreen(void);
extern int32_t sceSystemServiceLoadExec(const char *path, const char *const *argv);
extern int32_t sceUserServiceInitialize(const void *params);
extern int32_t sceUserServiceGetInitialUser(int32_t *user_id);

/* Exports from ps5/port_mem_ps5.c */
extern int plat_mem_reserve(uint64_t addr, uint64_t n, int watch);
extern int plat_mem_decommit(uint64_t addr, uint64_t n);
extern int plat_mem_protect(uint64_t addr, uint64_t n, int prot);
extern void plat_mem_fault_hook(int (*fn)(uint64_t addr));

/* Weak EoWRecomp hooks */
extern uint64_t renderer_present_count(void) __attribute__((weak));
extern void kernel_dump_threads(void) __attribute__((weak));
extern void kernel_unstick(void) __attribute__((weak));
extern bool rt_fault_watch(uint64_t fault_addr, uint64_t host_pc) __attribute__((weak));

/* ---- Klog & multi-storage data root ---- */

static int g_async_preempt = 0;

void port_ps5_set_async_preempt(int enabled) { g_async_preempt = enabled ? 1 : 0; }
int port_ps5_get_async_preempt(void) { return g_async_preempt; }

void port_ps5_klog(const char *msg) {
    if (!msg) return;
    size_t len = strlen(msg);
    if (len > 0) {
        (void)write(STDERR_FILENO, msg, len);
    }
}

void port_ps5_klog_signal_safe(const char *msg) {
    if (!msg) return;
    size_t len = 0;
    while (msg[len]) len++;
    if (len > 0) {
        (void)write(STDERR_FILENO, msg, len);
    }
}

const char *port_ps5_data_root(void) {
    static char g_root[256];
    if (g_root[0]) return g_root;

    const char *env = getenv(PORT_ENV_PREFIX "_PS5_DATA_ROOT");
    if (env && *env) {
        snprintf(g_root, sizeof(g_root), "%s", env);
        return g_root;
    }

    FILE *f = fopen(PORT_PS5_DATA_MARKER, "rb");
    if (f) {
        char buf[256] = {0};
        if (fgets(buf, sizeof(buf), f)) {
            size_t n = strlen(buf);
            while (n > 0 && (buf[n - 1] == '\n' || buf[n - 1] == '\r' || buf[n - 1] == ' ')) {
                buf[--n] = '\0';
            }
            if (n > 0 && buf[0] == '/') {
                snprintf(g_root, sizeof(g_root), "%s", buf);
                fclose(f);
                return g_root;
            }
        }
        fclose(f);
    }

    static const char *const k_probes[] = {
        "/mnt/ext1/" PORT_DATA_SLUG,
        "/mnt/ext0/" PORT_DATA_SLUG,
        "/mnt/usb0/" PORT_DATA_SLUG,
        "/data/" PORT_DATA_SLUG,
    };
    struct stat st;
    for (size_t i = 0; i < sizeof(k_probes) / sizeof(k_probes[0]); i++) {
        if (stat(k_probes[i], &st) == 0 && S_ISDIR(st.st_mode)) {
            snprintf(g_root, sizeof(g_root), "%s", k_probes[i]);
            return g_root;
        }
    }

    snprintf(g_root, sizeof(g_root), "%s", PORT_PS5_DATA_ROOT);
    return g_root;
}

int port_ps5_user_save_dir(char *out, size_t cap) {
    if (!out || cap < 32) return -1;
    int32_t uid = 0;
    (void)sceUserServiceInitialize(NULL);
    if (sceUserServiceGetInitialUser(&uid) != 0) {
        uid = 0;
    }
    snprintf(out, cap, "%s/saves/user_%08x", port_ps5_data_root(), (uint32_t)uid);
    return 0;
}

void port_ps5_init_platform(void) {
    static int g_inited = 0;
    if (__atomic_exchange_n(&g_inited, 1, __ATOMIC_ACQ_REL)) return;
    (void)sceSystemServiceHideSplashScreen();
    (void)sceUserServiceInitialize(NULL);
    const char *root = port_ps5_data_root();
    (void)mkdir(root, 0777);
    char sub[320];
    snprintf(sub, sizeof(sub), "%s/logs", root);
    (void)mkdir(sub, 0777);
    snprintf(sub, sizeof(sub), "%s/saves", root);
    (void)mkdir(sub, 0777);
    snprintf(sub, sizeof(sub), "%s/shader-cache", root);
    (void)mkdir(sub, 0777);
}

/* ---- guest address space ---- */

bool plat_reserve_guest(uint64_t lo, uint64_t hi) {
    if (hi <= lo) return false;
    return plat_mem_reserve(lo, hi - lo, 0) == 0;
}

void plat_commit(uint64_t addr, uint64_t size) {
    if (size == 0) return;
    (void)port_ps5_mem_back_range(addr, size, 1);
}

bool plat_reset_guest(uint64_t lo, uint64_t hi) {
    if (hi <= lo) return false;
    return plat_mem_decommit(lo, hi - lo) == 0;
}

int plat_written_pages(uint64_t addr, uint64_t size, uint64_t *pages, int max, uint64_t *page) {
    (void)addr;
    (void)size;
    (void)pages;
    (void)max;
    (void)page;
    return -1;
}

int plat_protect(uint64_t addr, uint64_t size, int prot) {
    return plat_mem_protect(addr, size, prot);
}

/* ---- time & threading (calibrated TSC) ---- */

static uint64_t g_tsc_freq = 0;

uint64_t plat_now_ns(void) {
    uint64_t freq = __atomic_load_n(&g_tsc_freq, __ATOMIC_RELAXED);
    if (__builtin_expect(freq == 0, 0)) {
        freq = sceKernelGetTscFrequency();
        if (freq == 0) freq = 3500000000ull; /* PS5 Zen 2 nominal 3.5 GHz fallback */
        __atomic_store_n(&g_tsc_freq, freq, __ATOMIC_RELAXED);
    }
    uint64_t tsc = sceKernelReadTsc();
    __uint128_t ns = ((__uint128_t)tsc * 1000000000ull) / freq;
    return (uint64_t)ns;
}

void plat_sleep_ns(uint64_t ns) {
    if (ns == 0) return;
    uint64_t us = (ns + 999ull) / 1000ull;
    while (us > 0) {
        uint32_t chunk = us > 1000000u ? 1000000u : (uint32_t)us;
        (void)sceKernelUsleep(chunk);
        us -= chunk;
    }
}

void plat_sleep_until_ns(uint64_t t) {
    uint64_t now = plat_now_ns();
    if (t > now) {
        plat_sleep_ns(t - now);
    }
}

void plat_thread_priority(int prio) {
    int sce_prio = prio > 0 ? 512 : 700;
    (void)scePthreadSetprio(pthread_self(), sce_prio);
}

void plat_thread_realtime(uint64_t period_ns) {
    (void)period_ns;
    plat_thread_priority(1);
}

void plat_thread_name(const char *name) {
    if (name && *name) {
        (void)scePthreadRename(pthread_self(), name);
    }
}

uint32_t plat_thread_id(void) {
    return (uint32_t)(uintptr_t)pthread_self();
}

void plat_thread_core(int role) {
    (void)role;
}

void plat_frame_work(uint64_t busy_ns, uint64_t target_ns) {
    (void)busy_ns;
    (void)target_ns;
}

/* ---- process ---- */

void plat_init(void) {
    port_ps5_init_platform();
    const char *root = port_ps5_data_root();
    if (root && *root) {
        setenv("EOWRECOMP_DATA_ROOT", root, 0);
        char log_path[320];
        snprintf(log_path, sizeof(log_path), "%s/logs/eow.log", root);
        if (freopen(log_path, "w", stderr) != NULL) {
            setvbuf(stderr, NULL, _IOLBF, 0);
            (void)dup2(STDERR_FILENO, STDOUT_FILENO);
        }
    }
    setenv("EOWRECOMP_NO_LAUNCHER", "1", 0);
}

bool plat_exe_path(char *buf, size_t size) {
    if (!buf || size < 16) return false;
    snprintf(buf, size, "/app0/eboot.bin");
    return true;
}

void plat_exec(char *const argv[]) {
    const char *path = (argv && argv[0]) ? argv[0] : "/app0/eboot.bin";
    (void)sceSystemServiceLoadExec(path, (const char *const *)argv);
    _exit(1);
}

void plat_terminate(void) {
    fflush(stdout);
    fflush(stderr);
    (void)sceSystemServiceLoadExec("exit", NULL);
    _exit(0);
}

PlatProc plat_spawn(const char *const argv[], const char *log_path, bool append_log) {
    (void)argv;
    (void)log_path;
    (void)append_log;
    return 0;
}

int plat_proc_wait(PlatProc p, bool block) {
    (void)p;
    (void)block;
    return -1;
}

void plat_proc_kill(PlatProc p) {
    (void)p;
}

bool plat_remove_tree(const char *dir) {
    (void)dir;
    return false;
}

/* ---- diagnostics & watchdog ---- */

const char *plat_symbol(uint64_t pc, uint64_t *offset) {
    (void)pc;
    (void)offset;
    return NULL;
}

void plat_print_backtrace(void) {
    port_ps5_klog("[eow-ps5] backtrace requested (symbolize RIPs with llvm-addr2line base 0x400000)\n");
}

void plat_fatal_notice(void) {
    fflush(stderr);
    port_ps5_klog("[eow-ps5] FATAL: stopping process\n");
}

static int eow_ps5_fault_hook(uint64_t fault_addr) {
    if (rt_fault_watch && rt_fault_watch(fault_addr, 0)) {
        return 1;
    }
    return 0;
}

static void *eow_ps5_watchdog(void *arg) {
    (void)arg;
    plat_thread_name("eow_watchdog");
    uint64_t last = 0;
    int still = 0;
    bool seen_frame = false;
    int no_unstick = getenv("EOWRECOMP_NO_UNSTICK") != NULL;
    for (;;) {
        plat_sleep_ns(100000000ull);
        if (!renderer_present_count) continue;
        uint64_t cur = renderer_present_count();
        if (cur != last) {
            last = cur;
            still = 0;
            seen_frame = true;
            continue;
        }
        if (!seen_frame) continue;
        still++;
        if (still == 20 && kernel_dump_threads) kernel_dump_threads();
        if (!no_unstick && still >= 20 && still % 5 == 0 && kernel_unstick) kernel_unstick();
    }
    return NULL;
}

void plat_crash_handler_install(void) {
    static int g_installed = 0;
    if (!__atomic_exchange_n(&g_installed, 1, __ATOMIC_ACQ_REL)) {
        plat_mem_fault_hook(eow_ps5_fault_hook);
        if (!getenv("EOWRECOMP_NO_WATCHDOG")) {
            pthread_t wt;
            if (pthread_create(&wt, NULL, eow_ps5_watchdog, NULL) == 0) {
                pthread_detach(wt);
            }
        }
    }
}
