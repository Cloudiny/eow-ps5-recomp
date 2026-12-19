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
#include <stdarg.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <sys/stat.h>
#include <time.h>
#include <ucontext.h>
#include <unistd.h>

#include <ps5platform/kernel.h>
#include <ps5platform/klog.h>
#include <ps5platform/libc.h>

#include "port_plat_ps5.h"
#include "platform.h"

/* PS5 title sandbox interpositions: libc's getcwd/realpath fault (__getcwd is
 * libkernel_sys-only), access() returns EPERM, and chdir() is sandbox-refused. */
static char g_ps5_cwd[1024];

int chdir(const char *path) {
    struct stat st;
    if (!path || !*path || stat(path, &st) != 0 || !S_ISDIR(st.st_mode)) {
        errno = ENOENT;
        return -1;
    }
    snprintf(g_ps5_cwd, sizeof(g_ps5_cwd), "%s", path);
    return 0;
}

char *getcwd(char *buf, size_t size) {
    if (g_ps5_cwd[0]) {
        if (!buf) return strdup(g_ps5_cwd);
        if (size == 0) { errno = EINVAL; return NULL; }
        if (strlen(g_ps5_cwd) + 1 > size) { errno = ERANGE; return NULL; }
        memcpy(buf, g_ps5_cwd, strlen(g_ps5_cwd) + 1);
        return buf;
    }
    return ps5_getcwd(buf, size);
}

char *realpath(const char *path, char *resolved) { return ps5_realpath(path, resolved); }
int access(const char *path, int mode) { return ps5_access(path, mode); }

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
extern void plat_mem_info(float *used_mb, float *total_mb, float *proc_mb);
extern int plat_mem_trim(void);

/* Weak EoWRecomp hooks */
extern uint64_t renderer_present_count(void) __attribute__((weak));
extern void kernel_dump_threads(void) __attribute__((weak));
extern void kernel_unstick(void) __attribute__((weak));
extern int kernel_sample_main_thread(pthread_t *out) __attribute__((weak));
extern bool rt_fault_watch(uint64_t fault_addr, uint64_t host_pc) __attribute__((weak));
extern void eow_nvn_shadow_stats(uint64_t *count, uint64_t *bytes) __attribute__((weak));
extern int eow_vk_live_tex_count(void) __attribute__((weak));
extern int eow_vk_chunk_count(void) __attribute__((weak));
extern uint64_t eow_vk_pipe_count(void) __attribute__((weak));

/* ---- Klog & multi-storage data root ---- */

static int g_async_preempt = 0;
static volatile int g_eow_log_fd = -1;
static volatile int g_eow_clean_exit = 0;

void port_ps5_set_async_preempt(int enabled) { g_async_preempt = enabled ? 1 : 0; }
int port_ps5_get_async_preempt(void) { return g_async_preempt; }

static void eow_ps5_atexit_log(void) {
    if (__atomic_load_n(&g_eow_clean_exit, __ATOMIC_ACQUIRE)) return;
    const char *msg = "[eow-ps5] UNEXPECTED atexit() triggered (non-clean exit)\n";
    port_ps5_klog_signal_safe(msg);
}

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
        int efd = __atomic_load_n(&g_eow_log_fd, __ATOMIC_RELAXED);
        if (efd >= 0) {
            (void)write(efd, msg, len);
        }
        int fd = open("/data/eow-ps5/logs/crash.log", O_WRONLY | O_CREAT | O_APPEND, 0666);
        if (fd >= 0) {
            (void)write(fd, msg, len);
            close(fd);
        }
        (void)write(STDERR_FILENO, msg, len);
    }
}

void eow_ps5_log_fatal(const char *fmt, ...) {
    char buf[1024];
    int n = snprintf(buf, sizeof(buf), "FATAL: ");
    size_t total = 0;
    if (n > 0 && (size_t)n < sizeof(buf)) {
        va_list ap;
        va_start(ap, fmt);
        int m = vsnprintf(buf + n, sizeof(buf) - (size_t)n, fmt, ap);
        va_end(ap);
        if (m > 0) {
            total = (size_t)n + (size_t)m;
            if (total >= sizeof(buf) - 1) total = sizeof(buf) - 2;
            if (total == 0 || buf[total - 1] != '\n') buf[total++] = '\n';
        }
    }
    if (total > 0) {
        int efd = __atomic_load_n(&g_eow_log_fd, __ATOMIC_RELAXED);
        if (efd >= 0) {
            (void)write(efd, buf, total);
        }
        (void)mkdir("/data/eow-ps5", 0777);
        (void)mkdir("/data/eow-ps5/logs", 0777);
        int fd = open("/data/eow-ps5/logs/crash.log", O_WRONLY | O_CREAT | O_APPEND, 0666);
        if (fd >= 0) {
            (void)write(fd, buf, total);
            close(fd);
        }
    }
}

