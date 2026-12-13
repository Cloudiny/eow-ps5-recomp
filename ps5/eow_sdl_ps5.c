/*
 * eow-ps5-recomp — Clean PS5 SDL3 shim for EoWRecomp.
 * Routes SDL3 window/Vulkan WSI, DualSense gamepad, AudioOut, and timers to
 * ps5/port_display_ps5.c, ps5/port_input_ps5.c, and ps5/port_audio_ps5.c.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#ifndef VK_NO_PROTOTYPES
#define VK_NO_PROTOTYPES
#endif
#include <vulkan/vulkan.h>

#include <SDL3/SDL.h>
#include <SDL3/SDL_vulkan.h>

#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include "port_plat_ps5.h"

typedef struct PortAudioOutStream PortAudioOutStream;
typedef void (*PortAudioPullFn)(void *userdata, void *stream_handle, int additional_bytes, int total_bytes);

extern PFN_vkVoidFunction vk_icdGetInstanceProcAddr(VkInstance instance, const char *pName) __attribute__((weak));
extern uint64_t plat_now_ns(void);
extern void plat_sleep_ns(uint64_t ns);
extern int port_pad_init(void) __attribute__((weak));
extern int port_pad_poll(void) __attribute__((weak));
extern int port_pad_slot_open(int slot) __attribute__((weak));
extern int port_pad_slot_connected(int slot) __attribute__((weak));
extern uint32_t port_pad_buttons(int slot) __attribute__((weak));
extern int16_t port_pad_axis(int slot, int axis) __attribute__((weak));
extern PortAudioOutStream *port_audio_open(int channels, int freq, PortAudioPullFn pull_cb, void *userdata, void *stream_handle) __attribute__((weak));
extern int port_audio_push_f32(PortAudioOutStream *s, const void *buf, int len_bytes) __attribute__((weak));
extern int port_audio_queued_bytes(PortAudioOutStream *s) __attribute__((weak));
extern void port_audio_set_running(PortAudioOutStream *s, int running) __attribute__((weak));
extern void port_audio_close(PortAudioOutStream *s) __attribute__((weak));
extern bool menu_input_captured(void) __attribute__((weak));

enum {
    EOW_PS5_BTN_CREATE   = 0x00000001u,
    EOW_PS5_BTN_L3       = 0x00000002u,
    EOW_PS5_BTN_R3       = 0x00000004u,
    EOW_PS5_BTN_OPTIONS  = 0x00000008u,
    EOW_PS5_BTN_UP       = 0x00000010u,
    EOW_PS5_BTN_RIGHT    = 0x00000020u,
    EOW_PS5_BTN_DOWN     = 0x00000040u,
    EOW_PS5_BTN_LEFT     = 0x00000080u,
    EOW_PS5_BTN_L1       = 0x00000400u,
    EOW_PS5_BTN_R1       = 0x00000800u,
    EOW_PS5_BTN_TRIANGLE = 0x00001000u,
    EOW_PS5_BTN_CIRCLE   = 0x00002000u,
    EOW_PS5_BTN_CROSS    = 0x00004000u,
    EOW_PS5_BTN_SQUARE   = 0x00008000u,
    EOW_PS5_BTN_TOUCHPAD = 0x00100000u
};

struct SDL_Window {
    int w;
    int h;
};

struct SDL_AudioStream {
    SDL_AudioSpec spec;
    float gain;
    int paused;
    PortAudioOutStream *hw;
    uint64_t queued_until_ns;
};

/* ---- Lightweight SDL3 event ring queue for DualSense + QUIT ---- */
#define EOW_EVQ_CAP 128
static SDL_Event g_evq[EOW_EVQ_CAP];
static int g_evq_r = 0, g_evq_w = 0;

static void eow_evq_push(const SDL_Event *ev) {
    int next = (g_evq_w + 1) % EOW_EVQ_CAP;
    if (next == g_evq_r) return;
    g_evq[g_evq_w] = *ev;
    g_evq_w = next;
}

