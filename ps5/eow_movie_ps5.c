/*
 * eow-ps5-recomp — PS5 HLE movie:: stub with clean immediate-EOS protocol.
 *
 * Implements movie::MediaData, movie::Buffer, movie::Extractor, and movie::Decoder
 * using the exact vtable slots and nn::os::SignalEvent / MOVIE_EOS handshake expected
 * by the game so opening/title/cutscene movies terminate cleanly in 1 frame instead of
 * stalling on a black video quad or crashing on an uninitialized vtable.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <pthread.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hle.h"

#define MOVIE_EOS 4u

/* ---- MediaData (8-byte host pointer handle stored in guest object) ---- */
typedef struct {
    char *key;
    char *sval;
    int64_t ival;
    bool is_str;
} MdEntry;

typedef struct {
    MdEntry e[32];
    int n;
} MediaData;

static MediaData *md(uint64_t guest) {
    MediaData **p = (MediaData **)(uintptr_t)guest;
    if (!*p) *p = (MediaData *)calloc(1, sizeof(MediaData));
    return *p;
}

static void md_clear(MediaData *m) {
    for (int i = 0; i < m->n; i++) {
        free(m->e[i].key);
        free(m->e[i].sval);
    }
    m->n = 0;
}

static MdEntry *md_slot(MediaData *m, const char *k) {
    for (int i = 0; i < m->n; i++) {
        if (!strcmp(m->e[i].key, k)) return &m->e[i];
    }
    if (m->n >= 32) return NULL;
    MdEntry *e = &m->e[m->n++];
    memset(e, 0, sizeof *e);
    e->key = strdup(k);
    return e;
}

static void md_set_int(MediaData *m, const char *k, int64_t v) {
    MdEntry *e = md_slot(m, k);
    if (e) { e->ival = v; e->is_str = false; }
}

static void md_set_str(MediaData *m, const char *k, const char *v) {
    MdEntry *e = md_slot(m, k);
    if (e) { free(e->sval); e->sval = strdup(v); e->is_str = true; }
}

HLE_FUNC("_ZN5movie9MediaDataC1Ev", md_ctor) {
    *(uint64_t *)(uintptr_t)c->x[0] = (uint64_t)(uintptr_t)calloc(1, sizeof(MediaData));
}

HLE_FUNC("_ZN5movie9MediaDataC1ERKS0_", md_copy) {
    MediaData *src = md(c->x[1]);
    MediaData *dst = (MediaData *)calloc(1, sizeof(MediaData));
    for (int i = 0; i < src->n; i++) {
        dst->e[i].key = strdup(src->e[i].key);
        dst->e[i].sval = src->e[i].sval ? strdup(src->e[i].sval) : NULL;
        dst->e[i].ival = src->e[i].ival;
        dst->e[i].is_str = src->e[i].is_str;
    }
    dst->n = src->n;
    *(uint64_t *)(uintptr_t)c->x[0] = (uint64_t)(uintptr_t)dst;
}

HLE_FUNC("_ZN5movie9MediaDataD1Ev", md_dtor) {
    MediaData *m = *(MediaData **)(uintptr_t)c->x[0];
    if (m) { md_clear(m); free(m); }
    *(uint64_t *)(uintptr_t)c->x[0] = 0;
}

HLE_FUNC("_ZN5movie9MediaData5ClearEv", md_clear_hle) { md_clear(md(c->x[0])); }

HLE_FUNC("_ZNK5movie9MediaData9FindInt32EPKcPi", md_find_int32) {
    MediaData *m = md(c->x[0]);
    const char *k = (const char *)(uintptr_t)c->x[1];
    for (int i = 0; i < m->n; i++) {
        if (!m->e[i].is_str && !strcmp(m->e[i].key, k)) {
            *(int32_t *)(uintptr_t)c->x[2] = (int32_t)m->e[i].ival;
            c->x[0] = 1;
            return;
        }
    }
    c->x[0] = 0;
}