void eow_ps5_vk_diag(const char *fmt, ...) {
    static int diag_lines = 0;
    int idx = __atomic_fetch_add(&diag_lines, 1, __ATOMIC_RELAXED);
    if (idx >= 200) return;
    (void)mkdir("/data/eow-ps5", 0777);
    (void)mkdir("/data/eow-ps5/logs", 0777);
    int flags = O_WRONLY | O_CREAT | (idx == 0 ? O_TRUNC : O_APPEND);
    int fd = open("/data/eow-ps5/logs/vk_diag.log", flags, 0666);
    if (fd < 0) return;
    char buf[512];
    va_list ap;
    va_start(ap, fmt);
    int n = vsnprintf(buf, sizeof(buf), fmt, ap);
    va_end(ap);
    if (n > 0) {
        size_t len = (size_t)n < sizeof(buf) ? (size_t)n : sizeof(buf) - 1;
        (void)write(fd, buf, len);
    }
    close(fd);
}

void eow_ps5_thread_altstack(void) {
    stack_t cur;
    if (sigaltstack(NULL, &cur) == 0 && !(cur.ss_flags & SS_DISABLE)) return;
    size_t sz = 64u * 1024u;
    void *sp = calloc(1, sz);
    if (!sp) return;
    stack_t ss;
    ss.ss_sp = sp;
    ss.ss_size = sz;
    ss.ss_flags = 0;
    (void)sigaltstack(&ss, NULL);
}