static bool eow_evq_pop(SDL_Event *ev) {
    if (g_evq_r == g_evq_w) return false;
    if (ev) *ev = g_evq[g_evq_r];
    g_evq_r = (g_evq_r + 1) % EOW_EVQ_CAP;
    return true;
}

static bool eow_is_menu_combo(uint32_t raw) {
    bool tp_opt = ((raw & EOW_PS5_BTN_TOUCHPAD) != 0u) && ((raw & EOW_PS5_BTN_OPTIONS) != 0u);
    bool lr_opt = ((raw & EOW_PS5_BTN_L1) != 0u) && ((raw & EOW_PS5_BTN_R1) != 0u) && ((raw & EOW_PS5_BTN_OPTIONS) != 0u);
    return tp_opt || lr_opt;
}

static uint32_t eow_mask_for_game(uint32_t raw) {
    if (eow_is_menu_combo(raw)) {
        raw &= ~(EOW_PS5_BTN_TOUCHPAD | EOW_PS5_BTN_OPTIONS | EOW_PS5_BTN_L1 | EOW_PS5_BTN_R1);
    }
    return raw;
}

static bool eow_ps5_btn_pressed(uint32_t b, SDL_GamepadButton button) {
    switch (button) {
    case SDL_GAMEPAD_BUTTON_SOUTH:          return (b & EOW_PS5_BTN_CROSS) != 0u;
    case SDL_GAMEPAD_BUTTON_EAST:           return (b & EOW_PS5_BTN_CIRCLE) != 0u;
    case SDL_GAMEPAD_BUTTON_WEST:           return (b & EOW_PS5_BTN_SQUARE) != 0u;
    case SDL_GAMEPAD_BUTTON_NORTH:          return (b & EOW_PS5_BTN_TRIANGLE) != 0u;
    case SDL_GAMEPAD_BUTTON_BACK:           return (b & (EOW_PS5_BTN_CREATE | EOW_PS5_BTN_TOUCHPAD)) != 0u;
    case SDL_GAMEPAD_BUTTON_START:          return (b & EOW_PS5_BTN_OPTIONS) != 0u;
    case SDL_GAMEPAD_BUTTON_LEFT_STICK:     return (b & EOW_PS5_BTN_L3) != 0u;
    case SDL_GAMEPAD_BUTTON_RIGHT_STICK:    return (b & EOW_PS5_BTN_R3) != 0u;
    case SDL_GAMEPAD_BUTTON_LEFT_SHOULDER:  return (b & EOW_PS5_BTN_L1) != 0u;
    case SDL_GAMEPAD_BUTTON_RIGHT_SHOULDER: return (b & EOW_PS5_BTN_R1) != 0u;
    case SDL_GAMEPAD_BUTTON_DPAD_UP:        return (b & EOW_PS5_BTN_UP) != 0u;
    case SDL_GAMEPAD_BUTTON_DPAD_DOWN:      return (b & EOW_PS5_BTN_DOWN) != 0u;
    case SDL_GAMEPAD_BUTTON_DPAD_LEFT:      return (b & EOW_PS5_BTN_LEFT) != 0u;
    case SDL_GAMEPAD_BUTTON_DPAD_RIGHT:     return (b & EOW_PS5_BTN_RIGHT) != 0u;
    case SDL_GAMEPAD_BUTTON_TOUCHPAD:       return (b & EOW_PS5_BTN_TOUCHPAD) != 0u;
    default:                                return false;
    }
}

