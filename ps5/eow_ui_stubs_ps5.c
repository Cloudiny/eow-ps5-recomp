/*
 * eow-ps5-recomp — PS5 UI / Launcher hooks for EoWRecomp.
 * On PS5, the console boots directly into the game without a PC file-picker launcher.
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <SDL3/SDL.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <string.h>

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

bool menu_input_captured(void) {
    return false;
}

int menu_keyboard_run(const char *initial, int max_len, char *out, int cap) {
    const char *src = (initial && *initial) ? initial : "Zelda";
    if (out && cap > 0) {
        int limit = (max_len > 0 && max_len < cap) ? max_len : (cap - 1);
        snprintf(out, (size_t)limit + 1, "%s", src);
    }
    return 1;
}

void menu_test_open(void) {}

void menu_render(void *cmd, uint32_t target_w, uint32_t target_h) {
    (void)cmd;
    (void)target_w;
    (void)target_h;
}

bool touch_handle_event(const SDL_Event *e) {
    (void)e;
    return false;
}

uint64_t touch_buttons(void) {
    return 0;
}

void touch_stick(int32_t *lx, int32_t *ly) {
    if (lx) *lx = 0;
    if (ly) *ly = 0;
}

void vk_imgui_prerotation(int quarter) {
    (void)quarter;
}
