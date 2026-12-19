// SPDX-License-Identifier: BSD-2-Clause-Patent
// Real AIR -> NIR -> A830 IR3 pair export. No PM4 or device execution here.
#include "air_to_nir/air_cache_cabi.h"

#include <cstdio>
#include <fstream>
#include <iomanip>
#include <iterator>
#include <string>
#include <vector>

#define CHECK(expr) do { if (!(expr)) { \
    std::fprintf(stderr, "FAIL: %s at line %d\n", #expr, __LINE__); return 1; \
} } while (0)

static_assert(NM_AIR_CABI_VERSION == 3 && NM_AIR_CACHE_FORMAT_VERSION == 3);

static bool save(const std::string &path, const void *data, size_t bytes)
{
    std::ofstream out(path, std::ios::binary);
    if (bytes) out.write(static_cast<const char *>(data), static_cast<std::streamsize>(bytes));
    return static_cast<bool>(out);
}

static void quoted(std::ostream &out, const char *text)
{
    out << '"';
    for (const auto *p = reinterpret_cast<const unsigned char *>(text); *p; ++p) {
        if (*p == '"' || *p == '\\') out << '\\' << static_cast<char>(*p);
        else if (*p < 32) out << "\\u00" << std::hex << std::setw(2)
                             << std::setfill('0') << static_cast<unsigned>(*p) << std::dec;
        else out << static_cast<char>(*p);
    }
    out << '"';
}

template <typename T>
static void array(std::ostream &out, const T *data, size_t count)
{
    out << '[';
    for (size_t i = 0; i < count; ++i) out << (i ? "," : "") << +data[i];
    out << ']';
}

static void io_slots(std::ostream &out, const NmAirIoSlot *slots, uint32_t count)
{
    out << '[';
    for (uint32_t i = 0; i < count; ++i) {
        const auto &r = slots[i];
        out << (i ? ",{" : "{");
#define FIELD(f) out << "\"" #f "\":" << +r.f << ','
        FIELD(location); FIELD(slot); FIELD(regid); FIELD(inloc); FIELD(compmask);
        FIELD(half); FIELD(sysval); FIELD(interp_mode); FIELD(bary); FIELD(flat);
        FIELD(aliased_components);
#undef FIELD
        out << "\"name\":"; quoted(out, r.name); out << '}';
    }
    out << ']';
}