HLE_FUNC("_ZNK5movie9MediaData10FindStringEPKcPS2_", md_find_string) {
    MediaData *m = md(c->x[0]);
    const char *k = (const char *)(uintptr_t)c->x[1];
    for (int i = 0; i < m->n; i++) {
        if (m->e[i].is_str && !strcmp(m->e[i].key, k)) {
            *(uint64_t *)(uintptr_t)c->x[2] = (uint64_t)(uintptr_t)m->e[i].sval;
            c->x[0] = 1;
            return;
        }
    }
    c->x[0] = 0;
}

/* ---- Buffer ---- */
typedef struct {
    uint64_t base;
    uint64_t capacity;
    int32_t offset;
    int32_t size;
    int64_t i64;
    uint32_t u32;
    int32_t i32;
} MBuffer;

#define BUF(addr) ((MBuffer *)(uintptr_t)(addr))

HLE_FUNC("_ZN5movie6BufferC1Ev", buf_ctor) { memset(BUF(c->x[0]), 0, sizeof(MBuffer)); }
HLE_FUNC("_ZN5movie6BufferC1EPvm", buf_ctor_ext) {
    MBuffer *b = BUF(c->x[0]);
    memset(b, 0, sizeof *b);
    b->base = c->x[1];
    b->capacity = c->x[2];
    b->size = (int32_t)c->x[2];
}
HLE_FUNC("_ZN5movie6BufferC1Em", buf_ctor_alloc) {
    MBuffer *b = BUF(c->x[0]);
    memset(b, 0, sizeof *b);
    b->base = (uint64_t)(uintptr_t)calloc(1, (size_t)c->x[1] + 64u);
    b->capacity = c->x[1];
    b->size = (int32_t)c->x[1];
}
HLE_FUNC("_ZN5movie6BufferC1ERKS0_", buf_copy) { *BUF(c->x[0]) = *BUF(c->x[1]); }
HLE_FUNC("_ZN5movie6BufferaSERKS0_", buf_assign) { *BUF(c->x[0]) = *BUF(c->x[1]); }
HLE_FUNC("_ZN5movie6BufferD1Ev", buf_dtor) { (void)c; }
HLE_FUNC("_ZNK5movie6Buffer4BaseEv", buf_base) { c->x[0] = BUF(c->x[0])->base; }
HLE_FUNC("_ZNK5movie6Buffer4SizeEv", buf_size) { c->x[0] = (uint32_t)BUF(c->x[0])->size; }
HLE_FUNC("_ZNK5movie6Buffer6OffsetEv", buf_offset) { c->x[0] = (uint32_t)BUF(c->x[0])->offset; }
HLE_FUNC("_ZNK5movie6Buffer8CapacityEv", buf_capacity) { c->x[0] = BUF(c->x[0])->capacity; }
HLE_FUNC("_ZN5movie6Buffer8SetRangeEii", buf_set_range) {
    BUF(c->x[0])->offset = (int32_t)c->x[1];
    BUF(c->x[0])->size = (int32_t)c->x[2];
}
HLE_FUNC("_ZN5movie6Buffer18SetDataAndCapacityEPvm", buf_set_data) {
    MBuffer *b = BUF(c->x[0]);
    b->base = c->x[1];
    b->capacity = c->x[2];
}
HLE_FUNC("_ZN5movie6Buffer12SetInt64DataEl", buf_set_i64) { BUF(c->x[0])->i64 = (int64_t)c->x[1]; }
HLE_FUNC("_ZNK5movie6Buffer12GetInt64DataEv", buf_get_i64) { c->x[0] = (uint64_t)BUF(c->x[0])->i64; }
HLE_FUNC("_ZN5movie6Buffer13SetUint32DataEj", buf_set_u32) { BUF(c->x[0])->u32 = (uint32_t)c->x[1]; }
HLE_FUNC("_ZNK5movie6Buffer13GetUint32DataEv", buf_get_u32) { c->x[0] = BUF(c->x[0])->u32; }
HLE_FUNC("_ZN5movie6Buffer12SetInt32DataEi", buf_set_i32) { BUF(c->x[0])->i32 = (int32_t)c->x[1]; }

HLE_FUNC("_ZN5movie12SetAllocatorEPFPvmmS0_EPFvS0_S0_EPFS0_S0_mS0_ES0_", movie_set_allocator) { (void)c; }
HLE_FUNC("_ZN5movie17SetThreadPriorityEi", movie_set_thread_priority) { (void)c; }
HLE_FUNC("_ZN5movie17GetThreadPriorityEv", movie_get_thread_priority) { c->x[0] = 16; }

