// SPDX-License-Identifier: BSD-2-Clause-Patent
// Offline AIR -> A830 shader BO -> 64B descriptor -> Gen8 PM4 fixture.
#include "air_to_nir/air_to_nir_cabi.h"
#include "pm4_a830/pm4_a830.hpp"

#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <vector>

#define CHECK(condition) do { if (!(condition)) { \
    std::fprintf(stderr, "FAIL: %s at line %d\n", #condition, __LINE__); return 1; \
} } while (0)

static void section(std::vector<uint8_t> &rd, uint32_t type, const void *data, uint32_t bytes)
{
    const uint32_t header[2] = {type, bytes};
    const auto *h = reinterpret_cast<const uint8_t *>(header);
    const auto *p = static_cast<const uint8_t *>(data);
    rd.insert(rd.end(), h, h + sizeof(header));
    rd.insert(rd.end(), p, p + bytes);
}

static void buffer(std::vector<uint8_t> &rd, uint64_t va, const void *data, uint32_t bytes)
{
    const uint32_t aligned = (bytes + 4095u) & ~4095u;
    const uint32_t address[3] = {static_cast<uint32_t>(va), aligned, static_cast<uint32_t>(va >> 32)};
    std::vector<uint8_t> contents(aligned);
    std::memcpy(contents.data(), data, bytes);
    section(rd, 3, address, sizeof(address)); // RD_GPUADDR
    section(rd, 12, contents.data(), aligned); // RD_BUFFER_CONTENTS
}

static bool save(const std::filesystem::path &path, const void *data, size_t bytes)
{
    std::ofstream stream(path, std::ios::binary);
    stream.write(static_cast<const char *>(data), static_cast<std::streamsize>(bytes));
    return static_cast<bool>(stream);
}

