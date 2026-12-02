/*
 * eow-ps5-recomp — PS5 UI / Launcher hooks for EoWRecomp.
 * On PS5, the console boots directly into the game without a PC file-picker launcher.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <SDL3/SDL.h>
#include <stdbool.h>

#include "port_plat_ps5.h"

void launcher_run(const char *root) {
    (void)root;
    port_ps5_klog("[eow-ps5] launcher_run: game files not yet staged; exiting cleanly\n");
}

bool menu_handle_event(const SDL_Event *e) {
    (void)e;
    return false;
}

void menu_apply_window_requests(void *sdl_window) {
    (void)sdl_window;
}

bool touch_handle_event(const SDL_Event *e) {
    (void)e;
    return false;
}

void vk_imgui_prerotation(int quarter) {
    (void)quarter;
}
