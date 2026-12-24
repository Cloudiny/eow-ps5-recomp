/*
 * eow-ps5-recomp — Custom PS5-Only "Echoes of Wisdom" In-Game Menu & L3+R3 FPS Telemetry HUD.
 * Replaces pc-only ui/menu.mm on PS5 with zero edits to upstream EoWRecomp:
 *   - Styled after The Legend of Zelda: Echoes of Wisdom (Tri-Rod Royal HUD):
 *     Deep Royal Indigo (#0b1222), Echoes Cyan (#32c5ff), Tri-Rod Gold (#f2ca52 / #ffe68c),
 *     and Parchment Ivory (#f7f2e4) with procedural floating Tri-triangle motifs.
 *   - Touchpad + Options (or L3 + Options) toggles the PS5-only Settings Menu.
 *   - L3 + R3 cycles the custom Tri-Rod FPS Telemetry HUD (Off -> Compact Pill -> Full PS5 Card).
 *   - Auto-saves eowrecomp.ini on every change and on Circle close.
 *   - Zero PC-only options (no window size, fullscreen, keyboard bindings, or file pickers).
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <atomic>
#include <math.h>
#include <stdbool.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>

#include <SDL3/SDL.h>

#include "imgui.h"
#include "backends/imgui_impl_vulkan.h"

extern "C" {
#include "nvn/vulkan/vk.h"
#include "port_plat_ps5.h"
#include "settings.h"

extern uint64_t plat_now_ns(void);
extern void plat_terminate(void);
extern uint32_t port_pad_buttons(int slot) __attribute__((weak));
extern int16_t port_pad_axis(int slot, int axis) __attribute__((weak));
extern uint64_t renderer_present_count(void) __attribute__((weak));
extern int32_t sceSystemServiceParamGetInt(int32_t paramId, int32_t *value) __attribute__((weak));
}

/* ---- Echoes of Wisdom (Tri-Rod Royal) Palette ---- */
static const ImU32 COL_NIGHT_BG      = IM_COL32(10, 16, 32, 236);
static const ImU32 COL_PANEL_BG      = IM_COL32(15, 24, 46, 244);
static const ImU32 COL_ROW_IDLE      = IM_COL32(20, 32, 60, 210);
static const ImU32 COL_ROW_ACTIVE    = IM_COL32(28, 72, 118, 238);
static const ImU32 COL_ECHO_CYAN     = IM_COL32(50, 197, 255, 255);
static const ImU32 COL_ECHO_CYAN_DIM = IM_COL32(50, 197, 255, 90);
static const ImU32 COL_TRI_GOLD      = IM_COL32(242, 202, 82, 255);
static const ImU32 COL_TRI_GOLD_GLOW = IM_COL32(255, 232, 144, 255);
static const ImU32 COL_TRI_GOLD_DIM  = IM_COL32(180, 148, 62, 165);
static const ImU32 COL_WATERMARK     = IM_COL32(242, 202, 82, 22);
static const ImU32 COL_IVORY         = IM_COL32(247, 242, 228, 255);
static const ImU32 COL_MUTED         = IM_COL32(162, 180, 212, 255);
static const ImU32 COL_GOOD_GREEN    = IM_COL32(82, 224, 156, 255);
static const ImU32 COL_WARN_AMBER    = IM_COL32(246, 178, 74, 255);

enum {
    EOW_MENU_BTN_L3       = 0x00000002u,
    EOW_MENU_BTN_R3       = 0x00000004u,
    EOW_MENU_BTN_OPTIONS  = 0x00000008u,
    EOW_MENU_BTN_L1       = 0x00000400u,
    EOW_MENU_BTN_R1       = 0x00000800u,
    EOW_MENU_BTN_TOUCHPAD = 0x00100000u
};

/* ---- State ---- */
static std::atomic<int> g_menu_open{0};
static std::atomic<int> g_hud_mode{1}; /* 0=off, 1=compact pill, 2=full PS5 card */
static int g_sel = 0;
static bool g_exit_confirm = false;
static int g_nav_cooldown = 0;
static bool g_imgui_ready = false;
static bool g_imgui_failed = false;
static ImGuiContext *g_imgui_ctx = nullptr;
static ImFont *g_font_body = nullptr;
static ImFont *g_font_title = nullptr;

/* Smooth FPS tracking */
static uint64_t g_fps_last_ns = 0;
static uint64_t g_fps_last_pres = 0;
static float g_fps_cur = 60.0f;
static float g_frame_ms = 16.67f;

/* ---- PS5 System Language Detection (ES / EN) ---- */
static int g_is_es = -1;
static bool is_es(void) {
    if (g_is_es >= 0) return g_is_es != 0;
    int32_t sys_lang = 1;
    if (sceSystemServiceParamGetInt && sceSystemServiceParamGetInt(1, &sys_lang) == 0) {
        g_is_es = (sys_lang == 4 || sys_lang == 20) ? 1 : 0;
        return g_is_es != 0;
    }
    g_is_es = 1;
    return true;
}

