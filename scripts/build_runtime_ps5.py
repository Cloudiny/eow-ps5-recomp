#!/usr/bin/env python3
# ps5-switch-recomp-template — Parameterized PS5 runtime archive cross-compiler.
# SPDX-License-Identifier: GPL-3.0-or-later
"""Cross-compile the PS5 runtime static archive (headless & Vulkan + FSR 3.1 FrameGen)."""

from __future__ import annotations

import argparse
import concurrent.futures
import json
import os
import shlex
import shutil
import subprocess
import sys
import time
from pathlib import Path

PROJECT_ROOT = Path(__file__).resolve().parent.parent
if str(PROJECT_ROOT) not in sys.path:
    sys.path.insert(0, str(PROJECT_ROOT))

from builder import (  # noqa: E402
    APP_NAME,
    APP_TITLE,
    DATA_SLUG,
    ENV_PREFIX,
    INI_NAME,
    PORT_SLUG,
    RUNTIME_LIB_NAME,
    TITLE_ID,
    UPSTREAM_REPO_NAME,
    env_get,
)

SCRIPTS_DIR = PROJECT_ROOT / "scripts"
if str(SCRIPTS_DIR) not in sys.path:
    sys.path.insert(0, str(SCRIPTS_DIR))

import setup_ps5_headers  # noqa: E402

_ENV_UPSTREAM = env_get("UPSTREAM_SRC")
_ENV_SDK = env_get("PS5_SDK_SRC")
_VENDORED_UPSTREAM = PROJECT_ROOT / "third_party" / "upstream"
UPSTREAM_ROOT = (
    Path(_ENV_UPSTREAM).expanduser().resolve()
    if _ENV_UPSTREAM
    else (_VENDORED_UPSTREAM if (_VENDORED_UPSTREAM / "runtime").is_dir() else PROJECT_ROOT.parent / UPSTREAM_REPO_NAME)
)
UPSTREAM_RUNTIME = UPSTREAM_ROOT / "runtime"
PS5_DIR = PROJECT_ROOT / "ps5"
PS5_INCLUDE_DIR = PS5_DIR / "include"
SDK_DIR = (
    Path(_ENV_SDK).expanduser().resolve()
    if _ENV_SDK
    else PROJECT_ROOT / "third_party" / "ps5-sdk"
)
KIT_DIR = SDK_DIR / "kit"
TOOLS_DIR = SDK_DIR / "tools" / "bin"
STAGED_HEADERS_DIR = PROJECT_ROOT / "build" / "ps5-headers"

FOREIGN_FILES = frozenset(
    {
        f"{PORT_SLUG}.rc",
        "darwin.c",
        "linux.c",
        "macos.c",
        "windows.c",
        "android.c",
        "android_jni.c",
        "win32.c",
        "prof_win.c",
        "switch2_bluez.c",
        "switch2_win.c",
        "renhdrum_recomp_bridge.c",
        # EoWRecomp PC-only / replaced by ps5/eow_*.c adapters
        "gamelib.c",
        "gamebuild.c",
        "movie.c",
        "main.c",
        "imgui_glue.cpp",
    }
)

HEADLESS_SKIP_FILES = frozenset(
    {
        "gfx_window.c",
        "gfx_window_sdl.c",
        "gfx_window_win.c",
    }
)


def port_c_defines() -> list[str]:
    """Return preprocessor -D flags binding C sources to port_config.json."""
    def _c_str(val: str) -> str:
        esc = val.replace("\\", "\\\\").replace('"', '\\"')
        return f'"{esc}"'

    return [
        f"-DPORT_SLUG={_c_str(PORT_SLUG)}",
        f"-DPORT_TITLE={_c_str(APP_TITLE)}",
        f"-DPORT_TITLE_ID={_c_str(TITLE_ID)}",
        f"-DPORT_DATA_SLUG={_c_str(DATA_SLUG)}",
        f"-DPORT_INI_NAME={_c_str(INI_NAME)}",
        f"-DPORT_ENV_PREFIX={_c_str(ENV_PREFIX)}",
    ]


def write_if_changed(path: Path, text: str) -> bool:
    if path.is_file() and path.read_text(encoding="utf-8") == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8", newline="\n")
    return True


def resolve_ar() -> Path:
    for candidate in (
        TOOLS_DIR / "llvm-ar",
        shutil.which("llvm-ar"),
        shutil.which("ar"),
    ):
        if candidate:
            p = Path(candidate)
            if p.is_file():
                return p
    raise FileNotFoundError("Could not locate llvm-ar or ar in ps5-sdk/tools/bin or PATH")


def ensure_staged_headers(dest: Path | None = None) -> Path:
    target = dest if dest is not None else STAGED_HEADERS_DIR
    if (target / "vma" / "vk_mem_alloc.h").is_file() and (target / "zstd.h").is_file():
        return target
    return setup_ps5_headers.stage_ps5_headers(target)


