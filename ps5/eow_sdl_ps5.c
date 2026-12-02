/*
 * eow-ps5-recomp — Clean PS5 SDL3 shim for EoWRecomp.
 * Routes SDL3 window/Vulkan WSI, DualSense gamepad, AudioOut, and timers to
 * ps5/port_display_ps5.c, ps5/port_input_ps5.c, and ps5/port_audio_ps5.c.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <SDL3/SDL.h>
#include <SDL3/SDL_vulkan.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "port_plat_ps5.h"

extern uint64_t plat_now_ns(void);
extern void plat_sleep_ns(uint64_t ns);
extern int port_display_create_surface(VkInstance instance, VkSurfaceKHR *out_surface, uint32_t *out_w, uint32_t *out_h) __attribute__((weak));
extern int port_pad_init(void) __attribute__((weak));
extern int port_pad_poll(void) __attribute__((weak));
extern int port_pad_slot_open(int slot) __attribute__((weak));
extern int port_pad_slot_connected(int slot) __attribute__((weak));
extern uint32_t port_pad_buttons(int slot) __attribute__((weak));
extern int16_t port_pad_axis(int slot, int axis) __attribute__((weak));
extern int port_audio_open(int sample_rate, int channels) __attribute__((weak));
extern int port_audio_write(const void *pcm, int bytes) __attribute__((weak));
extern void port_audio_close(void) __attribute__((weak));

struct SDL_Window {
    int w;
    int h;
};

struct SDL_AudioStream {
    SDL_AudioSpec spec;
    float gain;
    int paused;
};

static struct SDL_Window g_window = {1920, 1080};

bool SDLCALL SDL_Init(Uint32 flags) {
    (void)flags;
    if (port_pad_init) (void)port_pad_init();
    return true;
}

bool SDLCALL SDL_InitSubSystem(Uint32 flags) {
    return SDL_Init(flags);
}

void SDLCALL SDL_Quit(void) {}

const char * SDLCALL SDL_GetError(void) { return ""; }

Uint64 SDLCALL SDL_GetTicksNS(void) { return plat_now_ns(); }
Uint64 SDLCALL SDL_GetTicks(void) { return plat_now_ns() / 1000000ull; }
void SDLCALL SDL_Delay(Uint32 ms) { plat_sleep_ns((uint64_t)ms * 1000000ull); }
void SDLCALL SDL_DelayPrecise(Uint64 ns) { plat_sleep_ns(ns); }
const char * SDLCALL SDL_GetScancodeName(SDL_Scancode scancode) { (void)scancode; return ""; }
SDL_Scancode SDLCALL SDL_GetScancodeFromName(const char *name) { (void)name; return SDL_SCANCODE_UNKNOWN; }
SDL_Scancode SDLCALL SDL_GetScancodeFromKey(SDL_Keycode key, SDL_Keymod *modstate) {
    (void)key;
    if (modstate) *modstate = 0;
    return SDL_SCANCODE_UNKNOWN;
}
bool SDLCALL SDL_CreateDirectory(const char *path) { (void)path; return true; }
SDL_Surface * SDLCALL SDL_CreateSurfaceFrom(int width, int height, Uint32 format, void *pixels, int pitch) {
    (void)width; (void)height; (void)format; (void)pixels; (void)pitch;
    return NULL;
}
bool SDLCALL SDL_SavePNG(SDL_Surface *surface, const char *file) { (void)surface; (void)file; return false; }
bool SDLCALL SDL_AddEventWatch(SDL_EventFilter filter, void *userdata) { (void)filter; (void)userdata; return true; }

bool SDLCALL SDL_ShowSimpleMessageBox(Uint32 flags, const char *title, const char *message, SDL_Window *window) {
    (void)flags;
    (void)window;
    char buf[512];
    snprintf(buf, sizeof(buf), "[%s] %s\n", title ? title : "EoW-PS5", message ? message : "");
    port_ps5_klog(buf);
    return true;
}

SDL_Surface * SDLCALL SDL_LoadPNG(const char *file) { (void)file; return NULL; }
bool SDLCALL SDL_SetWindowIcon(SDL_Window *window, SDL_Surface *icon) { (void)window; (void)icon; return true; }
void SDLCALL SDL_DestroySurface(SDL_Surface *surface) { free(surface); }

SDL_Window * SDLCALL SDL_CreateWindow(const char *title, int w, int h, SDL_WindowFlags flags) {
    (void)title;
    (void)flags;
    g_window.w = w > 0 ? w : 1920;
    g_window.h = h > 0 ? h : 1080;
    return &g_window;
}

void SDLCALL SDL_DestroyWindow(SDL_Window *window) { (void)window; }

bool SDLCALL SDL_GetWindowSizeInPixels(SDL_Window *window, int *w, int *h) {
    if (w) *w = window ? window->w : 1920;
    if (h) *h = window ? window->h : 1080;
    return true;
}

bool SDLCALL SDL_Vulkan_CreateSurface(
    SDL_Window *window,
    VkInstance instance,
    const struct VkAllocationCallbacks *allocator,
    VkSurfaceKHR *surface) {
    (void)allocator;
    uint32_t w = 1920, h = 1080;
    if (port_display_create_surface &&
        port_display_create_surface(instance, surface, &w, &h) == 0) {
        if (window) {
            window->w = (int)w;
            window->h = (int)h;
        }
        return true;
    }
    return false;
}

const char *const * SDLCALL SDL_Vulkan_GetInstanceExtensions(Uint32 *count) {
    static const char *const k_exts[] = {
        "VK_KHR_surface",
        "VK_KHR_display",
    };
    if (count) *count = 2;
    return k_exts;
}

bool SDLCALL SDL_PollEvent(SDL_Event *event) {
    (void)event;
    if (port_pad_poll) (void)port_pad_poll();
    return false;
}

void SDLCALL SDL_PumpEvents(void) {
    if (port_pad_poll) (void)port_pad_poll();
}

/* ---- Audio stream shim ---- */