static void eow_poll_dualsense_events(void) {
    static int announced = 0;
    static uint32_t prev_sdl_mask = 0;
    static int16_t prev_axes[6] = {0, 0, 0, 0, 0, 0};

    if (port_pad_poll) (void)port_pad_poll();

    if (!announced) {
        announced = 1;
        SDL_Event ev;
        memset(&ev, 0, sizeof(ev));
        ev.type = SDL_EVENT_GAMEPAD_ADDED;
        ev.gdevice.type = SDL_EVENT_GAMEPAD_ADDED;
        ev.gdevice.which = 1;
        eow_evq_push(&ev);
    }

    if (port_pad_buttons) {
        uint32_t raw = port_pad_buttons(0);
        uint32_t cur_mask = 0;
        for (int b = 0; b < SDL_GAMEPAD_BUTTON_COUNT && b < 32; b++) {
            if (eow_ps5_btn_pressed(raw, (SDL_GamepadButton)b)) cur_mask |= (1u << (unsigned)b);
        }
        uint32_t diff = cur_mask ^ prev_sdl_mask;
        if (diff) {
            for (int b = 0; b < SDL_GAMEPAD_BUTTON_COUNT && b < 32; b++) {
                if (!(diff & (1u << (unsigned)b))) continue;
                bool down = (cur_mask & (1u << (unsigned)b)) != 0u;
                SDL_Event ev;
                memset(&ev, 0, sizeof(ev));
                ev.type = down ? SDL_EVENT_GAMEPAD_BUTTON_DOWN : SDL_EVENT_GAMEPAD_BUTTON_UP;
                ev.gbutton.type = ev.type;
                ev.gbutton.which = 1;
                ev.gbutton.button = (Uint8)b;
                ev.gbutton.down = down;
                eow_evq_push(&ev);
            }
            prev_sdl_mask = cur_mask;
        }
    }

    if (port_pad_axis) {
        for (int a = 0; a < 6; a++) {
            int16_t v = port_pad_axis(0, a);
            int32_t d = (int32_t)v - (int32_t)prev_axes[a];
            if (d < 0) d = -d;
            if (d > 64 || (v == 0 && prev_axes[a] != 0)) {
                prev_axes[a] = v;
                SDL_Event ev;
                memset(&ev, 0, sizeof(ev));
                ev.type = SDL_EVENT_GAMEPAD_AXIS_MOTION;
                ev.gaxis.type = SDL_EVENT_GAMEPAD_AXIS_MOTION;
                ev.gaxis.which = 1;
                ev.gaxis.axis = (Uint8)a;
                ev.gaxis.value = v;
                eow_evq_push(&ev);
            }
        }
    }
}

static struct SDL_Window g_window = {1920, 1080};