def generate_menu_font_header(inc_dir: Path) -> Path | None:
    """Emit standard C byte array header for Roboto-Medium.ttf when present upstream."""
    font_path = UPSTREAM_RUNTIME / "ui" / "fonts" / "Roboto-Medium.ttf"
    if not font_path.is_file():
        return None
    raw = font_path.read_bytes()
    if len(raw) < 10_000:
        raise ValueError(f"Unexpectedly small menu font {font_path}: {len(raw)} bytes")
    out = inc_dir / "port_menu_font_data.h"
    header_tag = f"/* {PORT_SLUG}-ps5 generated font header: Roboto-Medium.ttf ({len(raw)} bytes) */\n"
    if out.is_file():
        try:
            with out.open("r", encoding="ascii") as f:
                if f.readline() == header_tag:
                    return out
        except OSError:
            pass
    lines = [
        header_tag,
        "#pragma once\n",
        f"static const unsigned char roboto_ttf[{len(raw)}] = {{\n",
    ]
    for i in range(0, len(raw), 16):
        chunk = raw[i : i + 16]
        lines.append("    " + ",".join(f"0x{b:02x}" for b in chunk) + ",\n")
    lines.append("};\n")
    write_if_changed(out, "".join(lines))
    return out


def generate_headless_headers(
    inc_dir: Path,
    write_layout: bool = True,
    write_romfs: bool = True,
) -> None:
    romfs_path = inc_dir / "romfs_config.h"
    layout_path = inc_dir / "layout.h"
    if write_romfs:
        romfs_cfg = (
            "// Phase 1 PS5 headless RomFS placeholder; do not edit.\n"
            "#pragma once\n"
            "#define ROMFS_IMAGE_SIZE 0ull\n"
            '#define ROMFS_IMAGE_SHA256 "0000000000000000000000000000000000000000000000000000000000000000"\n'
            '#define ROMFS_INDEX_SHA256 "0000000000000000000000000000000000000000000000000000000000000000"\n'
            "#define ROMFS_FILE_COUNT 0ull\n"
        )
        write_if_changed(romfs_path, romfs_cfg)
    else:
        romfs_path.unlink(missing_ok=True)

    if write_layout:
        layout_h = (
            "// Phase 1 PS5 headless module layout placeholder; do not edit.\n"
            "#pragma once\n"
            "#define MOD_MAIN_BASE 0x7000000000ull\n"
            "#define MOD_MAIN_SIZE 0x100000ull\n"
            "#define MOD_SDK_BASE 0x7000100000ull\n"
            "#define MOD_SDK_SIZE 0x100000ull\n"
            "#define MOD_COUNT 16\n"
            "#define MOD_LIST(X) X(main, MAIN) X(sdk, SDK)\n"
        )
        write_if_changed(layout_path, layout_h)
    else:
        layout_path.unlink(missing_ok=True)


def is_skipped_upstream(src: Path, mode: str) -> tuple[bool, str]:
    name = src.name
    stem = src.stem
    if stem.endswith("_probe") or stem.endswith("_probe_win"):
        return True, "standalone probe"
    if (
        stem.endswith("_win")
        or stem.endswith("_sdl")
        or stem.startswith("imgui_impl_sdl")
        or stem.startswith("imgui_impl_win")
        or name in FOREIGN_FILES
    ):
        return True, "foreign OS/window/transport"
    if mode == "headless":
        if name.startswith("vk_") or name in HEADLESS_SKIP_FILES:
            return True, "vulkan/window excluded in headless mode"
    return False, ""


def generate_eow_generated_headers(inc_dir: Path) -> str:
    """Generate smaa_hlsl.inc, shader_variants.inc, and staged ELF section headers for EoWRecomp."""
    import hashlib

    inc_dir.mkdir(parents=True, exist_ok=True)

    # 1. smaa_hlsl.inc (from third_party/smaa/SMAA.hlsl)
    smaa_hlsl = UPSTREAM_ROOT / "third_party" / "smaa" / "SMAA.hlsl"
    if smaa_hlsl.is_file():
        raw = smaa_hlsl.read_bytes().replace(b"\r", b"")
        sanitized = bytes(b if b < 128 else ord("?") for b in raw).decode("ascii")
        lines = []
        for line in sanitized.splitlines():
            esc = line.replace("\\", "\\\\").replace('"', '\\"')
            lines.append(f'"{esc}\\n"')
        write_if_changed(inc_dir / "smaa_hlsl.inc", "\n".join(lines) + "\n")

    # 2. shader_variants.inc (from runtime/nvn/shader_variants.txt)
    variants_txt = UPSTREAM_RUNTIME / "nvn" / "shader_variants.txt"
    if variants_txt.is_file():
        raw_text = variants_txt.read_text(encoding="utf-8", errors="replace").replace("\r", "")
        vlines = []
        for line in raw_text.splitlines():
            esc = line.replace("\\", "\\\\").replace('"', '\\"')
            vlines.append(f'"{esc}\\n"')
        vlines.append('""')
        write_if_changed(inc_dir / "shader_variants.inc", "\n".join(vlines) + "\n")

    # 3. Stage ELF section headers (hle.h, ipc.h) so PORT_PS5 uses ELF sections
    #    without mutating third_party/upstream/.
    (inc_dir / "platform.h").unlink(missing_ok=True)
    for hdr_rel in ("hle.h", "ipc.h"):
        src_hdr = UPSTREAM_RUNTIME / hdr_rel
        if src_hdr.is_file():
            txt = src_hdr.read_text(encoding="utf-8")
            patched = txt.replace("#elif defined(__linux__)", "#elif defined(__linux__) || defined(PORT_PS5)")
            if patched != txt:
                write_if_changed(inc_dir / hdr_rel, patched)

    # 4. Precompile all Vulkan built-in shaders (present, clear, FSR1 easu/rcas, SMAA 1x)
    #    offline into ps5_builtin_spv.inc so switching resolution/upscaler/AA on PS5 never
    #    calls shaderc at runtime.
    generate_ps5_builtin_spv_header(inc_dir)

    # 5. Compute SHADER_TRANSLATOR_ID
    h = hashlib.sha256()
    for rel in ("nvn/maxwell/translate.c", "nvn/maxwell/shader.h"):
        p = UPSTREAM_RUNTIME / rel
        if p.is_file():
            h.update(p.read_bytes())
    return h.hexdigest()[:12]