SDL_AudioStream * SDLCALL SDL_OpenAudioDeviceStream(
    SDL_AudioDeviceID devid,
    const SDL_AudioSpec *spec,
    SDL_AudioStreamCallback callback,
    void *userdata) {
    (void)devid;
    (void)callback;
    (void)userdata;
    SDL_AudioStream *st = (SDL_AudioStream *)calloc(1, sizeof(SDL_AudioStream));
    if (!st) return NULL;
    if (spec) st->spec = *spec;
    else {
        st->spec.format = SDL_AUDIO_S16;
        st->spec.channels = 2;
        st->spec.freq = 48000;
    }
    st->gain = 1.0f;
    st->paused = 1;
    if (port_audio_open) (void)port_audio_open(st->spec.freq, st->spec.channels);
    return st;
}

SDL_AudioDeviceID SDLCALL SDL_GetAudioStreamDevice(SDL_AudioStream *stream) {
    return stream ? 1u : 0u;
}

bool SDLCALL SDL_GetAudioDeviceFormat(SDL_AudioDeviceID devid, SDL_AudioSpec *spec, int *sample_frames) {
    (void)devid;
    if (spec) {
        spec->format = SDL_AUDIO_S16;
        spec->channels = 2;
        spec->freq = 48000;
    }
    if (sample_frames) *sample_frames = 256;
    return true;
}

float SDLCALL SDL_GetAudioStreamGain(SDL_AudioStream *stream) {
    return stream ? stream->gain : 1.0f;
}

bool SDLCALL SDL_SetAudioStreamGain(SDL_AudioStream *stream, float gain) {
    if (!stream) return false;
    stream->gain = gain;
    return true;
}

int SDLCALL SDL_GetAudioStreamQueued(SDL_AudioStream *stream) {
    (void)stream;
    return 0;
}

bool SDLCALL SDL_PutAudioStreamData(SDL_AudioStream *stream, const void *buf, int len) {
    if (!stream || !buf || len <= 0) return false;
    if (port_audio_write) (void)port_audio_write(buf, len);
    return true;
}

