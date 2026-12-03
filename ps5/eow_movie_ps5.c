/*
 * eow-ps5-recomp — PS5 HLE movie:: stub (replaces FFmpeg runtime/hle/movie.c in Phase 1).
 * Registers all movie::MediaData / Buffer / Extractor / Decoder HLE symbols cleanly
 * so the runtime links without libavcodec/libavformat/libswscale; VP9 playback via
 * ps5/port_video_ps5.c can be wired in Phase 3.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "hle.h"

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

HLE_FUNC("_ZN5movie9MediaDataC1Ev", md_ctor) {
    *(uint64_t *)(uintptr_t)c->x[0] = 0;
}
HLE_FUNC("_ZN5movie9MediaDataC1ERKS0_", md_copy) {
    *(uint64_t *)(uintptr_t)c->x[0] = 0;
}
HLE_FUNC("_ZN5movie9MediaDataD1Ev", md_dtor) { (void)c; }
HLE_FUNC("_ZN5movie9MediaData5ClearEv", md_clear_hle) { (void)c; }
HLE_FUNC("_ZNK5movie9MediaData9FindInt32EPKcPi", md_find_int32) { c->x[0] = 0; }
HLE_FUNC("_ZNK5movie9MediaData10FindStringEPKcPS2_", md_find_string) { c->x[0] = 0; }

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
    b->capacity = c->x[1];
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
    b->offset = 0;
    b->size = (int32_t)c->x[2];
}
HLE_FUNC("_ZN5movie6Buffer12SetInt64DataEl", buf_set_i64) { BUF(c->x[0])->i64 = (int64_t)c->x[1]; }
HLE_FUNC("_ZNK5movie6Buffer12GetInt64DataEv", buf_get_i64) { c->x[0] = (uint64_t)BUF(c->x[0])->i64; }
HLE_FUNC("_ZN5movie6Buffer13SetUint32DataEj", buf_set_u32) { BUF(c->x[0])->u32 = (uint32_t)c->x[1]; }
HLE_FUNC("_ZNK5movie6Buffer13GetUint32DataEv", buf_get_u32) { c->x[0] = BUF(c->x[0])->u32; }
HLE_FUNC("_ZN5movie6Buffer12SetInt32DataEi", buf_set_i32) { BUF(c->x[0])->i32 = (int32_t)c->x[1]; }

HLE_FUNC("_ZN5movie12SetAllocatorEPFPvmmS0_EPFvS0_S0_EPFS0_S0_mS0_ES0_", movie_set_allocator) { (void)c; }
HLE_FUNC("_ZN5movie17SetThreadPriorityEi", movie_set_thread_priority) { (void)c; }
HLE_FUNC("_ZN5movie17GetThreadPriorityEv", movie_get_thread_priority) { c->x[0] = 16; }

static uint64_t g_ex_vt = 0;
static uint64_t g_dec_vt = 0;

static void movie_stub_ok(Cpu *c) { c->x[0] = 0; }
static void movie_stub_err(Cpu *c) { c->x[0] = 1; }
static void movie_ex_get_track_count(Cpu *c) {
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 0;
    c->x[0] = 1;
}
static void movie_dec_get_counts(Cpu *c) {
    if (c->x[1]) *(int32_t *)(uintptr_t)c->x[1] = 0;
    if (c->x[2]) *(int64_t *)(uintptr_t)c->x[2] = 0;
    c->x[0] = 0;
}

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
}

HLE_FUNC("_ZN5movie9ExtractorC1ENS_13ContainerTypeE", movie_extractor_ctor) {
    uint64_t vt = g_ex_vt;
    if (!vt) {
        static const HostFn f[16] = {
            movie_stub_ok,           /* 0: dtor */
            movie_stub_ok,           /* 1: deleting dtor */
            movie_stub_ok,           /* 2 */
            movie_stub_ok,           /* 3 */
            movie_ex_get_track_count,/* 4: GetTrackCount */
            movie_stub_err,          /* 5: GetTrackConfiguration */
            movie_stub_err,          /* 6: SelectTrack */
            movie_stub_ok,           /* 7 */
            movie_stub_err,          /* 8: SeekTo */
            movie_stub_err,          /* 9: GetSampleTrackIndex */
            movie_stub_err,          /* 10: Read */
            movie_stub_ok,           /* 11: Advance */
            movie_stub_err,          /* 12: GetSampleTime */
            movie_stub_ok,           /* 13 */
            movie_stub_ok,           /* 14: GetCachedDuration */
            movie_stub_err           /* 15: SetDataSource -> skip movie cleanly */
        };
        vt = g_ex_vt = make_stub_vtable(f, 16, movie_stub_ok, "Extractor");
    }
    uint64_t *self = (uint64_t *)(uintptr_t)c->x[0];
    self[0] = vt;
    self[1] = 0;
}

HLE_FUNC("_ZN5movie7DecoderC1ENS_11DecoderTypeENS_19DecoderOutputFormatENS_11DecoderModeEi", movie_decoder_ctor) {
    uint64_t vt = g_dec_vt;
    if (!vt) {
        static const HostFn f[19] = {
            movie_stub_ok,       /* 0: dtor */
            movie_stub_ok,       /* 1: deleting dtor */
            movie_stub_err,      /* 2: Configure */
            movie_stub_ok,       /* 3: RegisterClientEvents */
            movie_stub_err,      /* 4: GetOutputFormat */
            movie_stub_err,      /* 5: Start */
            movie_stub_ok,       /* 6: Stop */
            movie_stub_ok,       /* 7 */
            movie_stub_ok,       /* 8 */
            movie_stub_err,      /* 9: AcquireInputBufferIndex */
            movie_stub_err,      /* 10: GetInputBuffer */
            movie_stub_err,      /* 11: SendInputBufferForDecode */
            movie_stub_err,      /* 12: AcquireOutputBufferIndex */
            movie_stub_err,      /* 13: GetOutputBuffer */
            movie_dec_get_counts,/* 14: GetCounts */
            movie_stub_ok,       /* 15: ReleaseOutputBufferIndex */
            movie_stub_ok,       /* 16 */
            movie_stub_ok,       /* 17 */
            movie_stub_err       /* 18: GetOutputBufferFormat */
        };
        vt = g_dec_vt = make_stub_vtable(f, 19, movie_stub_ok, "Decoder");
    }
    uint64_t *self = (uint64_t *)(uintptr_t)c->x[0];
    self[0] = vt;
    self[1] = 0;
}