def _shaderc_link_flags() -> list[str]:
    try:
        out = subprocess.check_output(
            ["pkg-config", "--libs", "shaderc"],
            text=True,
            stderr=subprocess.DEVNULL,
        ).strip()
        if out:
            return out.split()
    except (OSError, subprocess.SubprocessError):
        pass
    return ["-lshaderc_shared"]


def generate_ps5_builtin_spv_header(inc_dir: Path) -> None:
    """Compile all upstream shaders.c built-in GLSL shaders offline into ps5_builtin_spv.inc."""
    import hashlib
    shaders_c = UPSTREAM_RUNTIME / "nvn" / "vulkan" / "shaders.c"
    out_inc = inc_dir / "ps5_builtin_spv.inc"
    stamp = inc_dir / ".ps5_builtin_spv.sha256"
    if not shaders_c.is_file():
        return
    src_text = shaders_c.read_text(encoding="utf-8")
    src_hash = hashlib.sha256(src_text.encode("utf-8")).hexdigest()
    if out_inc.is_file() and stamp.is_file() and stamp.read_text(encoding="utf-8").strip() == src_hash:
        return

    clang = shutil.which("clang") or shutil.which("gcc")
    if not clang:
        write_if_changed(out_inc, "static const uint32_t *eow_ps5_builtin_spv_lookup(const char *n, size_t *b){(void)n;(void)b;return 0;}\n")
        return

    s_idx = src_text.find("static const char *builtin_src(")
    e_idx = src_text.find("VkShaderModule vk_builtin_shader(", s_idx)
    if s_idx < 0 or e_idx < 0:
        write_if_changed(out_inc, "static const uint32_t *eow_ps5_builtin_spv_lookup(const char *n, size_t *b){(void)n;(void)b;return 0;}\n")
        return

    builtin_body = src_text[s_idx:e_idx]
    gen_c = inc_dir / "_gen_builtin_spv.c"
    gen_bin = inc_dir / "_gen_builtin_spv"
    gen_src = f"""#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <string.h>
#include <shaderc/shaderc.h>
#define STAGE_VERTEX 0
#define STAGE_FRAGMENT 4
{builtin_body}
int main(void) {{
    const char *names[64];
    int nn = 0;
    names[nn++] = "present.vert";
    names[nn++] = "present.frag";
    names[nn++] = "post.vert";
    names[nn++] = "smaa_edge.frag";
    names[nn++] = "smaa_weight.frag";
    names[nn++] = "smaa_blend.frag";
    names[nn++] = "easu.frag";
    names[nn++] = "rcas.frag";
    names[nn++] = "clear.vert";
    names[nn++] = "clear.frag.none";
    static char clear_names[24][24];
    const char kinds[3] = {{'f', 'i', 'u'}};
    int ci = 0;
    for (int k = 0; k < 3; k++) {{
        for (int idx = 0; idx < 8; idx++) {{
            snprintf(clear_names[ci], sizeof clear_names[ci], "clear.frag.%c%d", kinds[k], idx);
            names[nn++] = clear_names[ci++];
        }}
    }}
    shaderc_compiler_t comp = shaderc_compiler_initialize();
    shaderc_compile_options_t opt = shaderc_compile_options_initialize();
    shaderc_compile_options_set_target_env(opt, shaderc_target_env_vulkan, shaderc_env_version_vulkan_1_2);
    shaderc_compile_options_set_optimization_level(opt, shaderc_optimization_level_performance);
    printf("/* Auto-generated precompiled PS5 Vulkan built-in SPIR-V shaders */\\n");
    for (int i = 0; i < nn; i++) {{
        int stage = 0;
        const char *glsl = builtin_src(names[i], &stage);
        if (!glsl) {{ fprintf(stderr, "missing builtin_src(%s)\\n", names[i]); return 1; }}
        shaderc_shader_kind kind = (stage == STAGE_VERTEX) ? shaderc_vertex_shader : shaderc_fragment_shader;
        shaderc_compilation_result_t r = shaderc_compile_into_spv(comp, glsl, strlen(glsl), kind, names[i], "main", opt);
        if (shaderc_result_get_compilation_status(r) != shaderc_compilation_status_success) {{
            fprintf(stderr, "compile failed for %s: %s\\n", names[i], shaderc_result_get_error_message(r));
            return 1;
        }}
        size_t len = shaderc_result_get_length(r);
        const uint32_t *w = (const uint32_t *)shaderc_result_get_bytes(r);
        printf("static const uint32_t g_ps5_spv_%d[%zu] = {{", i, len / 4);
        for (size_t j = 0; j < len / 4; j++) {{
            if ((j & 7u) == 0u) printf("\\n  ");
            printf("0x%08xu,", w[j]);
        }}
        printf("\\n}};\\n");
        shaderc_result_release(r);
    }}
    printf("static const uint32_t *eow_ps5_builtin_spv_lookup(const char *name, size_t *out_bytes) {{\\n");
    for (int i = 0; i < nn; i++) {{
        printf("  if (!strcmp(name, \\"%s\\")) {{ *out_bytes = sizeof(g_ps5_spv_%d); return g_ps5_spv_%d; }}\\n", names[i], i, i);
    }}
    printf("  return NULL;\\n}}\\n");
    shaderc_compile_options_release(opt);
    shaderc_compiler_release(comp);
    return 0;
}}
"""
    gen_c.write_text(gen_src, encoding="utf-8")
    smaa_c = UPSTREAM_RUNTIME / "nvn" / "smaa_data.c"
    smaa_inc = UPSTREAM_ROOT / "third_party" / "smaa"
    res = subprocess.run(
        [
            clang,
            "-O2",
            f"-I{inc_dir}",
            f"-I{smaa_inc}",
            f"-I{smaa_inc / 'Textures'}",
            str(gen_c),
            str(smaa_c),
            *_shaderc_link_flags(),
            "-o",
            str(gen_bin),
        ],
        capture_output=True,
        text=True,
    )
    if res.returncode != 0:
        raise RuntimeError(f"Failed to build builtin SPIR-V generator: {res.stderr}")
    run = subprocess.run([str(gen_bin)], capture_output=True, text=True)
    if run.returncode != 0:
        raise RuntimeError(f"Failed to generate ps5_builtin_spv.inc: {run.stderr}")
    write_if_changed(out_inc, run.stdout)
    stamp.write_text(src_hash + "\n", encoding="utf-8")
    print(f"[shaders] Precompiled 34 Vulkan built-in SPIR-V shaders (present/clear/FSR1/SMAA) -> {out_inc}")


