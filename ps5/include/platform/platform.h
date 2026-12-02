/*
 * eow-ps5-recomp — Minimal platform/platform.h contract for ps5/port_mem_ps5.c.
 * Unlocks the hardware-verified 64 KiB demand-commit + private-VA zeroing
 * allocator without pulling template-specific headers.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#pragma once
#include <stddef.h>
#include <stdint.h>

#ifdef __cplusplus
extern "C" {
#endif

#ifndef PLAT_PROT_NONE
#define PLAT_PROT_NONE 0
#define PLAT_PROT_READ 1
#define PLAT_PROT_RW   3
#endif

#define PLAT_MEM_FREE     (-1)
#define PLAT_MEM_RESERVED (-2)

typedef struct PlatCrash {
    const char *what;
    const char *module;
    uint32_t code;
    int access;
    uint64_t rip;
    uint64_t offset;
    uint64_t addr;
} PlatCrash;

#define PLAT_VM_N 4
typedef struct PlatVmStat {
    const char *name;
    uint64_t bytes;
} PlatVmStat;

uint32_t plat_thread_id(void);
void plat_crash_hook(void (*fn)(const PlatCrash *c));

#ifdef __cplusplus
}
#endif