static const char *tr(const char *es, const char *en) {
    (void)es;
    (void)is_es;
    return en;
}

/* ---- Procedural Tri-Rod Triangle Emblem ---- */
static void draw_tri_emblem(ImDrawList *dl, ImVec2 c, float r, ImU32 col_gold, ImU32 col_cyan) {
    /* Central glowing Tri triangle */
    ImVec2 p0(c.x, c.y - r);
    ImVec2 p1(c.x - r * 0.866f, c.y + r * 0.5f);
    ImVec2 p2(c.x + r * 0.866f, c.y + r * 0.5f);
    dl->AddTriangle(p0, p1, p2, col_gold, 2.2f);
    /* Inner echo glow */
    float r2 = r * 0.48f;
    ImVec2 q0(c.x, c.y + r2);
    ImVec2 q1(c.x - r2 * 0.866f, c.y - r2 * 0.5f);
    ImVec2 q2(c.x + r2 * 0.866f, c.y - r2 * 0.5f);
    dl->AddTriangleFilled(q0, q1, q2, col_cyan);
    /* Orbiting Echo sparks */
    dl->AddCircleFilled(ImVec2(c.x - r * 1.15f, c.y - r * 0.35f), r * 0.14f, col_cyan);
    dl->AddCircleFilled(ImVec2(c.x + r * 1.15f, c.y - r * 0.35f), r * 0.14f, col_cyan);
    dl->AddCircleFilled(ImVec2(c.x, c.y + r * 1.05f), r * 0.14f, col_gold);
}

/* ---- PS5-Only Menu Items ---- */
enum {
    ITEM_OUT_RES = 0,
    ITEM_RES,
    ITEM_UPSCALER,
    ITEM_AA,
    ITEM_FPS_CAP,
    ITEM_SHADERS,
    ITEM_HUD,
    ITEM_VOLUME,
    ITEM_REVERB,
    ITEM_PROMPTS,
    ITEM_DPAD_MOVE,
    ITEM_LANGUAGE,
    ITEM_EXIT_PS5,
    ITEM_COUNT
};

static const int k_out_res_vals[] = {1080, 1440, 2160};
static int g_out_res_idx = -1;

static int out_res_get_idx(void) {
    if (g_out_res_idx >= 0) return g_out_res_idx;
    g_out_res_idx = 2; /* Default: 4K 2160p (4K FSR) */
    const char *root = getenv("EOWRECOMP_DATA_ROOT");
    FILE *f = NULL;
    if (root && *root) {
        char path[320];
        snprintf(path, sizeof(path), "%s/ps5_output_res.txt", root);
        f = fopen(path, "rb");
    }
    if (!f) {
        f = fopen("/app0/ps5_output_res.txt", "rb");
    }
    if (f) {
        char buf[32] = {0};
        if (fgets(buf, sizeof(buf), f)) {
            int v = atoi(buf);
            if (v == 1440) g_out_res_idx = 1;
            else if (v == 2160 || v == 4) g_out_res_idx = 2;
        }
        fclose(f);
    }
    return g_out_res_idx;
}

static void out_res_save(int idx) {
    g_out_res_idx = idx;
    const char *root = getenv("EOWRECOMP_DATA_ROOT");
    if (!root || !*root) return;
    char path[320];
    snprintf(path, sizeof(path), "%s/ps5_output_res.txt", root);
    FILE *f = fopen(path, "wb");
    if (f) {
        fprintf(f, "%d\n", k_out_res_vals[idx % 3]);
        fclose(f);
    }
}

static const int k_res_modes[] = {RES_MATCH, RES_DYNAMIC, RES_Q75, RES_Q50, 2};
static int res_to_idx(int m) {
    for (int i = 0; i < 5; i++) if (k_res_modes[i] == m) return i;
    return 0;
}

static const int k_fps_caps[] = {60, 30, 0};
static int fps_to_idx(int c) {
    for (int i = 0; i < 3; i++) if (k_fps_caps[i] == c) return i;
    return 0;
}