def stage_ps5_branded_source(src: Path, rel: str, stage_dir: Path) -> Path:
    """Apply clean staged PS5 patches without mutating upstream."""
    if rel in ("dispatch.c", "hle/vi.c", "ipc.c", "kernel.c", "main.c", "nvn/vulkan/device.c", "nvn/vulkan/shaders.c", "services/fs.c", "services/time.c"):
        text = src.read_text(encoding="utf-8")
        patched = text.replace(
            "#elif defined(__linux__)", "#elif defined(__linux__) || defined(PORT_PS5)"
        ).replace(
            "#if defined(_WIN32) || defined(__linux__)",
            "#if defined(_WIN32) || defined(__linux__) || defined(PORT_PS5)",
        )
        if rel == "services/fs.c":
            patched = (
                "#include <stdint.h>\n"
                '#include "../settings.h"\n'
                "extern const char *port_ps5_data_root(void);\n"
                "extern int port_ps5_mem_back_range(uint64_t addr, uint64_t size, int writable);\n"
                + patched.replace(
                    "static bool mod_romfs_override(const char *path, char *host, size_t n) {\n"
                    "    (void)path, (void)host, (void)n;\n"
                    "    return false;\n"
                    "}",
                    "static bool mod_romfs_override(const char *path, char *host, size_t n) {\n"
                    "    if (!path || !host || n < 32 || g_settings.prompts == PROMPTS_NINTENDO) return false;\n"
                    "    const char *root = port_ps5_data_root();\n"
                    "    while (*path == '/') path++;\n"
                    "    struct stat _sb;\n"
                    "    if (root && *root) {\n"
                    '        snprintf(host, n, "%s/romfs-patches-ps/%s", root, path);\n'
                    "        if (stat(host, &_sb) == 0 && S_ISREG(_sb.st_mode)) return true;\n"
                    "    }\n"
                    '    snprintf(host, n, "/app0/romfs-patches-ps/%s", path);\n'
                    "    return stat(host, &_sb) == 0 && S_ISREG(_sb.st_mode);\n"
                    "}",
                )
                .replace(
                    "#ifdef _WIN32  // no d_type",
                    "#if defined(_WIN32) || defined(PORT_PS5)  // PS5 exFAT may return DT_UNKNOWN",
                )
                .replace(
                    "                r = in < ov[i].size ? pread(ov[i].fd, dst + done, n < ov[i].size - in ? n : ov[i].size - in, (off_t)in) : 0;",
                    "                if (dst && n) (void)port_ps5_mem_back_range((uint64_t)(uintptr_t)(dst + done), (uint64_t)n, 1);\n"
                    "                r = in < ov[i].size ? pread(ov[i].fd, dst + done, n < ov[i].size - in ? n : ov[i].size - in, (off_t)in) : 0;",
                )
                .replace(
                    "    return pread(fd, dst, n, off);",
                    "    if (dst && n) (void)port_ps5_mem_back_range((uint64_t)(uintptr_t)dst, (uint64_t)n, 1);\n"
                    "    return pread(fd, dst, n, off);",
                )
                .replace(
                    "        ssize_t n = pread(f->fd, (void *)(uintptr_t)b->addr, (size_t)size, off);",
                    "        if (b->addr && size > 0) (void)port_ps5_mem_back_range(b->addr, (uint64_t)size, 1);\n"
                    "        ssize_t n = pread(f->fd, (void *)(uintptr_t)b->addr, (size_t)size, off);",
                )
                .replace(
                    "        if (pwrite(f->fd, (void *)(uintptr_t)a->addr, (size_t)size, off) < 0) resp->result = errno_result();",
                    "        if (a->addr && size > 0) (void)port_ps5_mem_back_range(a->addr, (uint64_t)size, 0);\n"
                    "        if (pwrite(f->fd, (void *)(uintptr_t)a->addr, (size_t)size, off) < 0) resp->result = errno_result();",
                )
            )
        if rel == "services/time.c":
            patched = patched.replace(
                'memcpy(o + 16, utc ? "UTC" : tm.tm_zone, 4);',
                'memcpy(o + 16, (utc || !tm.tm_zone) ? "UTC" : tm.tm_zone, 4);',
            )
        if rel == "hle/vi.c":
            patched = patched.replace(
                "pthread_mutex_lock(&g_klock);",
                'uint64_t _vt0 = plat_now_ns(); pthread_mutex_lock(&g_klock); '
                'uint64_t _vdt = (plat_now_ns() - _vt0) / 1000000ull; '
                'if (_vdt > 100) LOG("[vi] g_klock WAIT %llums!\\n", (unsigned long long)_vdt);',
            )
        if rel == "nvn/vulkan/shaders.c":
            patched = (
                "#include <stddef.h>\n"
                "#include <stdint.h>\n"
                "#include <string.h>\n"
                '#include "ps5_builtin_spv.inc"\n'
                "extern const char *port_ps5_data_root(void);\n"
                "extern uint32_t *eow_ps5_shader_pack_load(uint64_t hash, size_t *nwords);\n"
                + patched.replace(
                    "uint32_t *out = nocache ? NULL : cache_load(h, nwords);",
                    "uint32_t *out = nocache ? NULL : eow_ps5_shader_pack_load(h, nwords);\n"
                    "    if (!out && !nocache) out = cache_load(h, nwords);",
                ).replace(
                    'char path[64];\n    snprintf(path, sizeof path, "cache/spirv/%016llx.spv", (unsigned long long)h);',
                    'char path[384];\n    snprintf(path, sizeof path, "%s/shader-cache/%016llx.spv", port_ps5_data_root(), (unsigned long long)h);',
                ).replace(
                    'char path[64], tmp[80];\n    snprintf(path, sizeof path, "cache/spirv/%016llx.spv", (unsigned long long)h);',
                    'char path[384], tmp[416];\n    snprintf(path, sizeof path, "%s/shader-cache/%016llx.spv", port_ps5_data_root(), (unsigned long long)h);',
                ).replace(
                    'mkdir("cache", 0755); mkdir("cache/spirv", 0755);',
                    'char _sc_dir[320]; snprintf(_sc_dir, sizeof _sc_dir, "%s/shader-cache", port_ps5_data_root()); mkdir(_sc_dir, 0777);',
                ).replace(
                    "    int stage = 0;\n    const char *src = builtin_src(name, &stage);",
                    "    size_t _spv_bytes = 0;\n"
                    "    const uint32_t *_spv = eow_ps5_builtin_spv_lookup(name, &_spv_bytes);\n"
                    "    if (_spv && _spv_bytes) {\n"
                    "        VkShaderModuleCreateInfo _ci = {.sType = VK_STRUCTURE_TYPE_SHADER_MODULE_CREATE_INFO, .codeSize = _spv_bytes, .pCode = _spv};\n"
                    "        VkShaderModule _m = VK_NULL_HANDLE;\n"
                    "        if (vkCreateShaderModule(g_vk.dev, &_ci, NULL, &_m) == VK_SUCCESS && _m) {\n"
                    '            if (n < 64) { snprintf(cache[n].name, sizeof cache[n].name, "%s", name); cache[n++].m = _m; }\n'
                    "            return _m;\n"
                    "        }\n"
                    "    }\n"
                    "    int stage = 0;\n    const char *src = builtin_src(name, &stage);",
                )
            )
        if rel == "kernel.c":
            # PS5 flexible memory (FMEM) is ~1000 MiB total; 256 MiB host stack per guest thread
            # exhausts FMEM after 2-3 threads (ENOMEM). 8 MiB per thread fits 32+ threads cleanly.
            patched = patched.replace(
                "pthread_attr_setstacksize(&attr, 256ull << 20);",
                "pthread_attr_setstacksize(&attr, 8ull << 20);",
            ).replace(
                "pthread_create(&t->host, &attr, thread_main, t);",
                'int _ps5_prc = pthread_create(&t->host, &attr, thread_main, t); '
                'if (_ps5_prc != 0) LOG("[kernel] pthread_create FAILED rc=%d handle=0x%x\\n", _ps5_prc, t->handle);',
            ) + (
                "\nint kernel_sample_main_thread(pthread_t *out) {\n"
                "    for (KThread *t = g_threads; t; t = t->anext)\n"
                "        if (t->id == 80 && t->started && !t->finished) { *out = t->host; return 1; }\n"
                "    return 0;\n"
                "}\n"
            )
        if rel == "nvn/vulkan/device.c":
            patched = (
                "extern void plat_terminate(void);\n"
                "extern volatile const char *g_eow_ps5_stage;\n"
                + patched.replace('#include "../../', '#include "').replace('#include "../', '#include "')
                .replace(
                    "bool have = vk_frame_begin(black);",
                    'g_eow_ps5_stage = "vk_frame_begin";\n    bool have = vk_frame_begin(black);\n    g_eow_ps5_stage = "vk_present_draw";',
                    1,
                )
                .replace(
                    'vk_frame_end(shot ? getenv("EOWRECOMP_SHOT_PATH") ? getenv("EOWRECOMP_SHOT_PATH") : "build/window.png" : NULL);',
                    'g_eow_ps5_stage = "vk_frame_end";\n        vk_frame_end(shot ? getenv("EOWRECOMP_SHOT_PATH") ? getenv("EOWRECOMP_SHOT_PATH") : "build/window.png" : NULL);\n        g_eow_ps5_stage = "post_present";',
                    1,
                )
                .replace(
                    "input_frame(total_frames);",
                    'input_frame(total_frames);\n    g_eow_ps5_stage = "guest";',
                    1,
                )
            )
        if patched != text:
            out = stage_dir / rel
            out.parent.mkdir(parents=True, exist_ok=True)
            write_if_changed(out, patched)
            return out

    return src


