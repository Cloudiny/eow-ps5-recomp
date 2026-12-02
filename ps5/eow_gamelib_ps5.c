/*
 * eow-ps5-recomp — Static-link implementation of EoWRecomp's runtime/gamelib.h.
 * On PS5, the recompiled game modules are linked statically into eboot.bin (no dlopen).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <stdio.h>
#include <string.h>

#include "gamelib.h"

/* Provided by tools/gamelib_entry.c when linking a full game build; weak for runtime-only builds. */
extern const GameLibTables *eowgame_tables(void) __attribute__((weak));

static const GameLibTables *g_tables = NULL;

bool gamelib_load(const char *game_dir, char *why, size_t why_size) {
    (void)game_dir;
    if (g_tables) return true;
    if (!eowgame_tables) {
        if (why && why_size) {
            snprintf(why, why_size, "static eowgame_tables() not linked (runtime-only build)");
        }
        return false;
    }
    const GameLibTables *t = eowgame_tables();
    if (!t || t->abi != GAMELIB_ABI) {
        if (why && why_size) {
            snprintf(why, why_size, "invalid static GameLibTables ABI (%u != %u)",
                     t ? t->abi : 0u, (unsigned)GAMELIB_ABI);
        }
        return false;
    }
    g_tables = t;
    fprintf(stderr, "[eow-ps5] gamelib_load ok: abi=%u id=%s\n",
            (unsigned)t->abi, t->id ? t->id : "?");
    return true;
}

const GameLibTables *gamelib_tables(void) {
    return g_tables;
}

bool gamelib_present(const char *game_dir) {
    (void)game_dir;
    return eowgame_tables != NULL;
}