/* ---- Guest event helpers ---- */
static void signal_guest_event(Cpu *c, uint64_t event) {
    if (!event) return;
    static uint64_t sym = 0;
    if (!sym) sym = guest_sym("_ZN2nn2os11SignalEventEPNS0_9EventTypeE");
    if (!sym) return;
    uint64_t saved[8];
    memcpy(saved, c->x, sizeof saved);
    c->x[0] = event;
    guest_call(c, sym);
    memcpy(c->x, saved, sizeof saved);
}

static void clear_guest_event(Cpu *c, uint64_t event) {
    if (!event) return;
    static uint64_t sym = 0;
    if (!sym) sym = guest_sym("_ZN2nn2os10ClearEventEPNS0_9EventTypeE");
    if (!sym) return;
    uint64_t saved[8];
    memcpy(saved, c->x, sizeof saved);
    c->x[0] = event;
    guest_call(c, sym);
    memcpy(c->x, saved, sizeof saved);
}

static uint64_t g_ex_vt = 0;
static uint64_t g_dec_vt = 0;
static uint8_t *g_shared_buf = NULL;
#define SHARED_BUF_CAP (64u * 1024u)

static void *self_state(Cpu *c) { return (void *)(uintptr_t)((uint64_t *)(uintptr_t)c->x[0])[1]; }
static void movie_stub_ok(Cpu *c) { c->x[0] = 0; }
static void movie_stub_err(Cpu *c) { c->x[0] = 1; }

static uint64_t make_stub_vtable(const HostFn *fns, int n, HostFn fallback, const char *prefix) {
    uint64_t *t = (uint64_t *)hle_alloc(64 * sizeof(uint64_t));
    char name[96];
    for (int i = 0; i < 64; i++) {
        snprintf(name, sizeof(name), "<%s slot %d>", prefix, i);
        HostFn fn = (i < n && fns[i]) ? fns[i] : fallback;
        t[i] = hle_register(name, fn);
    }
    return (uint64_t)(uintptr_t)t;
}

RT_ON_RESET(movie_ps5_reset) {
    g_ex_vt = 0;
    g_dec_vt = 0;
    g_shared_buf = NULL;
}

/* ---- Extractor (1 dummy video track -> immediate EOF so game sends MOVIE_EOS) ---- */
static void ex_set_data_source(Cpu *c) {
    const char *path = (const char *)(uintptr_t)c->x[2];
    fprintf(stderr, "[movie-ps5] open %s (fast-EOS skip)\n", path ? path : "(null)");
    c->x[0] = 0;
}

static void ex_get_track_count(Cpu *c) {
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 1;
    c->x[0] = 0;
}

static void ex_get_track_config(Cpu *c) {
    int idx = (int)c->x[1];
    MediaData *m = md(c->x[2]);
    md_clear(m);
    if (idx != 0) { c->x[0] = 1; return; }
    md_set_str(m, "mime", "video/x-vnd.on2.vp9");
    md_set_int(m, "width", 1920);
    md_set_int(m, "height", 1080);
    md_set_int(m, "frame-rate", 30);
    md_set_int(m, "durationUs", 33333);
    c->x[0] = 0;
}

static void ex_cached_duration(Cpu *c) {
    if (c->x[1]) *(int64_t *)(uintptr_t)c->x[1] = 1;
    if (c->x[2]) *(int64_t *)(uintptr_t)c->x[2] = 33333;
    c->x[0] = 0;
}