def _default_build_root() -> Path:
    """Return writable build root honoring WORK_ROOT and avoiding Read-Only SquashFS / $HOME."""
    work_root = env_get("WORK_ROOT")
    if work_root:
        return Path(work_root).expanduser().resolve() / "build"
    if env_get("APPIMAGE_ROOT"):
        cwd = Path.cwd()
        if str(cwd).startswith("/tmp/.mount_") or not os.access(cwd, os.W_OK):
            return Path(f"/tmp/{APP_NAME}-work") / "build"
        root = cwd.parent if cwd.name == "out" and os.access(cwd.parent, os.W_OK) else cwd
        return root / ".work" / "build"
    return PROJECT_ROOT / "build"


def collect_sources(
    mode: str,
    build_root: Path | None = None,
) -> tuple[list[tuple[Path, str]], list[dict[str, str]]]:
    """Return ([(src_path, rel_label)], skipped_records) for *mode*."""
    sources: list[tuple[Path, str]] = []
    skipped: list[dict[str, str]] = []
    resolved_build_root = (build_root if build_root is not None else _default_build_root()).resolve()
    stage_dir = resolved_build_root / mode / "ps5_ui"

    if UPSTREAM_RUNTIME.is_dir():
        patterns = [
            "*.c",
            "hle/*.c",
            "services/*.c",
            "nvn/*.c",
            "nvn/maxwell/*.c",
        ]
        if mode == "vulkan":
            patterns.extend(
                [
                    "nvn/vulkan/*.c",
                    "nvn/vulkan/*.cpp",
                ]
            )

        upstream_candidates = sorted(
            {p for pat in patterns for p in UPSTREAM_RUNTIME.glob(pat)},
            key=lambda p: p.relative_to(UPSTREAM_RUNTIME).as_posix(),
        )
        for src in upstream_candidates:
            rel = src.relative_to(UPSTREAM_RUNTIME).as_posix()
            skip, reason = is_skipped_upstream(src, mode)
            if skip:
                skipped.append({"path": f"upstream/{rel}", "reason": reason})
                continue
            effective_src = stage_ps5_branded_source(src, rel, stage_dir)
            sources.append((effective_src, f"upstream/{rel}"))
    elif mode != "standalone":
        raise FileNotFoundError(
            f"Missing upstream runtime directory: {UPSTREAM_RUNTIME}. "
            f"Clone {UPSTREAM_REPO_NAME} beside this repo or set {ENV_PREFIX}_UPSTREAM_SRC."
        )

    ps5_sources = [
        PS5_DIR / "port_mem_ps5.c",
        PS5_DIR / "port_display_ps5.c",
        PS5_DIR / "port_input_ps5.c",
        PS5_DIR / "port_audio_ps5.c",
        PS5_DIR / "port_fast_mem_ps5.c",
        PS5_DIR / "port_clock_wrap_ps5.c",
        PS5_DIR / "port_heap_guard_ps5.c",
        PS5_DIR / "eow_platform_ps5.c",
        PS5_DIR / "eow_gamelib_ps5.c",
        PS5_DIR / "eow_movie_ps5.c",
    ]
    if mode == "vulkan":
        imgui_root = UPSTREAM_ROOT / "third_party" / "imgui"
        for im_rel in (
            "imgui.cpp",
            "imgui_draw.cpp",
            "imgui_widgets.cpp",
            "imgui_tables.cpp",
            "backends/imgui_impl_vulkan.cpp",
        ):
            im_src = imgui_root / im_rel
            if im_src.is_file():
                sources.append((im_src, f"imgui/{im_rel}"))
        ps5_sources.extend(
            [
                PS5_DIR / "port_vk_dispatch.c",
                PS5_DIR / "port_video_ps5.c",
                PS5_DIR / "port_fg_bridge.c",
                PS5_DIR / "eow_sdl_ps5.c",
                PS5_DIR / "eow_shaderc_ps5.c",
                PS5_DIR / "eow_shader_pack_ps5.c",
                PS5_DIR / "eow_menu_ps5.cpp",
            ]
        )
    else:
        ps5_sources.append(PS5_DIR / "eow_ui_stubs_ps5.c")

    for src in ps5_sources:
        if not src.is_file():
            raise FileNotFoundError(f"Missing PS5 runtime source: {src}")
        sources.append((src, f"ps5/{src.name}"))

    return sources, skipped