static void adjust_item(int item, int dir) {
    bool changed = false;
    switch (item) {
    case ITEM_OUT_RES: {
        int idx = (out_res_get_idx() + dir + 3) % 3;
        out_res_save(idx);
        break;
    }
    case ITEM_RES: {
        int idx = (res_to_idx(g_settings.res_mode) + dir + 5) % 5;
        g_settings.res_mode = k_res_modes[idx];
        changed = true;
        break;
    }
    case ITEM_UPSCALER:
        g_settings.upscaler = (g_settings.upscaler == UPSCALE_FSR1) ? UPSCALE_BILINEAR : UPSCALE_FSR1;
        changed = true;
        break;
    case ITEM_AA:
        g_settings.antialias = (g_settings.antialias == AA_SMAA) ? AA_OFF : AA_SMAA;
        changed = true;
        break;
    case ITEM_FPS_CAP: {
        int idx = (fps_to_idx(g_settings.fps_limit) + dir + 3) % 3;
        g_settings.fps_limit = k_fps_caps[idx];
        changed = true;
        break;
    }
    case ITEM_SHADERS: {
        static const int k_modes[3] = {SHADER_ASYNC, SHADER_SMART, SHADER_SYNC};
        int cur = 0;
        for (int i = 0; i < 3; i++) if (k_modes[i] == g_settings.sync_shaders) cur = i;
        g_settings.sync_shaders = k_modes[(cur + dir + 3) % 3];
        changed = true;
        break;
    }
    case ITEM_HUD: {
        int m = (g_hud_mode.load() + dir + 3) % 3;
        g_hud_mode.store(m);
        g_settings.show_fps = (m > 0);
        changed = true;
        break;
    }
    case ITEM_VOLUME: {
        int pct = (int)lroundf(g_settings.volume * 100.0f) + dir * 10;
        if (pct < 0) pct = 0;
        if (pct > 100) pct = 100;
        g_settings.volume = (float)pct / 100.0f;
        changed = true;
        break;
    }
    case ITEM_REVERB:
        g_settings.reverb = !g_settings.reverb;
        changed = true;
        break;
    case ITEM_PROMPTS:
        g_settings.prompts = (g_settings.prompts == PROMPTS_NINTENDO) ? PROMPTS_PLAYSTATION : PROMPTS_NINTENDO;
        changed = true;
        break;
    case ITEM_DPAD_MOVE:
        g_settings.dpad_move = !g_settings.dpad_move;
        changed = true;
        break;
    case ITEM_LANGUAGE: {
        int lang = (g_settings.language + dir + N_LANGUAGES) % N_LANGUAGES;
        g_settings.language = lang;
        changed = true;
        break;
    }
    case ITEM_EXIT_PS5:
        if (dir == 0) {
            if (!g_exit_confirm) {
                g_exit_confirm = true;
            } else {
                settings_save();
                plat_terminate();
            }
        }
        break;
    default:
        break;
    }
    if (changed) settings_save();
}

static void item_text(int item, const char **label, char *val, size_t vsz) {
    switch (item) {
    case ITEM_OUT_RES: {
        *label = tr("Salida HDMI PS5 (reiniciar)", "PS5 HDMI Output (restart)");
        int idx = out_res_get_idx();
        if (idx == 1) snprintf(val, vsz, "%s", tr("1440p", "1440p"));
        else if (idx == 2) snprintf(val, vsz, "%s", tr("4K 2160p (Predeterminado)", "4K 2160p (Default)"));
        else snprintf(val, vsz, "%s", tr("1080p", "1080p"));
        break;
    }
    case ITEM_RES:
        *label = tr("Resolución Interna", "Internal Resolution");
        switch (g_settings.res_mode) {
        case RES_DYNAMIC: snprintf(val, vsz, "%s", tr("Dinámica (60 FPS)", "Dynamic (60 FPS)")); break;
        case RES_Q75:
            if (out_res_get_idx() == 2) snprintf(val, vsz, "%s", tr("4K FSR (75% -> 4K)", "4K FSR (75% -> 4K)"));
            else if (out_res_get_idx() == 1) snprintf(val, vsz, "%s", tr("1440p FSR (75% -> 1440p)", "1440p FSR (75% -> 1440p)"));
            else snprintf(val, vsz, "%s", tr("75% (FSR)", "75% (FSR)"));
            break;
        case RES_Q50:     snprintf(val, vsz, "50%%"); break;
        case 2:           snprintf(val, vsz, "%s", tr("4K 2x (Supersample)", "4K 2x (Supersample)")); break;
        default:          snprintf(val, vsz, "%s", tr("Nativa (Salida PS5)", "Native (PS5 Output)")); break;
        }
        break;
    case ITEM_UPSCALER:
        *label = tr("Escalador de Imagen", "Image Upscaler");
        snprintf(val, vsz, "%s", g_settings.upscaler == UPSCALE_FSR1 ? "AMD FSR 1" : tr("Bilineal", "Bilinear"));
        break;
    case ITEM_AA:
        *label = tr("Antialiasing", "Anti-Aliasing");
        snprintf(val, vsz, "%s", g_settings.antialias == AA_SMAA ? "SMAA" : tr("Desactivado", "Off"));
        break;
    case ITEM_FPS_CAP:
        *label = tr("Límite de FPS", "Frame Rate Limit");
        if (g_settings.fps_limit == 30) snprintf(val, vsz, "30 FPS");
        else if (g_settings.fps_limit == 0) snprintf(val, vsz, "%s", tr("Sin límite", "Unlimited"));
        else snprintf(val, vsz, "60 FPS");
        break;
    case ITEM_SHADERS:
        *label = tr("Compilación de Pipelines", "Pipeline Compilation");
        if (g_settings.sync_shaders == SHADER_ASYNC)
            snprintf(val, vsz, "%s", tr("Asíncrona (Sin tirones)", "Async (No Stutter)"));
        else if (g_settings.sync_shaders == SHADER_SMART)
            snprintf(val, vsz, "%s", tr("Inteligente", "Smart"));
        else
            snprintf(val, vsz, "%s", tr("Síncrona", "Sync"));
        break;
    case ITEM_HUD:
        *label = tr("HUD de FPS (L3+R3)", "FPS HUD (L3+R3)");
        switch (g_hud_mode.load()) {
        case 1:  snprintf(val, vsz, "%s", tr("Compacto", "Compact Pill")); break;
        case 2:  snprintf(val, vsz, "%s", tr("Tarjeta PS5", "Full PS5 Card")); break;
        default: snprintf(val, vsz, "%s", tr("Desactivado", "Off")); break;
        }
        break;
    case ITEM_VOLUME:
        *label = tr("Volumen Maestro", "Master Volume");
        snprintf(val, vsz, "%d%%", (int)lroundf(g_settings.volume * 100.0f));
        break;
    case ITEM_REVERB:
        *label = tr("Reverberación de Audio", "Room Reverb");
        snprintf(val, vsz, "%s", g_settings.reverb ? tr("Activada", "On") : tr("Desactivada", "Off"));
        break;
    case ITEM_PROMPTS:
        *label = tr("Iconos de Botones", "Button Prompts");
        snprintf(val, vsz, "%s", g_settings.prompts == PROMPTS_NINTENDO ? "Nintendo" : "PlayStation (DualSense)");
        break;
    case ITEM_DPAD_MOVE:
        *label = tr("Cruceta (D-Pad) como Stick", "D-Pad as Left Stick");
        snprintf(val, vsz, "%s", g_settings.dpad_move ? tr("Activado", "On") : tr("Desactivado", "Off"));
        break;
    case ITEM_LANGUAGE:
        *label = tr("Idioma (requiere reinicio)", "Language (requires restart)");
        snprintf(val, vsz, "%s", g_language_names[g_settings.language % N_LANGUAGES]);
        break;
    case ITEM_EXIT_PS5:
        *label = tr("Salir al Menú Principal de PS5", "Exit to PS5 Home Screen");
        snprintf(val, vsz, "%s", g_exit_confirm
                                     ? tr("¿Seguro? Pulsa X otra vez", "Sure? Press X again")
                                     : tr("Pulsa X", "Press X"));
        break;
    default:
        *label = "";
        val[0] = '\0';
        break;
    }
}

