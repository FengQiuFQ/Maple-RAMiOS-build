// SPDX-License-Identifier: MIT
// One new lowering boundary through the same compiler used by compile-graphics.
static bool sampler_word_probe(NmAirCompiler *compiler, const std::filesystem::path &out) {
    std::ifstream stream(out / "sampler-word.bc", std::ios::binary);
    const std::vector<uint8_t> bytes(std::istreambuf_iterator<char>{stream}, {});
    bool valid = true;
    for (const char *entry : {"sampler_raw", "sampler_listed", "sampler_mixed"}) {
        NmAirCompileRequest request{};
        request.bitcode_bytes = bytes.data();
        request.bitcode_size = bytes.size();
        request.function_name = entry;
        request.flags = NM_AIR_FLAG_BINDLESS | NM_AIR_FLAG_FS_DESC_SET_1 |
                        NM_AIR_FLAG_CAPTURE_NIR | NM_AIR_FLAG_CAPTURE_DISASM;
        NmAirCompiledShader shader{};
        const NmAirStatus status = nm_air_compile(compiler, &request, &shader);
        const auto &meta = shader.reflection;
        std::printf("%s status=%d bytes=%zu samplers=%u detail=%s\n", entry, status,
                    shader.ir3_byte_count, meta.inline_sampler_count,
                    shader.error_detail_utf8 ? shader.error_detail_utf8 : "");
        bool same = status == NM_AIR_OK && shader.ir3_byte_count != 0 &&
                    meta.chip_id == NM_AIR_CHIP_ADRENO_830 &&
                    meta.stage == NM_AIR_STAGE_FRAGMENT && meta.inline_sampler_count == 1;
        if (same) {
            const auto &sampler = meta.inline_samplers[0];
            std::printf("%s set=%u slot=%u raw=%016llx/%016llx address=%u/%u/%u filter=%u/%u/%u\n",
                        entry, sampler.desc_set, sampler.desc_slot,
                        (unsigned long long)sampler.raw_state[0],
                        (unsigned long long)sampler.raw_state[1],
                        sampler.address_s, sampler.address_t, sampler.address_r,
                        sampler.mag_filter, sampler.min_filter, sampler.mip_filter);
            same = sampler.desc_set == 1 && sampler.desc_slot == 176 &&
                   sampler.raw_state[0] == 0xac9 && sampler.raw_state[1] == 0 &&
                   sampler.address_s == 1 && sampler.address_t == 1 && sampler.address_r == 3 &&
                   sampler.mag_filter == 1 && sampler.min_filter == 1 && sampler.mip_filter == 0;
            const auto prefix = out / entry;
            std::ofstream(prefix.string() + ".ir3.bin", std::ios::binary)
                .write(reinterpret_cast<const char *>(shader.ir3_bytes), shader.ir3_byte_count);
            std::ofstream(prefix.string() + ".nir.txt").write(shader.nir_utf8, shader.nir_bytes);
        }
        valid &= same;
        nm_air_shader_free(&shader);
    }
    return valid;
}