static bool reflection(const std::string &path, const NmAirReflection &r)
{
    // Export the sampled texture, sampler and tint buffer bindings.
    // The native .nmir3 cache also retains the complete original C ABI reflection.
    std::ofstream out(path);
    out << "{\n";
#define FIELD(f) out << "  \"" #f "\": " << +r.f << ",\n"
#define ARRAY(f) out << "  \"" #f "\": "; array(out, r.f, sizeof(r.f) / sizeof(r.f[0])); out << ",\n"
    FIELD(chip_id); FIELD(stage); FIELD(sizedwords); FIELD(binary_bytes);
    FIELD(constlen_vec4s); FIELD(instrlen_blocks); FIELD(max_full_reg); FIELD(max_half_reg);
    FIELD(full_reg_footprint); FIELD(half_reg_footprint); FIELD(branchstack);
    FIELD(shared_size_bytes); FIELD(pvtmem_size_bytes); FIELD(subgroup_size);
    ARRAY(local_size); FIELD(flags); ARRAY(binary_sha256);
    FIELD(total_in); FIELD(sysval_in); FIELD(varying_in); FIELD(attr_in);
    FIELD(num_uavs); FIELD(num_samp); FIELD(fb_fetch_mask);
    FIELD(consts_ubo_idx); FIELD(constant_data_offset); FIELD(constant_data_size);
    FIELD(cs_local_id_regid); FIELD(cs_wgid_constid);
    FIELD(cs_wgsize_constid); FIELD(cs_num_workgroups_constid);
    FIELD(vs_vertex_id_regid); FIELD(vs_instance_id_regid); FIELD(vs_pos_regid);
    FIELD(vs_psize_regid); FIELD(vs_layer_regid); FIELD(vs_viewport_regid);
    FIELD(fs_sysval_regs_count); FIELD(fs_fragcoord_compmask);
    FIELD(fs_face_regid); FIELD(fs_sample_id_regid); FIELD(fs_sample_mask_in_regid);
    FIELD(fs_coord_xy_regid); FIELD(fs_coord_zw_regid); ARRAY(fs_ij_regid);
    FIELD(fs_depth_regid); FIELD(fs_smask_out_regid); FIELD(fs_stencilref_regid);
    ARRAY(fs_mrt_regid); FIELD(fs_mrt_half_mask); FIELD(fs_mrt_written_mask);
    ARRAY(fs_varmask); FIELD(fs_primid_loc); FIELD(fs_viewid_loc);
    FIELD(num_sampler_prefetch); FIELD(prefetch_bary_type); FIELD(prefetch_end_of_quad);
    out << "  \"sampler_prefetch\": [";
    for (uint32_t i = 0; i < NM_AIR_MAX_SAMPLER_PREFETCH; ++i) {
        const auto &p = r.sampler_prefetch[i];
        out << (i ? ",{" : "{");
#define PREFETCH(f) out << "\"" #f "\":" << +p.f << ','
        PREFETCH(src); PREFETCH(bindless); PREFETCH(samp_id); PREFETCH(tex_id);
        PREFETCH(samp_bindless_id); PREFETCH(tex_bindless_id); PREFETCH(dst);
        PREFETCH(wrmask); PREFETCH(half_precision);
#undef PREFETCH
        out << "\"tex_opc\":" << +p.tex_opc << '}';
    }
    out << "],\n";
    FIELD(binding_count); out << "  \"bindings\": [";
    for (uint32_t i = 0; i < r.binding_count; ++i) {
        const auto &b = r.bindings[i];
        out << (i ? ",{" : "{");
#define BIND(f) out << "\"" #f "\":" << b.f << ','
        BIND(kind); BIND(metal_index); BIND(desc_set); BIND(desc_slot); BIND(access);
        BIND(address_space); BIND(tex_dim); BIND(tex_array); BIND(type_size); BIND(buffer_size);
#undef BIND
        out << "\"name\":"; quoted(out, b.name); out << '}';
    }
    out << "],\n";
    FIELD(input_count); out << "  \"inputs\": "; io_slots(out, r.inputs, r.input_count); out << ",\n";
    FIELD(output_count); out << "  \"outputs\": "; io_slots(out, r.outputs, r.output_count); out << ",\n";
    FIELD(func_constant_count); out << "  \"func_constants\": [],\n";
    FIELD(ubo_range_count); out << "  \"ubo_ranges\": [";
    for (uint32_t i = 0; i < r.ubo_range_count; ++i) {
        const auto &range = r.ubo_ranges[i];
        out << (i ? ",{" : "{");
#define RANGE(f) out << "\"" #f "\":" << range.f << ','
        RANGE(binding); RANGE(desc_set); RANGE(bindless); RANGE(start_bytes); RANGE(end_bytes);
#undef RANGE
        out << "\"dst_offset_bytes\":" << range.dst_offset_bytes << '}';
    }
    out << "],\n";
    FIELD(inline_sampler_count); out << "  \"inline_samplers\": [],\n";
    FIELD(imm_word_count); FIELD(imm_const_offset_vec4);
    FIELD(vs_driver_param_offset_vec4); FIELD(vs_driver_param_dwords);
    FIELD(vs_clip_dist0_regid); FIELD(vs_clip_dist1_regid); FIELD(vs_clip_mask);
    out << "  \"imm_words\": "; array(out, r.imm_words, r.imm_word_count); out << "\n}\n";
#undef ARRAY
#undef FIELD
    return static_cast<bool>(out);
}

static bool linkage(const std::string &path, const NmAirVsFsLinkage &r)
{
    std::ofstream out(path);
    out << "{\n";
#define FIELD(f) out << "  \"" #f "\": " << r.f << ",\n"
#define ARRAY(f) out << "  \"" #f "\": "; array(out, r.f, sizeof(r.f) / sizeof(r.f[0])); out << ",\n"
    FIELD(stride_in_vpc); FIELD(num_nonpos_var); FIELD(pos_loc); FIELD(psize_loc);
    FIELD(layer_loc); FIELD(viewport_loc); FIELD(primid_loc); FIELD(viewid_loc);
    FIELD(vs_out_count); FIELD(sp_out_reg_count); FIELD(sp_vpc_dst_count);
    ARRAY(vs_out_reg); ARRAY(vs_vpc_dst); ARRAY(vpc_interp_mode); ARRAY(vpc_ps_repl_mode);
    ARRAY(varmask); FIELD(clip_mask); FIELD(clip_dist_03_loc);
    out << "  \"clip_dist_47_loc\": " << r.clip_dist_47_loc << "\n}\n";
#undef ARRAY
#undef FIELD
    return static_cast<bool>(out);
}