int main(int argc, char **argv)
{
    CHECK(argc == 3);
    std::ifstream input(argv[1], std::ios::binary);
    const std::vector<uint8_t> metallib((std::istreambuf_iterator<char>(input)), {});
    CHECK(!metallib.empty());
    const std::filesystem::path out = argv[2];
    NmAirCompiler *compiler = nullptr;
    CHECK(nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &compiler) == NM_AIR_OK);
    NmAirCompileRequest request{};
    request.metallib_bytes = metallib.data();
    request.metallib_size = metallib.size();
    request.function_name = "ace6_write_constant";
    request.flags = NM_AIR_FLAG_BINDLESS | NM_AIR_FLAG_CAPTURE_DISASM |
                    NM_AIR_FLAG_CAPTURE_NIR | NM_AIR_FLAG_VERIFY_MTLB_SHA;
    request.local_size_override[0] = 1;
    request.local_size_override[1] = 1;
    request.local_size_override[2] = 1;
    NmAirCompiledShader shader{};
    const NmAirStatus status = nm_air_compile(compiler, &request, &shader);
    if (status != NM_AIR_OK)
        std::fprintf(stderr, "AIR status=%d detail=%s\n", status, shader.error_detail_utf8);
    CHECK(status == NM_AIR_OK);
    const auto &r = shader.reflection;
    CHECK(r.chip_id == 0x44050000u && r.stage == NM_AIR_STAGE_COMPUTE);
    CHECK(r.binding_count == 1 && r.bindings[0].kind == NM_AIR_BIND_BUFFER_DEVICE);
    CHECK(r.bindings[0].metal_index == 0 && r.bindings[0].desc_set == 0 && r.bindings[0].desc_slot == 0);
    CHECK(r.pvtmem_size_bytes == 0 && r.shared_size_bytes == 0);
    CHECK(r.cs_wgsize_constid == 0xfcu && r.cs_num_workgroups_constid == 0xfcu);
    CHECK((r.flags & NM_AIR_REFL_DOUBLE_THREADSIZE) == 0);
    CHECK(r.constant_data_offset + r.constant_data_size <= shader.ir3_byte_count);

    constexpr uint64_t shader_va = 0x20000000ull;
    constexpr uint64_t table_va = 0x20100000ull;
    constexpr uint64_t output_va = 0x20200000ull;
    constexpr uint64_t ib_va = 0x20300000ull;
    std::vector<uint32_t> descriptors(NM_A830_BINDLESS_TABLE_BYTES / 4);
    CHECK(nm_a830_pack_buffer_descriptor(output_va, 4096, descriptors.data()) == NM_EMIT_OK);
    nm::pm4_a830::A830ComputePipelineDesc pipeline{};
    pipeline.shader_va = shader_va;
    pipeline.instrlen_blocks = r.instrlen_blocks;
    pipeline.constlen_vec4s = r.constlen_vec4s;
    pipeline.full_regs = r.full_reg_footprint;
    pipeline.half_regs = r.half_reg_footprint;
    pipeline.branchstack = r.branchstack;
    pipeline.early_preamble = (r.flags & NM_AIR_REFL_EARLY_PREAMBLE) != 0;
    pipeline.local_id_regid = r.cs_local_id_regid;
    pipeline.wgid_constid = r.cs_wgid_constid;
    nm::pm4_a830::A830IbBuilder ib;
    CHECK(ib.emit_ib1_preamble() == NM_EMIT_OK);
    CHECK(ib.emit_compute_pipeline(pipeline) == NM_EMIT_OK);
    CHECK(ib.emit_compute_bindless_base(0, table_va) == NM_EMIT_OK);
    CHECK(ib.emit_compute_dispatch(1, 1, 1, 1, 1, 1) == NM_EMIT_OK);
    CHECK(ib.emit_barrier(true, true, false) == NM_EMIT_OK);

    const std::vector<uint8_t> before(4096);
    const uint32_t expected = 0x1234abcdu;
    const uint64_t chip = 0x44050000ull;
    const char tag[] = "Ace6-AIR-A830-PM4-offline";
    std::vector<uint8_t> rd;
    section(rd, 14, &chip, sizeof(chip)); // RD_CHIP_ID
    section(rd, 2, tag, sizeof(tag)); // RD_CMD
    buffer(rd, shader_va, shader.ir3_bytes, static_cast<uint32_t>(shader.ir3_byte_count));
    buffer(rd, table_va, descriptors.data(), NM_A830_BINDLESS_TABLE_BYTES);
    buffer(rd, output_va, before.data(), static_cast<uint32_t>(before.size()));
    buffer(rd, ib_va, ib.words().data(), ib.word_count() * 4);
    const uint32_t command[3] = {static_cast<uint32_t>(ib_va), ib.word_count(), 0};
    section(rd, 6, command, sizeof(command)); // RD_CMDSTREAM_ADDR

    CHECK(save(out / "connected.rd", rd.data(), rd.size()));
    CHECK(save(out / "shader.a830.full.bin", shader.ir3_bytes, shader.ir3_byte_count));
    CHECK(save(out / "shader.a830.ir3.bin", shader.ir3_bytes, r.sizedwords * 4u));
    CHECK(save(out / "descriptors.bin", descriptors.data(), NM_A830_BINDLESS_TABLE_BYTES));
    CHECK(save(out / "output-before.bin", before.data(), before.size()));
    CHECK(save(out / "expected.bin", &expected, sizeof(expected)));
    CHECK(save(out / "ib.bin", ib.words().data(), ib.word_count() * 4));
    CHECK(save(out / "shader.nir.txt", shader.nir_utf8, shader.nir_bytes));
    CHECK(save(out / "shader.ir3.txt", shader.disasm_utf8, shader.disasm_bytes));
    std::ofstream layout(out / "layout.json");
    layout << "{\n  \"gpu_chip_id\": \"0x44050000\",\n"
           << "  \"shader_va\": " << shader_va << ",\n  \"descriptor_va\": " << table_va
           << ",\n  \"output_va\": " << output_va << ",\n  \"ib_va\": " << ib_va
           << ",\n  \"ib_dwords\": " << ib.word_count()
           << ",\n  \"shader_bytes\": " << shader.ir3_byte_count
           << ",\n  \"constant_data_offset\": " << r.constant_data_offset
           << ",\n  \"constant_data_size\": " << r.constant_data_size
           << ",\n  \"expected_output_u32\": 305441741,\n  \"device_execution\": \"not-run\"\n}\n";
    CHECK(static_cast<bool>(layout));
    std::printf("PASS connected AIR -> A830 IR3 (%zu B) -> descriptor -> PM4 (%u dwords); GPU not run\n",
                shader.ir3_byte_count, ib.word_count());
    nm_air_shader_free(&shader);
    nm_air_compiler_destroy(compiler);
    return 0;
}