/* ---- ImGui Vulkan Lazy Initialization ---- */
static bool ensure_imgui_init(void) {
    if (g_imgui_ready) return true;
    if (g_imgui_failed) return false;
    if (!g_vk.dev || !g_vk.phys || !g_vk.inst || !g_vk.queue) return false;

    IMGUI_CHECKVERSION();
    g_imgui_ctx = ImGui::CreateContext();
    ImGui::SetCurrentContext(g_imgui_ctx);
    ImGuiIO &io = ImGui::GetIO();
    io.IniFilename = nullptr;
    io.LogFilename = nullptr;

    /* Load crisp DejaVuSans.ttf bundled in /app0/ (supports Spanish accents). */
    static const ImWchar ranges[] = {0x0020, 0x00FF, 0};
    ImFontConfig cfg;
    cfg.OversampleH = 2;
    cfg.OversampleV = 2;
    FILE *tf = fopen("/app0/DejaVuSans.ttf", "rb");
    if (tf) {
        fclose(tf);
        g_font_body = io.Fonts->AddFontFromFileTTF("/app0/DejaVuSans.ttf", 24.0f, &cfg, ranges);
        g_font_title = io.Fonts->AddFontFromFileTTF("/app0/DejaVuSans.ttf", 32.0f, &cfg, ranges);
    }
    if (!g_font_body) g_font_body = io.Fonts->AddFontDefault();
    if (!g_font_title) g_font_title = g_font_body;

    ImGui_ImplVulkan_InitInfo ii = {};
    ii.ApiVersion = VK_API_VERSION_1_3;
    ii.Instance = g_vk.inst;
    ii.PhysicalDevice = g_vk.phys;
    ii.Device = g_vk.dev;
    ii.QueueFamily = g_vk.qfam;
    ii.Queue = g_vk.queue;
    ii.DescriptorPoolSize = 32;
    ii.MinImageCount = 2;
    ii.ImageCount = (g_vk.sc_count > 3 ? g_vk.sc_count : 3) + 1;
    ii.MSAASamples = VK_SAMPLE_COUNT_1_BIT;
    ii.PipelineCache = g_vk.pcache;
    ii.UseDynamicRendering = true;
    ii.PipelineRenderingCreateInfo.sType = VK_STRUCTURE_TYPE_PIPELINE_RENDERING_CREATE_INFO_KHR;
    ii.PipelineRenderingCreateInfo.colorAttachmentCount = 1;
    ii.PipelineRenderingCreateInfo.pColorAttachmentFormats = &g_vk.sc_format;

    if (!ImGui_ImplVulkan_Init(&ii)) {
        g_imgui_failed = true;
        return false;
    }
    g_imgui_ready = true;
    return true;
}