HLE_FUNC("_ZN5movie9ExtractorC1ENS_13ContainerTypeE", movie_extractor_ctor) {
    uint64_t vt = g_ex_vt;
    if (!vt) {
        static const HostFn f[16] = {
            movie_stub_ok,      /* 0: dtor */
            movie_stub_ok,      /* 1: deleting dtor */
            movie_stub_ok,      /* 2 */
            movie_stub_ok,      /* 3 */
            ex_get_track_count, /* 4: GetTrackCount -> 1 video track */
            ex_get_track_config,/* 5: GetTrackConfiguration */
            movie_stub_ok,      /* 6: SelectTrack */
            movie_stub_ok,      /* 7 */
            movie_stub_ok,      /* 8: SeekTo */
            movie_stub_err,     /* 9: GetSampleTrackIndex -> immediate EOF */
            movie_stub_err,     /* 10: Read -> immediate EOF */
            movie_stub_ok,      /* 11: Advance */
            movie_stub_err,     /* 12: GetSampleTime -> immediate EOF */
            movie_stub_ok,      /* 13 */
            ex_cached_duration, /* 14: GetCachedDuration */
            ex_set_data_source  /* 15: SetDataSource -> OK */
        };
        vt = g_ex_vt = make_stub_vtable(f, 16, movie_stub_ok, "Extractor");
    }
    uint64_t *self = (uint64_t *)(uintptr_t)c->x[0];
    self[0] = vt;
    self[1] = 0;
}

/* ---- Decoder (accepts EOS input and signals MOVIE_EOS output immediately) ---- */
typedef struct {
    pthread_mutex_t lock;
    uint64_t events[4];
    bool stopped;
    bool in_busy;
    bool out_ready;
    int64_t eos_time;
} Ps5Decoder;

static void dec_signal(Cpu *c, Ps5Decoder *d, int i) {
    pthread_mutex_lock(&d->lock);
    bool active = !d->stopped;
    uint64_t ev = d->events[i];
    pthread_mutex_unlock(&d->lock);
    if (active && ev) signal_guest_event(c, ev);
}

static void dec_output_format(MediaData *m) {
    md_clear(m);
    int w = 1920, h = 1080;
    int stride = (w + 255) & ~255;
    md_set_str(m, "mime", "video/raw");
    md_set_int(m, "width", w);
    md_set_int(m, "height", h);
    md_set_int(m, "nv12-y-stride", stride);
    md_set_int(m, "nv12-y-offset", 0);
    md_set_int(m, "nv12-uv-offset", stride * ((h + 15) & ~15));
    md_set_int(m, "nv12-colorspace", 0);
}

static void dec_configure(Cpu *c) {
    if (!g_shared_buf) g_shared_buf = (uint8_t *)hle_alloc(SHARED_BUF_CAP);
    c->x[0] = 0;
}

static void dec_register_events(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    if (d && c->x[1]) memcpy(d->events, (void *)(uintptr_t)c->x[1], sizeof d->events);
    c->x[0] = 0;
}

static void dec_get_output_format(Cpu *c) {
    dec_output_format(md(c->x[1]));
    c->x[0] = 0;
}

static void dec_get_output_buffer_format(Cpu *c) {
    dec_output_format(md(c->x[2]));
    c->x[0] = 0;
}

static void dec_start(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    if (d) {
        pthread_mutex_lock(&d->lock);
        d->stopped = false;
        d->in_busy = false;
        d->out_ready = false;
        pthread_mutex_unlock(&d->lock);
        dec_signal(c, d, 0); /* input buffer available */
    }
    c->x[0] = 0;
}

static void dec_stop(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    if (d) {
        pthread_mutex_lock(&d->lock);
        bool was_running = !d->stopped;
        d->stopped = true;
        uint64_t evs[4];
        memcpy(evs, d->events, sizeof evs);
        pthread_mutex_unlock(&d->lock);
        if (was_running) {
            for (int i = 0; i < 4; i++) clear_guest_event(c, evs[i]);
        }
    }
    c->x[0] = 0;
}

static void dec_dtor(Cpu *c) {
    dec_stop(c);
    c->x[0] = 0;
}

static void dec_acquire_input(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    if (!d) { c->x[0] = 1; return; }
    pthread_mutex_lock(&d->lock);
    bool busy = d->in_busy;
    if (!busy) d->in_busy = true;
    pthread_mutex_unlock(&d->lock);
    if (busy) { c->x[0] = 1; return; }
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 0;
    if (c->x[2]) *(int32_t *)(uintptr_t)c->x[2] = 0;
    c->x[0] = 0;
}

