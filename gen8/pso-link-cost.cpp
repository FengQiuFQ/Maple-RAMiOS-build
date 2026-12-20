// SPDX-License-Identifier: MIT
// Host-only costs and cross-process restoration of actual compiled VS/FS metadata.
#include "air_to_nir/air_to_nir_cabi.h"
#include "air_to_nir/air_cache_cabi.h"
#include <algorithm>
#include <chrono>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <memory>
#include <stdexcept>
#include <string>
#include <vector>

using Clock = std::chrono::steady_clock;
static double elapsed(Clock::time_point start) {
    return std::chrono::duration<double, std::nano>(Clock::now() - start).count();
}
static void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}
static std::vector<uint8_t> read(const std::filesystem::path &path) {
    std::ifstream file(path, std::ios::binary);
    require(file.is_open(), "open input");
    std::vector<uint8_t> bytes(std::istreambuf_iterator<char>{file}, {});
    require(!file.bad(), "read input");
    return bytes;
}
static void write(const std::filesystem::path &path, const void *bytes, size_t size) {
    std::ofstream file(path, std::ios::binary);
    file.write(static_cast<const char *>(bytes), size);
    file.close();
    require(bool(file), "write output");
}
struct Shader {
    NmAirCompiledShader data{};
    ~Shader() { nm_air_shader_free(&data); }
};

static void measure_link(const char *phase, const NmAirReflection &vs,
                         const NmAirReflection &fs, const NmAirVsFsLinkage &expected) {
    constexpr unsigned batches = 16, count = 10000;
    double samples[batches];
    uint64_t checksum = 0;
    NmAirVsFsLinkage link{};
    for (unsigned batch = 0; batch < batches; ++batch) {
        const auto start = Clock::now();
        for (unsigned i = 0; i < count; ++i) {
            require(nm_air_link_vs_fs(&vs, &fs, &link) == NM_AIR_OK, "link status");
            checksum += link.stride_in_vpc + link.vs_out_count + link.varmask[0];
        }
        samples[batch] = elapsed(start) / count;
        require(std::memcmp(&link, &expected, sizeof(link)) == 0, "link output changed");
    }
    std::sort(samples, samples + batches);
    std::printf("{\"kind\":\"link-cost\",\"phase\":\"%s\",\"calls\":%u,"
        "\"median_ns\":%.3f,\"p95_batch_mean_ns\":%.3f,\"checksum\":%llu,"
        "\"record_bytes\":%zu,\"gpu_execution\":\"not-run\"}\n",
        phase, batches * count, (samples[7] + samples[8]) * 0.5, samples[15],
        static_cast<unsigned long long>(checksum), sizeof(link));
}