static void update_fps_stats(void) {
    uint64_t now = plat_now_ns();
    uint64_t pres = renderer_present_count ? renderer_present_count() : 0;
    if (g_fps_last_ns == 0) {
        g_fps_last_ns = now;
        g_fps_last_pres = pres;
        return;
    }
    uint64_t dt_ns = now - g_fps_last_ns;
    if (dt_ns >= 250000000ull) {
        double dt_s = (double)dt_ns / 1e9;
        uint64_t df = pres >= g_fps_last_pres ? (pres - g_fps_last_pres) : 0;
        float inst = dt_s > 0.01 ? (float)((double)df / dt_s) : 0.0f;
        g_fps_cur = g_fps_cur * 0.4f + inst * 0.6f;
        g_frame_ms = g_fps_cur > 0.5f ? (1000.0f / g_fps_cur) : 0.0f;
        g_fps_last_ns = now;
        g_fps_last_pres = pres;
    }
}

static const char *hud_res_label(uint32_t phys_h) {
    bool is_scaled = (g_settings.res_mode == RES_Q75 || g_settings.res_mode == RES_Q50 ||
                      g_settings.res_mode == RES_DYNAMIC);
    bool fsr = (g_settings.upscaler == UPSCALE_FSR1) && is_scaled;
    if (g_settings.res_mode == 2) return "4K 2x";
    if (phys_h >= 2000u) return fsr ? "4K FSR" : "4K";
    if (phys_h >= 1400u) return fsr ? "1440p FSR" : "1440p";
    return fsr ? "1080p FSR" : "1080p";
}

static void draw_hud_overlay(ImDrawList *dl, float W, float H, uint32_t phys_w, uint32_t phys_h) {
    (void)W;
    int mode = g_hud_mode.load();
    if (mode <= 0) return;

    const char *rtag = hud_res_label(phys_h);
    ImU32 fps_col = g_fps_cur >= 55.0f ? COL_GOOD_GREEN
                  : g_fps_cur >= 28.0f ? COL_TRI_GOLD
                  : COL_WARN_AMBER;

    if (mode == 1) {
        /* Compact Echoes Tri-Rod FPS Pill (bottom-left, clear of hearts & buttons) */
        char buf[64];
        snprintf(buf, sizeof(buf), "%.1f FPS  |  %.1f ms  |  %s", g_fps_cur, g_frame_ms, rtag);
        ImVec2 tsz = g_font_body->CalcTextSizeA(20.0f, FLT_MAX, 0.0f, buf);
        float pw = tsz.x + 56.0f, ph = 36.0f;
        ImVec2 p0(24.0f, H - ph - 20.0f);
        ImVec2 p1(p0.x + pw, p0.y + ph);
        dl->AddRectFilled(p0, p1, COL_NIGHT_BG, 18.0f);
        dl->AddRect(p0, p1, COL_TRI_GOLD_DIM, 18.0f, 0, 1.5f);
        draw_tri_emblem(dl, ImVec2(p0.x + 22.0f, p0.y + ph * 0.5f), 8.5f, COL_TRI_GOLD, COL_ECHO_CYAN);
        dl->AddText(g_font_body, 20.0f, ImVec2(p0.x + 40.0f, p0.y + 8.0f), fps_col, buf);
        return;
    }

    /* Full PS5 Telemetry Card (bottom-left, clear of hearts & buttons) */
    float cw = 370.0f, ch = 128.0f;
    ImVec2 p0(24.0f, H - ch - 20.0f);
    ImVec2 p1(p0.x + cw, p0.y + ch);
    dl->AddRectFilled(p0, p1, COL_NIGHT_BG, 12.0f);
    dl->AddRect(p0, p1, COL_TRI_GOLD, 12.0f, 0, 1.8f);
    draw_tri_emblem(dl, ImVec2(p0.x + 26.0f, p0.y + 26.0f), 11.0f, COL_TRI_GOLD, COL_ECHO_CYAN);
    dl->AddText(g_font_body, 20.0f, ImVec2(p0.x + 48.0f, p0.y + 15.0f), COL_TRI_GOLD_GLOW, "ECHOES OF WISDOM  PS5");

    char l1[96], l2[96], l3[96];
    snprintf(l1, sizeof(l1), "FPS: %.1f   (%.2f ms)", g_fps_cur, g_frame_ms);
    snprintf(l2, sizeof(l2), "GPU: RADV  %s (%ux%u)", rtag, (unsigned)phys_w, (unsigned)phys_h);
    const char *scale_txt = g_settings.res_mode == RES_Q75 ? "75%"
                          : g_settings.res_mode == RES_Q50 ? "50%"
                          : g_settings.res_mode == RES_DYNAMIC ? "Dyn"
                          : g_settings.res_mode == 2 ? "2x"
                          : "100%";
    snprintf(l3, sizeof(l3), "%s: %s (%s)",
             tr("Escalador", "Upscaler"),
             g_settings.upscaler == UPSCALE_FSR1 ? "AMD FSR 1" : tr("Bilineal", "Bilinear"),
             scale_txt);
    dl->AddText(g_font_body, 20.0f, ImVec2(p0.x + 18.0f, p0.y + 48.0f), fps_col, l1);
    dl->AddText(g_font_body, 18.0f, ImVec2(p0.x + 18.0f, p0.y + 74.0f), COL_IVORY, l2);
    dl->AddText(g_font_body, 18.0f, ImVec2(p0.x + 18.0f, p0.y + 98.0f), COL_MUTED, l3);
}