bool SDLCALL SDL_Init(Uint32 flags) {
    (void)flags;
    fprintf(stderr, "[eow-ps5] SDL_Init(flags=0x%x)\n", (unsigned)flags);
    fflush(stderr);
    if (port_pad_init) {
        int prc = port_pad_init();
        fprintf(stderr, "[eow-ps5] port_pad_init -> %d\n", prc);
        fflush(stderr);
    }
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
SDL_Keycode SDLCALL SDL_GetKeyFromScancode(SDL_Scancode scancode, SDL_Keymod modstate, bool key_event) {
    (void)scancode;
    (void)modstate;
    (void)key_event;
    return 0;
}
bool SDLCALL SDL_PushEvent(SDL_Event *event) {
    if (event) eow_evq_push(event);
    return true;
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
    if (!instance || !surface || !vk_icdGetInstanceProcAddr) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: invalid args or missing vk_icdGetInstanceProcAddr\n");
        return false;
    }

    PFN_vkEnumeratePhysicalDevices enum_gpus =
        (PFN_vkEnumeratePhysicalDevices)vk_icdGetInstanceProcAddr(instance, "vkEnumeratePhysicalDevices");
    PFN_vkGetPhysicalDeviceDisplayPropertiesKHR get_displays =
        (PFN_vkGetPhysicalDeviceDisplayPropertiesKHR)vk_icdGetInstanceProcAddr(instance, "vkGetPhysicalDeviceDisplayPropertiesKHR");
    PFN_vkGetDisplayModePropertiesKHR get_modes =
        (PFN_vkGetDisplayModePropertiesKHR)vk_icdGetInstanceProcAddr(instance, "vkGetDisplayModePropertiesKHR");
    PFN_vkCreateDisplayPlaneSurfaceKHR create_surf =
        (PFN_vkCreateDisplayPlaneSurfaceKHR)vk_icdGetInstanceProcAddr(instance, "vkCreateDisplayPlaneSurfaceKHR");

    if (!enum_gpus || !get_displays || !get_modes || !create_surf) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: missing VK_KHR_display entry points\n");
        return false;
    }

    uint32_t gpu_count = 0;
    if (enum_gpus(instance, &gpu_count, NULL) < 0 || gpu_count == 0) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: no physical devices\n");
        return false;
    }
    VkPhysicalDevice *gpus = (VkPhysicalDevice *)calloc(gpu_count, sizeof(*gpus));
    if (!gpus) return false;
    VkResult vr = enum_gpus(instance, &gpu_count, gpus);
    VkPhysicalDevice gpu = (vr >= 0 && gpu_count > 0) ? gpus[0] : VK_NULL_HANDLE;
    free(gpus);
    if (gpu == VK_NULL_HANDLE) return false;

    uint32_t disp_count = 0;
    if (get_displays(gpu, &disp_count, NULL) < 0 || disp_count == 0) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: no VK_KHR_display outputs\n");
        return false;
    }
    VkDisplayPropertiesKHR *displays = (VkDisplayPropertiesKHR *)calloc(disp_count, sizeof(*displays));
    if (!displays) return false;
    vr = get_displays(gpu, &disp_count, displays);
    VkDisplayKHR target_display = (vr >= 0 && disp_count > 0) ? displays[0].display : VK_NULL_HANDLE;
    free(displays);
    if (target_display == VK_NULL_HANDLE) return false;

    uint32_t mode_count = 0;
    if (get_modes(gpu, target_display, &mode_count, NULL) < 0 || mode_count == 0) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: no display modes\n");
        return false;
    }
    VkDisplayModePropertiesKHR *modes = (VkDisplayModePropertiesKHR *)calloc(mode_count, sizeof(*modes));
    if (!modes) return false;
    vr = get_modes(gpu, target_display, &mode_count, modes);
    if (vr < 0 || mode_count == 0) {
        free(modes);
        return false;
    }

    /* Read user-selected PS5 output resolution from <data_root>/ps5_output_res.txt (or /app0 fallback). */
    uint32_t want_w = 1920, want_h = 1080;
    const char *root = getenv("EOWRECOMP_DATA_ROOT");
    FILE *rf = NULL;
    if (root && *root) {
        char res_path[320];
        snprintf(res_path, sizeof(res_path), "%s/ps5_output_res.txt", root);
        rf = fopen(res_path, "rb");
    }
    if (!rf) {
        rf = fopen("/app0/ps5_output_res.txt", "rb");
    }
    if (rf) {
        char rbuf[32] = {0};
        if (fgets(rbuf, sizeof(rbuf), rf)) {
            int v = atoi(rbuf);
            if (v == 1440) { want_w = 2560; want_h = 1440; }
            else if (v == 2160 || v == 4) { want_w = 3840; want_h = 2160; }
        }
        fclose(rf);
    }

    uint32_t pick = 0;
    bool found_exact = false;
    for (uint32_t i = 0; i < mode_count; ++i) {
        const VkDisplayModeParametersKHR *p = &modes[i].parameters;
        if (p->visibleRegion.width == want_w && p->visibleRegion.height == want_h) {
            pick = i;
            found_exact = true;
            if (p->refreshRate >= 59000 && p->refreshRate <= 61000) break;
        }
    }
    if (!found_exact && want_h > 1080) {
        /* Fallback: if 1440p isn't offered by the TV, try 4K, then 1080p. */
        uint32_t fb_w = (want_h == 1440) ? 3840 : 2560;
        uint32_t fb_h = (want_h == 1440) ? 2160 : 1440;
        for (uint32_t i = 0; i < mode_count; ++i) {
            const VkDisplayModeParametersKHR *p = &modes[i].parameters;
            if (p->visibleRegion.width == fb_w && p->visibleRegion.height == fb_h) {
                pick = i;
                found_exact = true;
                if (p->refreshRate >= 59000 && p->refreshRate <= 61000) break;
            }
        }
    }
    if (!found_exact) {
        for (uint32_t i = 0; i < mode_count; ++i) {
            const VkDisplayModeParametersKHR *p = &modes[i].parameters;
            if (p->visibleRegion.width == 1920 && p->visibleRegion.height == 1080) {
                pick = i;
                if (p->refreshRate >= 59000 && p->refreshRate <= 61000) break;
            }
        }
    }

    const VkDisplayModeParametersKHR *mp = &modes[pick].parameters;
    VkDisplaySurfaceCreateInfoKHR ci;
    memset(&ci, 0, sizeof(ci));
    ci.sType = VK_STRUCTURE_TYPE_DISPLAY_SURFACE_CREATE_INFO_KHR;
    ci.displayMode = modes[pick].displayMode;
    ci.planeIndex = 0;
    ci.planeStackIndex = 0;
    ci.transform = VK_SURFACE_TRANSFORM_IDENTITY_BIT_KHR;
    ci.globalAlpha = 1.0f;
    ci.alphaMode = VK_DISPLAY_PLANE_ALPHA_OPAQUE_BIT_KHR;
    ci.imageExtent = mp->visibleRegion;

    VkSurfaceKHR surf = VK_NULL_HANDLE;
    vr = create_surf(instance, &ci, NULL, &surf);
    uint32_t w = mp->visibleRegion.width;
    uint32_t h = mp->visibleRegion.height;
    uint32_t hz = mp->refreshRate;
    free(modes);

    if (vr != VK_SUCCESS || surf == VK_NULL_HANDLE) {
        fprintf(stderr, "[eow-ps5] SDL_Vulkan_CreateSurface: vkCreateDisplayPlaneSurfaceKHR failed (%d)\n", (int)vr);
        return false;
    }
    *surface = surf;
    if (window) {
        window->w = (int)w;
        window->h = (int)h;
    }
    fprintf(stderr, "[eow-ps5] VK_KHR_display surface created (%ux%u @ %u mHz)\n", w, h, hz);
    return true;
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
    if (eow_evq_pop(event)) return true;
    eow_poll_dualsense_events();
    return eow_evq_pop(event);
}

