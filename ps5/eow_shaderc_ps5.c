/*
 * eow-ps5-recomp — PS5 shaderc shim for runtime/nvn/vulkan/shaders.c.
 * Pre-translated SPIR-V is served from disk/pack cache; uncached runtime GLSL
 * compilation reports cleanly without pulling libshaderc_combined into eboot.bin.
 *
 * SPDX-License-Identifier: GPL-3.0-or-later
 */
#include <stdlib.h>
#include <string.h>

#include <shaderc/shaderc.h>

struct shaderc_compiler {
    int dummy;
};

struct shaderc_compile_options {
    uint32_t env_version;
    shaderc_optimization_level opt_level;
};

struct shaderc_compilation_result {
    shaderc_compilation_status status;
    const char *error_msg;
};

shaderc_compiler_t shaderc_compiler_initialize(void) {
    return (shaderc_compiler_t)calloc(1, sizeof(struct shaderc_compiler));
}

void shaderc_compiler_release(shaderc_compiler_t compiler) {
    free(compiler);
}

shaderc_compile_options_t shaderc_compile_options_initialize(void) {
    return (shaderc_compile_options_t)calloc(1, sizeof(struct shaderc_compile_options));
}

void shaderc_compile_options_release(shaderc_compile_options_t options) {
    free(options);
}

void shaderc_compile_options_set_target_env(
    shaderc_compile_options_t options,
    shaderc_target_env target,
    uint32_t version) {
    (void)target;
    if (options) options->env_version = version;
}

void shaderc_compile_options_set_optimization_level(
    shaderc_compile_options_t options,
    shaderc_optimization_level level) {
    if (options) options->opt_level = level;
}

shaderc_compilation_result_t shaderc_compile_into_spv(
    const shaderc_compiler_t compiler,
    const char *source_text,
    size_t source_text_size,
    shaderc_shader_kind shader_kind,
    const char *input_file_name,
    const char *entry_point_name,
    const shaderc_compile_options_t additional_options) {
    (void)compiler;
    (void)source_text;
    (void)source_text_size;
    (void)shader_kind;
    (void)input_file_name;
    (void)entry_point_name;
    (void)additional_options;
    shaderc_compilation_result_t res =
        (shaderc_compilation_result_t)calloc(1, sizeof(struct shaderc_compilation_result));
    if (res) {
        res->status = shaderc_compilation_status_compilation_error;
        res->error_msg = "PS5 offline shader mode: SPIR-V not found in pre-translated cache";
    }
    return res;
}

void shaderc_result_release(shaderc_compilation_result_t result) {
    free(result);
}

shaderc_compilation_status shaderc_result_get_compilation_status(
    const shaderc_compilation_result_t result) {
    return result ? result->status : shaderc_compilation_status_internal_error;
}

size_t shaderc_result_get_length(const shaderc_compilation_result_t result) {
    (void)result;
    return 0;
}

const char *shaderc_result_get_bytes(const shaderc_compilation_result_t result) {
    (void)result;
    return NULL;
}

const char *shaderc_result_get_error_message(const shaderc_compilation_result_t result) {
    return (result && result->error_msg) ? result->error_msg : "unknown shaderc error";
}