static void draw_ps5_menu(ImDrawList *dl, float W, float H) {
    /* Dim backdrop */
    dl->AddRectFilled(ImVec2(0, 0), ImVec2(W, H), IM_COL32(4, 8, 18, 175));

    float mw = 900.0f;
    float mh = 830.0f;
    ImVec2 m0((W - mw) * 0.5f, (H - mh) * 0.5f);
    ImVec2 m1(m0.x + mw, m0.y + mh);

    /* Main Royal Indigo panel + double gold/cyan border */
    dl->AddRectFilled(m0, m1, COL_PANEL_BG, 16.0f);
    dl->AddRect(m0, m1, COL_TRI_GOLD, 16.0f, 0, 2.5f);
    dl->AddRect(ImVec2(m0.x + 6, m0.y + 6), ImVec2(m1.x - 6, m1.y - 6), COL_ECHO_CYAN_DIM, 12.0f, 0, 1.2f);

    /* Subtle Tri-Rod watermark in background */
    draw_tri_emblem(dl, ImVec2(m1.x - 110.0f, m0.y + 115.0f), 64.0f, COL_WATERMARK, IM_COL32(50, 197, 255, 16));

    /* Header */
    draw_tri_emblem(dl, ImVec2(m0.x + 54.0f, m0.y + 54.0f), 20.0f, COL_TRI_GOLD_GLOW, COL_ECHO_CYAN);
    dl->AddText(g_font_title, 30.0f, ImVec2(m0.x + 92.0f, m0.y + 30.0f), COL_TRI_GOLD_GLOW,
                tr("ECHOES OF WISDOM - PS5 SETTINGS", "ECHOES OF WISDOM - PS5 SETTINGS"));
    dl->AddText(g_font_body, 18.0f, ImVec2(m0.x + 92.0f, m0.y + 66.0f), COL_ECHO_CYAN,
                tr("PlayStation 5 Native Port  |  RADV NAVI21  |  100% Offline",
                   "PlayStation 5 Native Port  |  RADV NAVI21  |  100% Offline"));
    {
        const char *attr = "github.com/Cloudiny";
        ImVec2 asz = g_font_body->CalcTextSizeA(16.0f, FLT_MAX, 0.0f, attr);
        dl->AddText(g_font_body, 16.0f, ImVec2(m1.x - asz.x - 32.0f, m0.y + 68.0f), COL_MUTED, attr);
    }

    /* Gold divider */
    dl->AddLine(ImVec2(m0.x + 28.0f, m0.y + 102.0f), ImVec2(m1.x - 28.0f, m0.y + 102.0f), COL_TRI_GOLD_DIM, 1.5f);

    /* Rows */
    float y = m0.y + 114.0f;
    float row_h = 44.0f;
    float row_gap = 4.0f;
    for (int i = 0; i < ITEM_COUNT; i++) {
        bool active = (i == g_sel);
        ImVec2 r0(m0.x + 28.0f, y);
        ImVec2 r1(m1.x - 28.0f, y + row_h);
        dl->AddRectFilled(r0, r1, active ? COL_ROW_ACTIVE : COL_ROW_IDLE, 8.0f);
        if (active) {
            dl->AddRect(r0, r1, COL_TRI_GOLD_GLOW, 8.0f, 0, 2.0f);
            dl->AddRectFilled(ImVec2(r0.x + 4, r0.y + 7), ImVec2(r0.x + 10, r1.y - 7), COL_ECHO_CYAN, 3.0f);
        }

        const char *lbl = "";
        char val[96] = {0};
        item_text(i, &lbl, val, sizeof(val));

        ImU32 lbl_col = (i == ITEM_EXIT_PS5) ? COL_WARN_AMBER : (active ? COL_IVORY : COL_MUTED);
        ImU32 val_col = active ? COL_TRI_GOLD_GLOW : COL_ECHO_CYAN;

        dl->AddText(g_font_body, 21.0f, ImVec2(r0.x + 24.0f, r0.y + 12.0f), lbl_col, lbl);
        ImVec2 vsz = g_font_body->CalcTextSizeA(21.0f, FLT_MAX, 0.0f, val);
        dl->AddText(g_font_body, 21.0f, ImVec2(r1.x - vsz.x - 24.0f, r0.y + 12.0f), val_col, val);

        y += row_h + row_gap;
    }

    /* Footer controls hint */
    dl->AddLine(ImVec2(m0.x + 28.0f, m1.y - 46.0f), ImVec2(m1.x - 28.0f, m1.y - 46.0f), COL_TRI_GOLD_DIM, 1.0f);
    dl->AddText(g_font_body, 18.0f, ImVec2(m0.x + 36.0f, m1.y - 34.0f), COL_MUTED,
                tr("D-Pad: Navegar   |   Izq/Der o X: Cambiar   |   O: Guardar y Cerrar   |   L1+R1+Options: Menú",
                   "D-Pad: Navigate   |   Left/Right or X: Change   |   O: Save & Close   |   L1+R1+Options: Menu"));
}