int main(int argc, char **argv)
{
    if (argc != 3) {
        std::fprintf(stderr, "Usage: %s ui-texture.metallib output-directory\n", argv[0]);
        return 2;
    }
    std::ifstream input(argv[1], std::ios::binary);
    const std::vector<uint8_t> metallib((std::istreambuf_iterator<char>(input)), {});
    CHECK(!metallib.empty());
    const std::string out = argv[2];
    NmAirCompiler *compiler = nullptr;
    CHECK(nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &compiler) == NM_AIR_OK);
    CHECK(nm_air_compiler_has_mesa_backend(compiler) == 1);

    const char *functions[] = {"ace6_ui_texture_vertex", "ace6_ui_texture_fragment"};
    const char *stages[] = {"vs", "fs"};
    NmAirCompiledShader shaders[2]{};
    NmAirCacheKey keys[2]{};
    constexpr uint32_t compile_flags = NM_AIR_FLAG_ALLOW_FP16 | NM_AIR_FLAG_BINDLESS | NM_AIR_FLAG_VERIFY_MTLB_SHA |
                                      NM_AIR_FLAG_CAPTURE_NIR | NM_AIR_FLAG_CAPTURE_DISASM;
    for (uint32_t i = 0; i < 2; ++i) {
        NmAirCompileRequest request{};
        request.metallib_bytes = metallib.data();
        request.metallib_size = metallib.size();
        request.function_name = functions[i];
        request.flags = compile_flags | (i == 1u ? NM_AIR_FLAG_FS_DESC_SET_1 : 0u);
        auto &shader = shaders[i];
        const NmAirStatus status = nm_air_compile(compiler, &request, &shader);
        if (status != NM_AIR_OK) std::fprintf(stderr, "%s status=%d detail=%s\n",
            functions[i], status, shader.error_detail_utf8 ? shader.error_detail_utf8 : "");
        CHECK(status == NM_AIR_OK);
        const auto &r = shader.reflection;
        CHECK(r.chip_id == NM_AIR_CHIP_ADRENO_830 && r.stage == i);
        CHECK(r.binary_bytes == shader.ir3_byte_count && r.sizedwords * 4u <= shader.ir3_byte_count);
        CHECK(r.constant_data_offset + r.constant_data_size <= shader.ir3_byte_count);
        CHECK(r.func_constant_count == 0 && r.inline_sampler_count == 0);
        CHECK(r.pvtmem_size_bytes == 0 && r.shared_size_bytes == 0);
        CHECK(r.num_uavs == 0 && r.num_sampler_prefetch <= NM_AIR_MAX_SAMPLER_PREFETCH && r.fb_fetch_mask == 0);
        CHECK(r.constlen_vec4s <= 512 && r.instrlen_blocks <= 127);
        CHECK((r.flags & NM_AIR_REFL_PREAMBLE_CONSTS) != 0);
        CHECK((r.flags & NM_AIR_REFL_DOUBLE_THREADSIZE) == 0);
        const std::string stem = out + '/' + stages[i];
        CHECK(save(stem + ".a830.full.bin", shader.ir3_bytes, shader.ir3_byte_count));
        CHECK(save(stem + ".a830.ir3.bin", shader.ir3_bytes, r.sizedwords * 4u));
        CHECK(save(stem + ".nir.txt", shader.nir_utf8, shader.nir_bytes));
        CHECK(save(stem + ".ir3.txt", shader.disasm_utf8, shader.disasm_bytes));
        CHECK(reflection(stem + ".reflection.json", r));
        CHECK(nm_air_cache_compute_key(NM_AIR_CHIP_ADRENO_830, &request, &keys[i]) == NM_AIR_OK);
        CHECK(nm_air_cache_store((out + "/cache").c_str(), &keys[i], &shader) == NM_AIR_CACHE_STORED);
    }

    const auto &vs = shaders[0].reflection;
    const auto &fs = shaders[1].reflection;
    NmAirVsFsLinkage link{};
    CHECK(nm_air_link_vs_fs(&vs, &fs, &link) == NM_AIR_OK);
    CHECK(linkage(out + "/linkage.json", link));
    CHECK(save(out + "/linkage.bin", &link, sizeof(link)));
    std::printf("FS evidence: total_in=%u sysval_in=%u varying_in=%u input_count=%u hw_sysval_regs=%u mrt0=%u\n",
        fs.total_in, fs.sysval_in, fs.varying_in, fs.input_count, fs.fs_sysval_regs_count, fs.fs_mrt_regid[0]);
    for (uint32_t i = 0; i < fs.output_count; ++i) std::printf(
        "FS output[%u]: location=%u regid=%u compmask=%u half=%u aliased_components=%u\n",
        i, fs.outputs[i].location, fs.outputs[i].regid, fs.outputs[i].compmask,
        fs.outputs[i].half, fs.outputs[i].aliased_components);
    std::printf("Link evidence: out=%u stride=%u pos_loc=%u num_nonpos_var=%u\n",
        link.vs_out_count, link.stride_in_vpc, link.pos_loc, link.num_nonpos_var);
    std::fflush(stdout);
    CHECK(vs.attr_in == 0 && vs.vs_vertex_id_regid != NM_AIR_INVALID_REGID);
    CHECK(vs.vs_instance_id_regid == NM_AIR_INVALID_REGID && vs.vs_driver_param_dwords <= 4);
    CHECK(vs.vs_pos_regid != NM_AIR_INVALID_REGID && vs.vs_clip_mask == 0);
    CHECK(vs.binding_count == 0 && vs.num_samp == 0);
    CHECK(fs.total_in > 0 && fs.varying_in > 0 && fs.fs_fragcoord_compmask == 0);
    uint32_t varying_count = 0;
    for (uint32_t i = 0; i < fs.input_count; ++i) {
        const auto &in = fs.inputs[i];
        if (in.bary && in.inloc < fs.total_in) {
            CHECK(!in.sysval && !in.flat && in.compmask == 3u);
            ++varying_count;
        }
    }
    CHECK(varying_count == 1 && fs.binding_count == 3);
    uint32_t texture_count = 0, sampler_count = 0, tint_count = 0;
    for (uint32_t i = 0; i < fs.binding_count; ++i) {
        const auto &b = fs.bindings[i];
        CHECK(b.metal_index == 0 && b.desc_set == 1);
        if (b.kind == NM_AIR_BIND_TEXTURE) {
            CHECK(b.desc_slot == 32 && b.tex_dim == 2 && b.tex_array == 0);
            ++texture_count;
        } else if (b.kind == NM_AIR_BIND_SAMPLER) {
            CHECK(b.desc_slot == 160);
            ++sampler_count;
        } else if (b.kind == NM_AIR_BIND_BUFFER_CONSTANT) {
            CHECK(b.desc_slot == 0);
            ++tint_count;
        } else CHECK(false);
    }
    CHECK(texture_count == 1 && sampler_count == 1 && tint_count == 1);
    CHECK(fs.fs_mrt_written_mask == 1 && fs.output_count == 1);
    const auto &color = fs.outputs[0];
    CHECK(color.location == 0 && color.compmask == 15u);
    CHECK((fs.flags & (NM_AIR_REFL_WRITES_DEPTH | NM_AIR_REFL_WRITES_SMASK |
        NM_AIR_REFL_USES_DISCARD | NM_AIR_REFL_DUAL_SRC_BLEND)) == 0);
    CHECK(link.num_nonpos_var == fs.total_in && link.vs_out_count == 2);
    CHECK(link.pos_loc < link.stride_in_vpc && link.clip_mask == 0);
    std::ofstream pair(out + "/pair.json");
    pair << "{\n  \"gpu_chip_id\": " << NM_AIR_CHIP_ADRENO_830 << ",\n  \"air_cabi_version\": " << NM_AIR_CABI_VERSION
         << ",\n  \"cache_format_version\": " << NM_AIR_CACHE_FORMAT_VERSION
         << ",\n  \"compiler_revision\": ";
    quoted(pair, nm_air_compiler_revision());
    pair << ",\n  \"compile_flags\": " << compile_flags
         << ",\n  \"vs_function\": \"" << functions[0] << "\",\n  \"fs_function\": \"" << functions[1]
         << "\",\n  \"vs_cache_key\": \"" << keys[0].hex << "\",\n  \"fs_cache_key\": \"" << keys[1].hex
         << "\",\n  \"linkage_cabi_bytes\": " << sizeof(link)
         << ",\n  \"mrt0_alias_mask\": " << +color.aliased_components
         << ",\n  \"fragment_compile_flags\": " << (compile_flags | NM_AIR_FLAG_FS_DESC_SET_1) << ",\n"
         << "  \"device_execution\": \"not-run\"\n}\n";
    CHECK(static_cast<bool>(pair));
    for (auto &shader : shaders) nm_air_shader_free(&shader);
    nm_air_compiler_destroy(compiler);
    std::printf("PASS real A830 VS + FS compile, full reflection export and nm_air_link_vs_fs; GPU not run\n");
    return 0;
}
