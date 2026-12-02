/* EoW PS5 SDL3 CPU info forwarding header. SPDX-License-Identifier: GPL-3.0-or-later */
#pragma once
#include "SDL.h"

#ifdef __cplusplus
extern "C" {
#endif

static inline int SDL_GetNumLogicalCPUCores(void) {
    return 13; /* PS5 Zen 2: 13 logical hardware threads available to app */
}

#ifdef __cplusplus
}
#endif