void SDLCALL SDL_PumpEvents(void) {
    eow_poll_dualsense_events();
}

/* ---- Audio stream shim (wired to ps5/port_audio_ps5.c -> libSceAudioOut) ---- */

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
    if (port_audio_open) {
        st->hw = port_audio_open(st->spec.channels, st->spec.freq, NULL, NULL, st);
    }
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

static uint64_t audio_bytes_per_sec(const SDL_AudioStream *stream) {
    uint64_t freq = (stream && stream->spec.freq > 0) ? (uint64_t)stream->spec.freq : 48000ull;
    uint64_t ch = (stream && stream->spec.channels > 0) ? (uint64_t)stream->spec.channels : 2ull;
    uint64_t bps = (stream && (stream->spec.format == SDL_AUDIO_F32)) ? 4ull : 2ull;
    return freq * ch * bps;
}

int SDLCALL SDL_GetAudioStreamQueued(SDL_AudioStream *stream) {
    if (!stream) return 0;
    if (stream->hw && port_audio_queued_bytes) {
        int f32_bytes = port_audio_queued_bytes(stream->hw);
        if (stream->spec.format == SDL_AUDIO_F32) return f32_bytes;
        return f32_bytes / 2; /* S16 is half the byte size of F32 */
    }
    uint64_t now = plat_now_ns();
    if (now >= stream->queued_until_ns) return 0;
    uint64_t rem_ns = stream->queued_until_ns - now;
    uint64_t bps = audio_bytes_per_sec(stream);
    uint64_t bytes = (uint64_t)(((__uint128_t)rem_ns * bps) / 1000000000ull);
    return bytes > 0x7fffffffu ? 0x7fffffff : (int)bytes;
}