static void poll_ps5_combos(void) {
    static std::atomic<int> ps5_defaults_applied{0};
    if (!ps5_defaults_applied.exchange(1)) {
        /* Default to Async pipeline compilation on PS5 so entering new areas stays smooth 60 FPS. */
        const char *cfg = getenv("EOWRECOMP_SETTINGS");
        FILE *f = cfg ? fopen(cfg, "rb") : nullptr;
        if (f) {
            fclose(f);
        } else {
            g_settings.sync_shaders = SHADER_SMART;
            g_settings.prompts = PROMPTS_PLAYSTATION;
        }
    }

    static int prev_menu_combo = 0;
    static int prev_hud_combo = 0;
    static uint64_t last_menu_toggle_ns = 0;
    static uint64_t last_hud_toggle_ns = 0;
    if (!port_pad_buttons) return;

    uint32_t raw = port_pad_buttons(0);
    uint64_t now = plat_now_ns();
    int menu_combo = (((raw & EOW_MENU_BTN_L1) && (raw & EOW_MENU_BTN_R1) && (raw & EOW_MENU_BTN_OPTIONS)) ||
                      ((raw & EOW_MENU_BTN_TOUCHPAD) && (raw & EOW_MENU_BTN_OPTIONS))) ? 1 : 0;
    int hud_combo  = ((raw & EOW_MENU_BTN_L3) && (raw & EOW_MENU_BTN_R3)) ? 1 : 0;

    if (menu_combo && !prev_menu_combo && (now - last_menu_toggle_ns) > 450000000ull) {
        last_menu_toggle_ns = now;
        int was = g_menu_open.load();
        g_menu_open.store(was ? 0 : 1);
        if (was) settings_save();
    }
    prev_menu_combo = menu_combo;

    if (hud_combo && !prev_hud_combo && (now - last_hud_toggle_ns) > 450000000ull) {
        last_hud_toggle_ns = now;
        int m = (g_hud_mode.load() + 1) % 3;
        g_hud_mode.store(m);
        g_settings.show_fps = (m > 0);
        settings_save();
    }
    prev_hud_combo = hud_combo;
}