bool SDLCALL SDL_ResumeAudioStreamDevice(SDL_AudioStream *stream) {
    if (!stream) return false;
    stream->paused = 0;
    return true;
}

bool SDLCALL SDL_PauseAudioStreamDevice(SDL_AudioStream *stream) {
    if (!stream) return false;
    stream->paused = 1;
    return true;
}

void SDLCALL SDL_DestroyAudioStream(SDL_AudioStream *stream) {
    if (!stream) return;
    if (port_audio_close) port_audio_close();
    free(stream);
}

/* ---- Misc window/event/memory helpers ---- */

void SDLCALL SDL_free(void *mem) { free(mem); }

bool SDLCALL SDL_SetHint(const char *name, const char *value) {
    (void)name;
    (void)value;
    return true;
}

bool SDLCALL SDL_SetWindowFullscreen(SDL_Window *window, bool fullscreen) {
    (void)window;
    (void)fullscreen;
    return true;
}

bool SDLCALL SDL_WaitEventTimeout(SDL_Event *event, Sint32 timeoutMS) {
    (void)event;
    if (port_pad_poll) (void)port_pad_poll();
    if (timeoutMS > 0) plat_sleep_ns((uint64_t)timeoutMS * 1000000ull);
    return false;
}

/* ---- DualSense gamepad shim (wired to ps5/port_input_ps5.c) ---- */

struct SDL_Gamepad {
    int slot;
};

static struct SDL_Gamepad g_pads[4] = {{0}, {1}, {2}, {3}};

SDL_JoystickID * SDLCALL SDL_GetGamepads(int *count) {
    if (port_pad_init) (void)port_pad_init();
    if (port_pad_poll) (void)port_pad_poll();
    SDL_JoystickID *ids = (SDL_JoystickID *)calloc(5, sizeof(SDL_JoystickID));
    int n = 0;
    if (ids) {
        for (int s = 0; s < 4; s++) {
            if (port_pad_slot_connected && port_pad_slot_connected(s)) {
                ids[n++] = (SDL_JoystickID)(s + 1);
            }
        }
        if (n == 0) {
            ids[n++] = 1; /* Expose primary DualSense slot 0 */
        }
    }
    if (count) *count = n;
    return ids;
}

SDL_Gamepad * SDLCALL SDL_OpenGamepad(SDL_JoystickID instance_id) {
    int slot = (int)instance_id - 1;
    if (slot < 0 || slot >= 4) return NULL;
    if (port_pad_slot_open) (void)port_pad_slot_open(slot);
    return &g_pads[slot];
}

void SDLCALL SDL_CloseGamepad(SDL_Gamepad *gamepad) {
    (void)gamepad;
}

SDL_JoystickID SDLCALL SDL_GetGamepadID(SDL_Gamepad *gamepad) {
    return gamepad ? (SDL_JoystickID)(gamepad->slot + 1) : 0;
}

const char * SDLCALL SDL_GetGamepadName(SDL_Gamepad *gamepad) {
    (void)gamepad;
    return "PS5 DualSense Wireless Controller";
}

SDL_GamepadType SDLCALL SDL_GetGamepadType(SDL_Gamepad *gamepad) {
    (void)gamepad;
    return SDL_GAMEPAD_TYPE_PS5;
}

bool SDLCALL SDL_GetGamepadButton(SDL_Gamepad *gamepad, SDL_GamepadButton button) {
    if (!gamepad || !port_pad_buttons) return false;
    uint32_t mask = port_pad_buttons(gamepad->slot);
    if ((int)button < 0 || (int)button >= 32) return false;
    return (mask & (1u << (unsigned)button)) != 0;
}

Sint16 SDLCALL SDL_GetGamepadAxis(SDL_Gamepad *gamepad, SDL_GamepadAxis axis) {
    if (!gamepad || !port_pad_axis) return 0;
    return (Sint16)port_pad_axis(gamepad->slot, (int)axis);
}
