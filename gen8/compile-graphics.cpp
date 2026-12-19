// SPDX-License-Identifier: BSD-2-Clause-Patent
// Compile the same unmodified metallib used by the device client.
#include "air_to_nir/air_to_nir_cabi.h"
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <vector>

struct Stage {
    const char *entry;
    const char *label;
    uint32_t kind, index, set;
};

int main(int argc, char **argv) {
    if (argc != 3) return 2;
    std::ifstream stream(argv[1], std::ios::binary);
    const std::vector<uint8_t> bytes(std::istreambuf_iterator<char>{stream}, {});
    const std::filesystem::path out(argv[2]);
    NmAirCompiler *compiler = nullptr;
    if (nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &compiler) != NM_AIR_OK) return 1;
    std::printf("%s\n", nm_air_compiler_revision());
    const Stage stages[] = {
        {"ssbo_optional_vertex", "vertex", NM_AIR_STAGE_VERTEX, 3, 0},
        {"ssbo_optional_fragment", "fragment", NM_AIR_STAGE_FRAGMENT, 5, 1},
    };
    bool valid = true;
    for (auto &stage : stages) {
        NmAirCompileRequest r{};
        r.metallib_bytes = bytes.data();
        r.metallib_size = bytes.size();
        r.function_name = stage.entry;
        r.flags = NM_AIR_FLAG_BINDLESS | NM_AIR_FLAG_CAPTURE_DISASM | NM_AIR_FLAG_CAPTURE_NIR |
                  NM_AIR_FLAG_VERIFY_MTLB_SHA | NM_AIR_FLAG_FS_DESC_SET_1;
        NmAirCompiledShader shader{};
        NmAirStatus status = nm_air_compile(compiler, &r, &shader);
        const auto &meta = shader.reflection;
        std::printf("%s status=%d detail=%s bytes=%zu bindings=%u\n", stage.entry, status,
                    shader.error_detail_utf8 ? shader.error_detail_utf8 : "",
                    shader.ir3_byte_count, meta.binding_count);
        if (status == NM_AIR_OK) {
            const auto prefix = out / stage.label;
            std::ofstream(prefix.string() + ".ir3.bin", std::ios::binary)
                .write(reinterpret_cast<const char *>(shader.ir3_bytes), shader.ir3_byte_count);
            std::ofstream(prefix.string() + ".nir.txt").write(shader.nir_utf8, shader.nir_bytes);
            bool bound = false;
            for (uint32_t i = 0; i < meta.binding_count; ++i) {
                const auto &b = meta.bindings[i];
                std::printf("kind=%u index=%u set=%u slot=%u access=%u\n",
                            b.kind, b.metal_index, b.desc_set, b.desc_slot, b.access);
                bound |= b.kind == NM_AIR_BIND_BUFFER_DEVICE && b.metal_index == stage.index &&
                         b.desc_set == stage.set;
            }
            valid &= bound && meta.stage == stage.kind && meta.chip_id == 0x44050000u &&
                     shader.ir3_byte_count != 0 && shader.nir_bytes != 0;
        } else valid = false;
        nm_air_shader_free(&shader);
    }
    nm_air_compiler_destroy(compiler);
    return valid ? 0 : 1;
}