/* ---- C Hooks called by EoWRecomp runtime ---- */
extern "C" {

void launcher_run(const char *root) {
    (void)root;
    port_ps5_klog("[eow-ps5] launcher_run: game files not yet staged; exiting cleanly\n");
}

bool menu_input_captured(void) {
    return g_menu_open.load() != 0;
}

void menu_apply_window_requests(void *sdl_window) {
    (void)sdl_window;
}

void menu_test_open(void) {
    g_menu_open.store(1);
}

bool menu_handle_event(const SDL_Event *e) {
    if (!g_menu_open.load()) return false;
    if (!e) return true;

    if (e->type == SDL_EVENT_GAMEPAD_BUTTON_DOWN) {
        switch (e->gbutton.button) {
        case SDL_GAMEPAD_BUTTON_DPAD_UP:
            if (g_sel > 0) g_sel--;
            g_exit_confirm = false;
            break;
        case SDL_GAMEPAD_BUTTON_DPAD_DOWN:
            if (g_sel + 1 < ITEM_COUNT) g_sel++;
            g_exit_confirm = false;
            break;
        case SDL_GAMEPAD_BUTTON_DPAD_LEFT:
            g_exit_confirm = false;
            adjust_item(g_sel, -1);
            break;
        case SDL_GAMEPAD_BUTTON_DPAD_RIGHT:
            g_exit_confirm = false;
            adjust_item(g_sel, +1);
            break;
        case SDL_GAMEPAD_BUTTON_SOUTH: /* Cross (X) */
            adjust_item(g_sel, (g_sel == ITEM_EXIT_PS5) ? 0 : +1);
            break;
        case SDL_GAMEPAD_BUTTON_EAST:  /* Circle (O) */
            g_exit_confirm = false;
            settings_save();
            g_menu_open.store(0);
            break;
        default:
            break;
        }
        return true;
    }
    if (e->type == SDL_EVENT_GAMEPAD_AXIS_MOTION) {
        if (g_nav_cooldown > 0) {
            g_nav_cooldown--;
            return true;
        }
        if (e->gaxis.axis == SDL_GAMEPAD_AXIS_LEFTY) {
            if (e->gaxis.value < -18000) { if (g_sel > 0) g_sel--; g_exit_confirm = false; g_nav_cooldown = 8; }
            else if (e->gaxis.value > 18000) { if (g_sel + 1 < ITEM_COUNT) g_sel++; g_exit_confirm = false; g_nav_cooldown = 8; }
        } else if (e->gaxis.axis == SDL_GAMEPAD_AXIS_LEFTX) {
            if (e->gaxis.value < -18000) { g_exit_confirm = false; adjust_item(g_sel, -1); g_nav_cooldown = 10; }
            else if (e->gaxis.value > 18000) { g_exit_confirm = false; adjust_item(g_sel, +1); g_nav_cooldown = 10; }
        }
        return true;
    }
    return e->type == SDL_EVENT_GAMEPAD_BUTTON_UP;
}

static ImU32 scale_alpha(ImU32 col, float a) {
    if (a <= 0.0f) return col & 0x00FFFFFFu;
    if (a >= 1.0f) return col;
    uint32_t orig_a = (col >> 24) & 0xFFu;
    uint32_t new_a = (uint32_t)((float)orig_a * a);
    if (new_a > 255u) new_a = 255u;
    return (col & 0x00FFFFFFu) | (new_a << 24);
}

static bool g_boot_toast_done = false;
static uint64_t g_boot_toast_start_ns = 0;

static float boot_toast_alpha(void) {
    if (g_boot_toast_done) return 0.0f;
    uint64_t now = plat_now_ns();
    if (g_boot_toast_start_ns == 0) g_boot_toast_start_ns = now;
    double elapsed = (double)(now - g_boot_toast_start_ns) / 1e9;
    if (elapsed >= 4.5) {
        g_boot_toast_done = true;
        return 0.0f;
    }
    if (elapsed <= 3.5) return 1.0f;
    return (float)(4.5 - elapsed);
}

static void draw_boot_toast(ImDrawList *dl, float W, float H, float alpha) {
    const char *text = "PS5 PORT // GITHUB.COM/CLOUDINY";
    ImVec2 tsz = g_font_body->CalcTextSizeA(17.0f, FLT_MAX, 0.0f, text);
    float pw = tsz.x + 32.0f;
    float ph = 32.0f;
    ImVec2 p0(W - pw - 24.0f, H - ph - 20.0f);
    ImVec2 p1(p0.x + pw, p0.y + ph);
    dl->AddRectFilled(p0, p1, scale_alpha(COL_NIGHT_BG, alpha), 8.0f);
    dl->AddRect(p0, p1, scale_alpha(COL_TRI_GOLD_DIM, alpha), 8.0f, 0, 1.2f);
    dl->AddText(g_font_body, 17.0f, ImVec2(p0.x + 16.0f, p0.y + 7.0f), scale_alpha(COL_MUTED, alpha), text);
}

void menu_render(void *cmd, uint32_t target_w, uint32_t target_h) {
    update_fps_stats();
    poll_ps5_combos();
    bool show_menu = g_menu_open.load() != 0;
    bool show_hud = g_hud_mode.load() > 0;
    float toast_a = boot_toast_alpha();
    bool show_toast = toast_a > 0.001f;
    if (!show_menu && !show_hud && !show_toast) return;
    if (!cmd || target_w == 0 || target_h == 0) return;
    if (!ensure_imgui_init()) return;

    ImGui::SetCurrentContext(g_imgui_ctx);
    ImGuiIO &io = ImGui::GetIO();
    const float logical_w = 1920.0f;
    const float logical_h = 1080.0f;
    io.DisplaySize = ImVec2(logical_w, logical_h);
    io.DisplayFramebufferScale = ImVec2((float)target_w / logical_w, (float)target_h / logical_h);
    io.DeltaTime = 1.0f / 60.0f;

    ImGui_ImplVulkan_NewFrame();
    ImGui::NewFrame();

    ImDrawList *dl = ImGui::GetForegroundDrawList();
    if (show_hud) draw_hud_overlay(dl, logical_w, logical_h, target_w, target_h);
    if (show_toast && !show_menu) draw_boot_toast(dl, logical_w, logical_h, toast_a);
    if (show_menu) draw_ps5_menu(dl, logical_w, logical_h);

    ImGui::Render();
    ImGui_ImplVulkan_RenderDrawData(ImGui::GetDrawData(), (VkCommandBuffer)cmd);
}

int menu_keyboard_run(const char *initial, int max_len, char *out, int cap) {
    const char *src = (initial && *initial) ? initial : "Zelda";
    if (out && cap > 0) {
        int limit = (max_len > 0 && max_len < cap) ? max_len : (cap - 1);
        snprintf(out, (size_t)limit + 1, "%s", src);
    }
    return 1;
}

bool touch_handle_event(const SDL_Event *e) { (void)e; return false; }
uint64_t touch_buttons(void) { return 0; }
void touch_stick(int32_t *lx, int32_t *ly) { if (lx) *lx = 0; if (ly) *ly = 0; }
void vk_imgui_prerotation(int quarter) { (void)quarter; }

} /* extern "C" */