def parse_depfile(dep_path: Path) -> list[Path]:
    if not dep_path.is_file():
        return []
    raw = dep_path.read_text(encoding="utf-8", errors="replace").replace("\\\n", " ")
    if ":" not in raw:
        return []
    _, deps_part = raw.split(":", 1)
    return [Path(token) for token in shlex.split(deps_part)]


def needs_rebuild(src: Path, obj: Path, dep: Path, cmd_sig: str, sig_path: Path) -> bool:
    if not obj.is_file() or not sig_path.is_file():
        return True
    if sig_path.read_text(encoding="utf-8") != cmd_sig:
        return True
    obj_mtime = obj.stat().st_mtime
    if src.stat().st_mtime > obj_mtime:
        return True
    deps = parse_depfile(dep)
    if not deps:
        return True
    for d in deps:
        if not d.is_file() or d.stat().st_mtime > obj_mtime:
            return True
    return False


def build_runtime(
    mode: str,
    jobs: int,
    force: bool = False,
    gen_dir: Path | None = None,
    romfs_config: Path | None = None,
    build_root: Path | None = None,
) -> Path:
    if mode not in ("headless", "vulkan"):
        raise ValueError(f"Unsupported runtime build mode: {mode!r}")

    t0 = time.monotonic()
    clang = TOOLS_DIR / "clang"
    if not clang.is_file():
        raise FileNotFoundError(f"Missing PS5 SDK clang: {clang}")
    kit_json_path = KIT_DIR / "kit.json"
    if not kit_json_path.is_file():
        raise FileNotFoundError(f"Missing PS5 SDK kit.json: {kit_json_path}")

    resolved_gen_dir: Path | None = None
    if gen_dir is not None:
        resolved_gen_dir = gen_dir.resolve()
        if not (resolved_gen_dir / "layout.h").is_file():
            raise FileNotFoundError(f"Missing layout.h in --gen-dir: {resolved_gen_dir}")

    resolved_romfs_dir: Path | None = None
    if romfs_config is not None:
        p = romfs_config.resolve()
        if p.is_dir():
            if not (p / "romfs_config.h").is_file():
                raise FileNotFoundError(f"Missing romfs_config.h in --romfs-config dir: {p}")
            resolved_romfs_dir = p
        elif p.is_file():
            resolved_romfs_dir = p.parent
        else:
            raise FileNotFoundError(f"Missing --romfs-config path: {p}")

    resolved_build_root = (build_root if build_root is not None else _default_build_root()).resolve()
    ar = resolve_ar()
    staged_headers = ensure_staged_headers(resolved_build_root / "ps5-headers")

    mode_dir = resolved_build_root / mode
    inc_dir = mode_dir / "include"
    obj_dir = mode_dir / "obj"
    headless_name = (
        RUNTIME_LIB_NAME.replace("_ps5.a", "_headless_ps5.a")
        if RUNTIME_LIB_NAME.endswith("_ps5.a")
        else f"lib{PORT_SLUG}rt_headless_ps5.a"
    )
    archive_path = resolved_build_root / (RUNTIME_LIB_NAME if mode == "vulkan" else headless_name)
    manifest_path = mode_dir / "runtime_manifest.json"

    obj_dir.mkdir(parents=True, exist_ok=True)
    generate_headless_headers(
        inc_dir,
        write_layout=(resolved_gen_dir is None),
        write_romfs=(resolved_romfs_dir is None),
    )
    translator_id = generate_eow_generated_headers(inc_dir)
    if mode == "vulkan":
        generate_menu_font_header(inc_dir)

    kit_data = json.loads(kit_json_path.read_text(encoding="utf-8"))
    place = lambda s: s.replace("{kit}", str(KIT_DIR))
    target_flags = [place(f) for f in kit_data["target_flags"]]

    extra_inc_flags: list[str] = []
    if resolved_gen_dir is not None:
        extra_inc_flags.append(f"-I{resolved_gen_dir}")
    if resolved_romfs_dir is not None and resolved_romfs_dir != resolved_gen_dir:
        extra_inc_flags.append(f"-I{resolved_romfs_dir}")

    common_flags = [
        *target_flags,
        *port_c_defines(),
        "-march=znver2",
        "-ffp-contract=off",
        "-O2",
        "-ffunction-sections",
        "-fdata-sections",
        "-fno-strict-aliasing",
        "-Wno-format",
        "-DEOW_RUNTIME=1",
        f'-DSHADER_TRANSLATOR_ID="{translator_id}"',
        "-DPORT_PS5=1",
        *(
            [
                "-DPORT_PS5_VULKAN=1",
                # Avoid symbol collision with Mesa RADV's internal vk_sync_finish() in libvulkan_radeon.ps5.a
                f"-Dvk_sync_finish={PORT_SLUG}_vk_sync_finish",
                # Disable ImGui POSIX fork()/execvp() shell opener (unavailable on PS5)
                "-DIMGUI_DISABLE_DEFAULT_SHELL_FUNCTIONS=1",
            ]
            if mode == "vulkan"
            else []
        ),
        "-isystem",
        str(staged_headers),
        "-isystem",
        str(staged_headers / "vma"),
        f"-I{inc_dir}",
        f"-I{PS5_DIR}",
        f"-I{PS5_INCLUDE_DIR}",
        f"-I{UPSTREAM_RUNTIME}",
        f"-I{UPSTREAM_RUNTIME / 'nvn'}",
        f"-I{UPSTREAM_RUNTIME / 'nvn' / 'vulkan'}",
        f"-I{UPSTREAM_ROOT / 'third_party' / 'smaa' / 'Textures'}",
        f"-I{UPSTREAM_RUNTIME / 'ui'}",
        *(
            [f"-I{UPSTREAM_ROOT / 'third_party' / 'imgui'}"]
            if mode == "vulkan"
            else []
        ),
        *extra_inc_flags,
    ]
    cpp_extra_flags = [
        "-std=c++20",
        f"-I{UPSTREAM_RUNTIME / 'third_party' / 'eglantine'}",
        "-fno-exceptions",
    ]

    sources, skipped = collect_sources(mode, build_root=resolved_build_root)
    tasks: list[tuple[Path, str, Path, Path, Path, list[str], str]] = []
    for src, label in sources:
        rel_no_ext = label.replace("/", "__")
        obj = obj_dir / f"{rel_no_ext}.o"
        dep = obj_dir / f"{rel_no_ext}.d"
        sig = obj_dir / f"{rel_no_ext}.sig"
        flags = list(common_flags)
        if src.name == "port_fast_mem_ps5.c":
            flags.extend(["-fno-builtin-memcmp", "-fno-builtin-bcmp"])
        if src.suffix == ".cpp":
            flags.extend(cpp_extra_flags)
        cmd = [str(clang), *flags, "-MD", "-MF", str(dep), "-c", str(src), "-o", str(obj)]
        cmd_sig = "\n".join(cmd)
        tasks.append((src, label, obj, dep, sig, cmd, cmd_sig))

    expected_artifacts = {p for _, _, obj, dep, sig, _, _ in tasks for p in (obj, dep, sig)}
    for stale in obj_dir.iterdir():
        if stale.is_file() and stale.suffix in (".o", ".d", ".sig") and stale not in expected_artifacts:
            stale.unlink(missing_ok=True)

    rebuilt = 0
    failures: list[dict[str, str]] = []

    def compile_one(item: tuple[Path, str, Path, Path, Path, list[str], str]) -> tuple[str, bool, str | None]:
        src, label, obj, dep, sig, cmd, cmd_sig = item
        if not force and not needs_rebuild(src, obj, dep, cmd_sig, sig):
            return label, False, None
        res = subprocess.run(cmd, capture_output=True, text=True, check=False)
        if res.returncode != 0:
            err = f"{res.stdout}\n{res.stderr}".strip()
            return label, True, err
        sig.write_text(cmd_sig, encoding="utf-8")
        return label, True, None

    with concurrent.futures.ThreadPoolExecutor(max_workers=jobs) as pool:
        for label, did_compile, err in pool.map(compile_one, tasks):
            if err is not None:
                failures.append({"file": label, "error": err})
                print(f"[FAIL] {label}:\n{err}", file=sys.stderr)
            elif did_compile:
                rebuilt += 1

    try:
        archive_label = str(archive_path.relative_to(PROJECT_ROOT))
    except ValueError:
        archive_label = str(archive_path)
    compiled_labels = [label for _, label, *_ in tasks]
    manifest = {
        "mode": mode,
        "archive": archive_label,
        "compiled": compiled_labels,
        "compiled_count": len(compiled_labels),
        "rebuilt_count": rebuilt,
        "skipped": skipped,
        "skipped_count": len(skipped),
        "failed": failures,
        "failed_count": len(failures),
    }
    manifest_path.parent.mkdir(parents=True, exist_ok=True)
    manifest_path.write_text(json.dumps(manifest, indent=2) + "\n", encoding="utf-8")

    if failures:
        raise SystemExit(f"Compilation failed for {len(failures)} file(s); see {manifest_path}")

    obj_paths = [str(obj) for _, _, obj, *_ in tasks]
    archive_path.unlink(missing_ok=True)
    ar_res = subprocess.run(
        [str(ar), "rcs", str(archive_path), *obj_paths],
        capture_output=True,
        text=True,
        check=False,
    )
    if ar_res.returncode != 0:
        raise SystemExit(f"{ar} failed (rc={ar_res.returncode}):\n{ar_res.stderr}")

    dt = time.monotonic() - t0
    size_mib = archive_path.stat().st_size / (1024 * 1024)
    print(
        f"[ok] {mode}: {len(tasks)} TUs ({rebuilt} compiled, {len(tasks) - rebuilt} cached), "
        f"{archive_label} ({size_mib:.2f} MiB) in {dt:.2f}s"
    )
    return archive_path