static void dec_get_input_buffer(Cpu *c) {
    MBuffer *b = BUF(c->x[2]);
    memset(b, 0, sizeof *b);
    if (!g_shared_buf) g_shared_buf = (uint8_t *)hle_alloc(SHARED_BUF_CAP);
    b->base = (uint64_t)(uintptr_t)g_shared_buf;
    b->capacity = SHARED_BUF_CAP;
    c->x[0] = 0;
}

static void dec_send_input(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    int64_t time = (int64_t)c->x[4];
    uint32_t flags = (uint32_t)c->x[5];
    bool emit_eos = false;
    if (d) {
        pthread_mutex_lock(&d->lock);
        d->in_busy = false;
        if (flags & MOVIE_EOS) {
            d->out_ready = true;
            d->eos_time = time;
            emit_eos = true;
        }
        pthread_mutex_unlock(&d->lock);
        dec_signal(c, d, 0);
        if (emit_eos) dec_signal(c, d, 1); /* output buffer ready with MOVIE_EOS */
    }
    c->x[0] = 0;
}

static void dec_acquire_output(Cpu *c) {
    Ps5Decoder *d = (Ps5Decoder *)self_state(c);
    if (!d) { c->x[0] = 1; return; }
    pthread_mutex_lock(&d->lock);
    bool ready = d->out_ready;
    int64_t t = d->eos_time;
    d->out_ready = false;
    pthread_mutex_unlock(&d->lock);
    if (!ready) { c->x[0] = 1; return; }
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 0;
    if (c->x[2]) *(int64_t *)(uintptr_t)c->x[2] = t;
    if (c->x[3]) *(uint32_t *)(uintptr_t)c->x[3] = MOVIE_EOS;
    if (c->x[4]) *(int32_t *)(uintptr_t)c->x[4] = 0;
    c->x[0] = 0;
}

static void dec_get_output_buffer(Cpu *c) {
    MBuffer *b = BUF(c->x[2]);
    memset(b, 0, sizeof *b);
    if (!g_shared_buf) g_shared_buf = (uint8_t *)hle_alloc(SHARED_BUF_CAP);
    b->base = (uint64_t)(uintptr_t)g_shared_buf;
    b->capacity = SHARED_BUF_CAP;
    b->size = 0;
    c->x[0] = 0;
}

static void dec_get_counts(Cpu *c) {
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 0;
    if (c->x[2]) *(int64_t *)(uintptr_t)c->x[2] = 0;
    c->x[0] = 0;
}

HLE_FUNC("_ZN5movie7DecoderC1ENS_11DecoderTypeENS_19DecoderOutputFormatENS_11DecoderModeEi", movie_decoder_ctor) {
    uint64_t vt = g_dec_vt;
    if (!vt) {
        static const HostFn f[19] = {
            dec_dtor,                    /* 0: dtor */
            dec_dtor,                    /* 1: deleting dtor */
            dec_configure,               /* 2: Configure */
            dec_register_events,         /* 3: RegisterClientEvents */
            dec_get_output_format,       /* 4: GetOutputFormat */
            dec_start,                   /* 5: Start */
            dec_stop,                    /* 6: Stop */
            movie_stub_ok,               /* 7 */
            movie_stub_ok,               /* 8 */
            dec_acquire_input,           /* 9: AcquireInputBufferIndex */
            dec_get_input_buffer,        /* 10: GetInputBuffer */
            dec_send_input,              /* 11: SendInputBufferForDecode */
            dec_acquire_output,          /* 12: AcquireOutputBufferIndex */
            dec_get_output_buffer,       /* 13: GetOutputBuffer */
            dec_get_counts,              /* 14: GetCounts */
            movie_stub_ok,               /* 15: ReleaseOutputBufferIndex */
            movie_stub_ok,               /* 16 */
            movie_stub_ok,               /* 17 */
            dec_get_output_buffer_format /* 18: GetOutputBufferFormat */
        };
        vt = g_dec_vt = make_stub_vtable(f, 19, movie_stub_ok, "Decoder");
    }
    uint64_t *self = (uint64_t *)(uintptr_t)c->x[0];
    Ps5Decoder *d = (Ps5Decoder *)calloc(1, sizeof *d);
    pthread_mutex_init(&d->lock, NULL);
    self[0] = vt;
    self[1] = (uint64_t)(uintptr_t)d;
}