static int eow_mount_parent_exists(const char *path) {
    static const char *const k_mounts[] = { "/mnt/ext1", "/mnt/ext0", "/mnt/usb0" };
    struct stat st;
    for (size_t i = 0; i < sizeof(k_mounts) / sizeof(k_mounts[0]); i++) {
        size_t len = strlen(k_mounts[i]);
        if (strncmp(path, k_mounts[i], len) == 0 && (path[len] == '/' || path[len] == '\0')) {
            return (stat(k_mounts[i], &st) == 0 && S_ISDIR(st.st_mode)) ? 1 : 0;
        }
    }
    return 1;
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
            if (n > 0 && buf[0] == '/' && eow_mount_parent_exists(buf)) {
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
    if (!plat_mem_reserve(lo, hi - lo, 0)) return false;
    return plat_mem_protect(lo, hi - lo, PLAT_PROT_RW) != 0;
}

void plat_commit(uint64_t addr, uint64_t size) {
    if (size == 0) return;
    int prc = plat_mem_protect(addr, size, PLAT_PROT_RW);
    int brc = port_ps5_mem_back_range(addr, size, 1);
    if (!prc || !brc) {
        fprintf(stderr, "[eow-ps5] plat_commit(0x%llx, 0x%llx) protect=%d back=%d\n",
                (unsigned long long)addr, (unsigned long long)size, prc, brc);
    }
}

bool plat_reset_guest(uint64_t lo, uint64_t hi) {
    if (hi <= lo) return false;
    if (!plat_mem_decommit(lo, hi - lo)) return false;
    return plat_mem_protect(lo, hi - lo, PLAT_PROT_RW) != 0;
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
    return plat_mem_protect(addr, size, prot) ? 0 : -1;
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
    /* Keep fair scheduling on OrbisOS: strict RT priority (512) allows a busy guest
     * thread to starve vsync and the main game thread (700) for minutes. */
    (void)prio;
    (void)scePthreadSetprio(pthread_self(), 700);
}

void plat_thread_realtime(uint64_t period_ns) {
    /* vsync_thread sleeps 16.67ms and wakes for ~1us to signal vsync_event;
     * give it higher FIFO priority (512) than guest/worker threads (700) so
     * CPU-bound guest or shader work can never starve vsync delivery. */
    (void)period_ns;
    (void)scePthreadSetprio(pthread_self(), 512);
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

static volatile uint64_t g_sampled_rip = 0;
static volatile uint64_t g_sampled_rbp = 0;
static volatile uint64_t g_sampled_rsp = 0;
static volatile uint64_t g_sampled_bt[12];
static volatile int g_sampled_nbt = 0;
static volatile int g_sampled_ready = 0;

static void eow_rip_sig_handler(int sig, siginfo_t *si, void *uctx) {
    (void)sig;
    (void)si;
    const ucontext_t *uc = (const ucontext_t *)uctx;
    int n = 0;
    if (uc) {
        uint64_t rip = (uint64_t)uc->uc_mcontext.mc_rip;
        uint64_t rbp = (uint64_t)uc->uc_mcontext.mc_rbp;
        uint64_t rsp = (uint64_t)uc->uc_mcontext.mc_rsp;
        g_sampled_rip = rip;
        g_sampled_rbp = rbp;
        g_sampled_rsp = rsp;
        /* Walk frame pointers if valid within 1 MiB of rsp */
        uint64_t fp = rbp;
        for (int i = 0; i < 6 && fp >= rsp && fp < rsp + 0x100000ull && (fp & 7ull) == 0; i++) {
            uint64_t next_fp = ((const uint64_t *)(uintptr_t)fp)[0];
            uint64_t ret = ((const uint64_t *)(uintptr_t)fp)[1];
            if (ret >= 0x400000ull && ret < 0x20000000ull && n < 12) g_sampled_bt[n++] = ret;
            if (next_fp <= fp) break;
            fp = next_fp;
        }
        /* Also scan top 2 KiB of stack for PIE code return addresses */
        if (rsp > 0x100000ull && (rsp & 7ull) == 0) {
            const uint64_t *sp = (const uint64_t *)(uintptr_t)rsp;
            for (int i = 0; i < 256 && n < 12; i++) {
                uint64_t v = sp[i];
                if (v >= 0x400000ull && v < 0x20000000ull) {
                    int dup = 0;
                    for (int j = 0; j < n; j++) if (g_sampled_bt[j] == v) { dup = 1; break; }
                    if (!dup) g_sampled_bt[n++] = v;
                }
            }
        }
    }
    g_sampled_nbt = n;
    __atomic_store_n(&g_sampled_ready, 1, __ATOMIC_RELEASE);
}

static void eow_crash_sig_handler(int sig, siginfo_t *si, void *uctx) {
    char buf[256];
    uintptr_t addr = si ? (uintptr_t)si->si_addr : 0;
    const ucontext_t *uc = (const ucontext_t *)uctx;
    uint64_t rip = uc ? (uint64_t)uc->uc_mcontext.mc_rip : 0;
    int n = snprintf(buf, sizeof(buf),
                     "[eow-ps5] FATAL SIGNAL sig=%d code=%d addr=0x%llx rip=0x%llx (rel=0x%llx)\n",
                     sig, si ? si->si_code : 0, (unsigned long long)addr,
                     (unsigned long long)rip,
                     (unsigned long long)(rip >= 0x400000ull ? rip - 0x400000ull : rip));
    if (n > 0) {
        port_ps5_klog_signal_safe(buf);
    }
    _exit(128 + sig);
}

static void *eow_watchdog_thread(void *arg) {
    (void)arg;
    plat_thread_name("eow-watchdog");
    for (int tick = 1; tick <= 3; ++tick) {
        plat_sleep_ns(6000000000ull); /* 6s */
        uint64_t pres = renderer_present_count ? renderer_present_count() : 0;
        fprintf(stderr, "[eow-ps5] watchdog tick=%d presents=%llu\n",
                tick, (unsigned long long)pres);
        if (pres == 0 && kernel_dump_threads) {
            kernel_dump_threads();
        }
        fflush(stderr);
    }
    return NULL;
}

void plat_init(void) {
    port_ps5_init_platform();
    const char *root = port_ps5_data_root();
    if (root && *root) {
        setenv("EOWRECOMP_DATA_ROOT", root, 0);
        char save_path[320];
        int32_t uid = 0;
        if (sceUserServiceGetInitialUser && sceUserServiceGetInitialUser(&uid) == 0 && uid != 0) {
            snprintf(save_path, sizeof(save_path), "%s/saves/user_%08x", root, (uint32_t)uid);
        } else {
            snprintf(save_path, sizeof(save_path), "%s/saves/user_default", root);
        }
        (void)mkdir(save_path, 0777);
        setenv("EOWRECOMP_SAVE_DIR", save_path, 0);
        char cfg_path[320];
        snprintf(cfg_path, sizeof(cfg_path), "%s/eowrecomp.ini", root);
        setenv("EOWRECOMP_SETTINGS", cfg_path, 0);
        char mesa_path[320];
        snprintf(mesa_path, sizeof(mesa_path), "%s/mesa-cache", root);
        (void)mkdir(mesa_path, 0777);
        setenv("MESA_SHADER_CACHE_DIR", mesa_path, 0);
        /* 2 background RADV pipeline workers keep new-area compilation responsive while
         * halving Mesa/RADV compiler FMEM usage (~700 MiB FMEM budget on PS5). */
        setenv("EOWRECOMP_SHADER_THREADS", "2", 0);
        /* Redirect stdout/stderr to /dev/null unless EOWRECOMP_VERBOSE_LOG=1 is set:
         * PS5 libc's stderr flushes synchronously on every fprintf(), causing 700-1800ms
         * VFS stalls during [audren]/[shader]/[vk] log bursts. Heartbeat telemetry is
         * written cleanly every 2s to /data/eow-ps5/logs/eow.log by eow_ps5_watchdog. */
        (void)mkdir("/data/eow-ps5", 0777);
        (void)mkdir("/data/eow-ps5/logs", 0777);
        char vflag[320];
        snprintf(vflag, sizeof(vflag), "%s/verbose.flag", root);
        int verbose = (getenv("EOWRECOMP_VERBOSE_LOG") != NULL) ||
                      (access(vflag, F_OK) == 0) ||
                      (access("/data/eow-ps5/verbose.flag", F_OK) == 0);
        const char *log_target = verbose
                                     ? "/data/eow-ps5/logs/verbose.log"
                                     : "/dev/null";
        if (freopen(log_target, "w", stderr) != NULL) {
            int fd = fileno(stderr);
            if (fd >= 0) {
                if (fd != STDERR_FILENO) (void)dup2(fd, STDERR_FILENO);
                (void)dup2(fd, STDOUT_FILENO);
            }
        }
    }
    struct sigaction sa;
    memset(&sa, 0, sizeof(sa));
    sa.sa_sigaction = eow_crash_sig_handler;
    sa.sa_flags = SA_SIGINFO;
    /* NOTE: SIGSEGV and SIGBUS are owned by ps5/port_mem_ps5.c for 64 KiB lazy
     * demand-commit of the guest VA window (0x7000000000..); never override them here. */
    (void)signal(SIGSYS, SIG_IGN);
    (void)signal(SIGPIPE, SIG_IGN);
    (void)sigaction(SIGILL, &sa, NULL);
    (void)sigaction(SIGABRT, &sa, NULL);
    (void)sigaction(SIGTRAP, &sa, NULL);
    (void)atexit(eow_ps5_atexit_log);
    struct sigaction sa_rip;
    memset(&sa_rip, 0, sizeof(sa_rip));
    sa_rip.sa_sigaction = eow_rip_sig_handler;
    sa_rip.sa_flags = SA_SIGINFO | SA_RESTART;
    (void)sigaction(SIGUSR2, &sa_rip, NULL);
    setenv("EOWRECOMP_NO_LAUNCHER", "1", 0);
    pthread_t wd;
    if (pthread_create(&wd, NULL, eow_watchdog_thread, NULL) == 0) {
        (void)pthread_detach(wd);
    }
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
    __atomic_store_n(&g_eow_clean_exit, 1, __ATOMIC_RELEASE);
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

volatile const char *g_eow_ps5_stage = "init";

static void *eow_ps5_watchdog(void *arg) {
    (void)arg;
    plat_thread_name("eow_watchdog");
    uint64_t last = 0;
    int still = 0;
    bool seen_frame = false;
    /* kernel_unstick() zeroes guest condvar words and is strictly opt-in (EOWRECOMP_UNSTICK=1);
     * firing it during a >2s shader compile corrupts live guest condvars and causes freezes. */
    int do_unstick = getenv("EOWRECOMP_UNSTICK") != NULL;
    (void)rename("/data/eow-ps5/logs/eow.log", "/data/eow-ps5/logs/eow.prev.log");
    int hb_fd = open("/data/eow-ps5/logs/eow.log", O_WRONLY | O_CREAT | O_TRUNC, 0666);
    __atomic_store_n(&g_eow_log_fd, hb_fd, __ATOMIC_RELEASE);
    if (hb_fd >= 0) {
        const char *hdr = "[eow-ps5] watchdog started (v0.2.0)\n";
        (void)write(hb_fd, hdr, strlen(hdr));
    }
    uint64_t hb_last_pres = 0;
    uint64_t hb_last_ns = plat_now_ns();
    int hb_ticks = 0;
    for (;;) {
        uint64_t t_before = plat_now_ns();
        plat_sleep_ns(100000000ull);
        uint64_t t_after = plat_now_ns();
        uint64_t dt_sleep_ms = (t_after - t_before) / 1000000ull;
        uint64_t cur = renderer_present_count ? renderer_present_count() : 0;
        if (++hb_ticks >= 20 && hb_fd >= 0) {
            hb_ticks = 0;
            double dt_s = (double)(t_after - hb_last_ns) / 1e9;
            double fps = dt_s > 0.01 ? (double)(cur - hb_last_pres) / dt_s : 0.0;
            static int trim_ctr = 0;
            if (++trim_ctr >= 15) { /* every ~30s: return idle ps5_heap segments (hwai 9d67b16) */
                trim_ctr = 0;
                (void)plat_mem_trim();
            }
            PortPs5Arena arena;
            PortPs5HeapInfo hi;
            int aok = port_mem_query_arena(&arena);
            int hok = port_mem_query_heap(&hi);
            unsigned long long dmem_used = (aok && arena.dmem_total_bytes >= arena.dmem_free_bytes)
                                               ? (unsigned long long)((arena.dmem_total_bytes - arena.dmem_free_bytes) >> 20)
                                               : 0ULL;
            unsigned long long dmem_tot = aok ? (unsigned long long)(arena.dmem_total_bytes >> 20) : 0ULL;
            unsigned long long dmem_big = aok ? (unsigned long long)(arena.dmem_largest_bytes >> 20) : 0ULL;
            unsigned long long fmem_free = aok ? (unsigned long long)(arena.fmem_free_bytes >> 20) : 0ULL;
            unsigned long long heap_use = hok ? (unsigned long long)(hi.in_use_bytes >> 20) : 0ULL;
            unsigned long long heap_map = hok ? (unsigned long long)(hi.mapped_bytes >> 20) : 0ULL;
            unsigned long long libc_fb = hok ? (unsigned long long)hi.libc_fallbacks : 0ULL;
            uint64_t sh_cnt = 0, sh_bytes = 0;
            if (eow_nvn_shadow_stats) eow_nvn_shadow_stats(&sh_cnt, &sh_bytes);
            int live_tex = eow_vk_live_tex_count ? eow_vk_live_tex_count() : -1;
            int n_chunks = eow_vk_chunk_count ? eow_vk_chunk_count() : -1;
            unsigned long long n_pipes = eow_vk_pipe_count ? (unsigned long long)eow_vk_pipe_count() : 0ULL;
            unsigned frg = aok ? (unsigned)arena.free_ranges : 0u;
            unsigned seg = hok ? (unsigned)hi.segments : 0u;
            char hb[416];
            int n = snprintf(hb, sizeof(hb),
                             "[eow-ps5] t=%.1f presents=%llu fps=%.1f dmem=%llu/%lluMB big=%lluMB fmem=%lluMB heap=%llu/%lluMB lfb=%llu frg=%u seg=%u shad=%llu/%lluMB tex=%d chk=%d pip=%llu stage=%s\n",
                             (double)t_after / 1e9, (unsigned long long)cur, fps,
                             dmem_used, dmem_tot, dmem_big, fmem_free, heap_use, heap_map, libc_fb,
                             frg, seg,
                             (unsigned long long)sh_cnt, (unsigned long long)(sh_bytes >> 20),
                             live_tex, n_chunks, n_pipes,
                             g_eow_ps5_stage ? g_eow_ps5_stage : "?");
            if (n > 0) (void)write(hb_fd, hb, (size_t)n);
            hb_last_pres = cur;
            hb_last_ns = t_after;
        }
        if (!renderer_present_count) continue;
        if (cur != last) {
            last = cur;
            still = 0;
            seen_frame = true;
            continue;
        }
        if (!seen_frame) continue;
        still++;
        static int stall_dumps = 0;
        if (still == 150 && stall_dumps < 2) {
            stall_dumps++;
            if (hb_fd >= 0) {
                char msg[160];
                int n = snprintf(msg, sizeof(msg), "[eow-ps5] STALL #%d still=%d stage=%s presents=%llu\n",
                                 stall_dumps, still, g_eow_ps5_stage ? g_eow_ps5_stage : "?",
                                 (unsigned long long)cur);
                if (n > 0) (void)write(hb_fd, msg, (size_t)n);
            }
        }
        if (do_unstick && still >= 150 && still % 50 == 0 && kernel_unstick) kernel_unstick();
    }
    return NULL;
}

void plat_crash_handler_install(void) {
    eow_ps5_thread_altstack();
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