PS5_LOWLEVEL_WRAP_FLAGS: list[str] = [
    "--wrap=clock_gettime",
    "--wrap=linear_context_with_opts",
    "--wrap=ps5_heap_malloc",
    "--wrap=ps5_heap_calloc",
    "--wrap=ps5_heap_memalign",
    "--wrap=ps5_heap_realloc",
    "--wrap=ps5_heap_free",
    "--wrap=ps5_heap_usable_size",
    "--wrap=ps5_heap_owns",
]


def parse_args(argv: list[str] | None = None) -> argparse.Namespace:
    parser = argparse.ArgumentParser(description=f"Cross-compile PS5 {UPSTREAM_REPO_NAME} runtime archive.")
    parser.add_argument(
        "--mode",
        choices=("headless", "vulkan"),
        default="headless",
        help="Runtime build mode (default: headless).",
    )
    parser.add_argument(
        "--jobs",
        type=int,
        default=max(1, os.cpu_count() or 4),
        help="Parallel compile jobs (default: CPU count).",
    )
    parser.add_argument(
        "--force",
        action="store_true",
        help="Force recompiling all translation units.",
    )
    parser.add_argument(
        "--gen-dir",
        type=Path,
        default=None,
        help="Optional generated C directory containing real layout.h (and patches.h).",
    )
    parser.add_argument(
        "--romfs-config",
        type=Path,
        default=None,
        help="Optional path to real romfs_config.h (or directory containing it).",
    )
    parser.add_argument(
        "--build-root",
        type=Path,
        default=None,
        help="Optional writable build root directory.",
    )
    return parser.parse_args(argv)


def main(argv: list[str] | None = None) -> int:
    args = parse_args(argv)
    build_runtime(
        args.mode,
        jobs=args.jobs,
        force=args.force,
        gen_dir=args.gen_dir,
        romfs_config=args.romfs_config,
        build_root=args.build_root,
    )
    return 0


if __name__ == "__main__":
    sys.exit(main())