bool SDLCALL SDL_PutAudioStreamData(SDL_AudioStream *stream, const void *buf, int len) {
    if (!stream || !buf || len <= 0) return false;
    uint64_t now = plat_now_ns();
    uint64_t base = (stream->queued_until_ns > now) ? stream->queued_until_ns : now;
    uint64_t bps = audio_bytes_per_sec(stream);
    uint64_t dur_ns = (uint64_t)(((__uint128_t)(uint64_t)len * 1000000000ull) / bps);
    stream->queued_until_ns = base + dur_ns;

    if (stream->paused && stream->hw && port_audio_set_running) {
        stream->paused = 0;
        port_audio_set_running(stream->hw, 1);
    }
    if (stream->hw && port_audio_push_f32) {
        if (stream->spec.format == SDL_AUDIO_F32) {
            if (stream->gain >= 0.999f && stream->gain <= 1.001f) {
                (void)port_audio_push_f32(stream->hw, buf, len);
            } else {
                int nsamp = len / 4;
                float tmp[1024];
                const float *src = (const float *)buf;
                while (nsamp > 0) {
                    int n = nsamp > 1024 ? 1024 : nsamp;
                    for (int i = 0; i < n; i++) tmp[i] = src[i] * stream->gain;
                    (void)port_audio_push_f32(stream->hw, tmp, n * 4);
                    src += n;
                    nsamp -= n;
                }
            }
        } else {
            /* SDL_AUDIO_S16 -> F32 */
            int nsamp = len / 2;
            float tmp[1024];
            const int16_t *src = (const int16_t *)buf;
            float scale = stream->gain * (1.0f / 32768.0f);
            while (nsamp > 0) {
                int n = nsamp > 1024 ? 1024 : nsamp;
                for (int i = 0; i < n; i++) tmp[i] = (float)src[i] * scale;
                (void)port_audio_push_f32(stream->hw, tmp, n * 4);
                src += n;
                nsamp -= n;
            }
        }
    }
    return true;
}

bool SDLCALL SDL_ResumeAudioStreamDevice(SDL_AudioStream *stream) {
    if (!stream) return false;
    stream->paused = 0;
    if (stream->hw && port_audio_set_running) port_audio_set_running(stream->hw, 1);
    return true;
}

bool SDLCALL SDL_PauseAudioStreamDevice(SDL_AudioStream *stream) {
    if (!stream) return false;
    stream->paused = 1;
    if (stream->hw && port_audio_set_running) port_audio_set_running(stream->hw, 0);
    return true;
}

void SDLCALL SDL_DestroyAudioStream(SDL_AudioStream *stream) {
    if (!stream) return;
    if (stream->hw && port_audio_close) port_audio_close(stream->hw);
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
    static uint32_t exit_poll_div = 0;
    if ((++exit_poll_div & 15u) == 0u) {
        const char *root = port_ps5_data_root();
        if (root && *root) {
            char flag[320];
            snprintf(flag, sizeof(flag), "%s/exit.flag", root);
            FILE *f = fopen(flag, "rb");
            if (f) {
                fclose(f);
                remove(flag);
                fprintf(stderr, "[eow-ps5] exit.flag detected — exiting cleanly\n");
                fflush(stderr);
                if (event) {
                    memset(event, 0, sizeof(*event));
                    event->type = SDL_EVENT_QUIT;
                    return true;
                }
            }
        }
    }
    if (eow_evq_pop(event)) return true;
    eow_poll_dualsense_events();
    if (eow_evq_pop(event)) return true;
    if (timeoutMS > 0) plat_sleep_ns((uint64_t)timeoutMS * 1000000ull);
    eow_poll_dualsense_events();
    return eow_evq_pop(event);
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
    if (menu_input_captured && menu_input_captured()) return false;
    uint32_t raw = eow_mask_for_game(port_pad_buttons(gamepad->slot));
    return eow_ps5_btn_pressed(raw, button);
}

Sint16 SDLCALL SDL_GetGamepadAxis(SDL_Gamepad *gamepad, SDL_GamepadAxis axis) {
    if (!gamepad || !port_pad_axis) return 0;
    if (menu_input_captured && menu_input_captured()) return 0;
    return (Sint16)port_pad_axis(gamepad->slot, (int)axis);
}