int main(int argc, char **argv) {
    try {
        require(argc == 4, "usage: pso-link-cost produce|restore input.metallib output");
        const bool produce = std::string(argv[1]) == "produce";
        require(produce || std::string(argv[1]) == "restore", "unknown operation");
        const auto library = read(argv[2]);
        const std::filesystem::path out(argv[3]);
        const auto cache = out / "function-cache";
        const auto cache_dir = cache.string();
        if (produce) std::filesystem::create_directories(cache);
        NmAirCompiler *raw = nullptr;
        if (produce) require(nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &raw) == NM_AIR_OK,
                             "compiler create");
        std::unique_ptr<NmAirCompiler, decltype(&nm_air_compiler_destroy)> compiler(raw, nm_air_compiler_destroy);
        std::printf("{\"kind\":\"compiler\",\"revision\":\"%s\",\"operation\":\"%s\","
                    "\"compiler_created\":%s,\"measurement\":\"macOS host CPU, not A830\"}\n",
                    nm_air_compiler_revision(), argv[1], produce ? "true" : "false");
        const char *names[] = {"ssbo_optional_vertex", "ssbo_optional_fragment"};
        Shader shaders[2];
        for (unsigned i = 0; i < 2; ++i) {
            NmAirCompileRequest request{};
            request.metallib_bytes = library.data();
            request.metallib_size = library.size();
            request.function_name = names[i];
            request.flags = NM_AIR_FLAG_ALLOW_FP16 | NM_AIR_FLAG_BINDLESS;
            if (i == 1) request.flags |= NM_AIR_FLAG_FS_DESC_SET_1;
            NmAirCacheKey key{};
            auto start = Clock::now();
            require(nm_air_cache_compute_key(NM_AIR_CHIP_ADRENO_830, &request, &key) == NM_AIR_OK,
                    "cache key");
            const double key_ns = elapsed(start);
            int status;
            double work_ns, store_ns = 0;
            const auto binary = out / (std::string(names[i]) + ".ir3.bin");
            start = Clock::now();
            if (produce) {
                status = nm_air_compile(compiler.get(), &request, &shaders[i].data);
                work_ns = elapsed(start);
                if (status != NM_AIR_OK) std::fprintf(stderr, "%s compile status=%d detail=%s\n",
                    names[i], status, shaders[i].data.error_detail_utf8 ? shaders[i].data.error_detail_utf8 : "");
                require(status == NM_AIR_OK, "actual shader compile");
                start = Clock::now();
                const int stored = nm_air_cache_store(cache_dir.c_str(), &key, &shaders[i].data);
                store_ns = elapsed(start);
                if (stored != NM_AIR_CACHE_STORED) std::fprintf(stderr, "%s store status=%d\n", names[i], stored);
                require(stored == NM_AIR_CACHE_STORED, "real function-cache store");
                write(binary, shaders[i].data.ir3_bytes, shaders[i].data.ir3_byte_count);
            } else {
                status = nm_air_cache_load(cache_dir.c_str(), NM_AIR_CHIP_ADRENO_830, &key, &shaders[i].data);
                work_ns = elapsed(start);
                if (status != NM_AIR_CACHE_HIT) std::fprintf(stderr, "%s load status=%d\n", names[i], status);
                require(status == NM_AIR_CACHE_HIT, "real function-cache miss in fresh process");
                const auto original = read(binary);
                require(original.size() == shaders[i].data.ir3_byte_count &&
                    std::memcmp(original.data(), shaders[i].data.ir3_bytes, original.size()) == 0,
                    "restored IR3 mismatch");
            }
            std::printf("{\"kind\":\"shader\",\"entry\":\"%s\",\"key\":\"%s\","
                "\"key_ns\":%.3f,\"%s_ns\":%.3f,\"store_fsync_ns\":%.3f,"
                "\"status\":%d,\"ir3_bytes\":%zu,\"inputs\":%u,\"outputs\":%u}\n",
                names[i], key.hex, key_ns, produce ? "cold_compile" : "fresh_process_load", work_ns,
                store_ns, status, shaders[i].data.ir3_byte_count,
                shaders[i].data.reflection.input_count, shaders[i].data.reflection.output_count);
        }
        NmAirVsFsLinkage link{};
        require(nm_air_link_vs_fs(&shaders[0].data.reflection, &shaders[1].data.reflection, &link) == NM_AIR_OK,
                "actual VS/FS linkage");
        const auto snapshot = out / "vpc.snapshot";
        if (produce) write(snapshot, &link, sizeof(link));
        else {
            const auto bytes = read(snapshot);
            require(bytes.size() == sizeof(link) && std::memcmp(bytes.data(), &link, sizeof(link)) == 0,
                    "fresh-process VPC mismatch");
            std::puts("{\"kind\":\"restore\",\"cache_hits\":2,\"ir3_identical\":true,"
                      "\"vpc_identical\":true,\"compile_calls\":0,\"process_addresses_persisted\":false}");
        }
        measure_link(argv[1], shaders[0].data.reflection, shaders[1].data.reflection, link);
        if (!produce) {
            constexpr unsigned reads = 256, writes = 32;
            const auto path = snapshot.string();
            const auto start = Clock::now();
            for (unsigned i = 0; i < reads; ++i) {
                NmAirVsFsLinkage loaded{};
                FILE *file = std::fopen(path.c_str(), "rb");
                require(file, "snapshot read open");
                const auto size = std::fread(&loaded, 1, sizeof(loaded), file);
                const int closed = std::fclose(file);
                require(size == sizeof(loaded) && closed == 0 &&
                    std::memcmp(&loaded, &link, sizeof(link)) == 0, "snapshot read");
            }
            const double read_ns = elapsed(start) / reads;
            const auto write_start = Clock::now();
            for (unsigned i = 0; i < writes; ++i) write(out / "minimal-write.snapshot", &link, sizeof(link));
            std::printf("{\"kind\":\"file-cost-lower-bound\",\"record_bytes\":%zu,"
                "\"warm_read_ns\":%.3f,\"write_close_no_fsync_ns\":%.3f,"
                "\"identity_key_validation_included\":false,\"production_vpc_cache\":false}\n",
                sizeof(link), read_ns, elapsed(write_start) / writes);
        }
        return 0;
    } catch (const std::exception &error) {
        std::fprintf(stderr, "pso-link-cost failed: %s\n", error.what());
        return 1;
    }
}
