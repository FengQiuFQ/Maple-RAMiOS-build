// SPDX-License-Identifier: MIT
#include "air_to_nir/air_to_nir_cabi.h"
#include "air_to_nir/air_cache_cabi.h"
#include <dispatch/dispatch.h>
#include <algorithm>
#include <chrono>
#include <cstdarg>
#include <cstdio>
#include <cstring>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <stdexcept>
#include <string>
#include <vector>

static void nm_v2_diag_logf(const char *format, ...) {
    va_list args;
    va_start(args, format);
    std::vfprintf(stderr, format, args);
    std::fputc('\n', stderr);
    va_end(args);
}
#include "async-cache.mm.inc"

extern "C" NmAirCacheStatus reference_nm_air_cache_store(
    const char *, const NmAirCacheKey *, const NmAirCompiledShader *);
static void require(bool condition, const char *message) {
    if (!condition) throw std::runtime_error(message);
}
static std::vector<uint8_t> read(const std::filesystem::path &path) {
    std::ifstream file(path, std::ios::binary);
    require(file.is_open(), "open input");
    std::vector<uint8_t> data(std::istreambuf_iterator<char>{file}, {});
    require(!file.bad(), "read input");
    return data;
}
static std::filesystem::path entry(const std::filesystem::path &dir, const NmAirCacheKey &key) {
    const std::string hex = key.hex;
    return dir / hex.substr(0, 2) / hex.substr(2, 2) / (hex + ".nmir3");
}
using Clock = std::chrono::steady_clock;
static double ns(Clock::time_point start) {
    return std::chrono::duration<double, std::nano>(Clock::now() - start).count();
}

int main(int argc, char **argv) {
    try {
        require(argc == 3, "usage: cache-writer-probe input.metallib output");
        const auto library = read(argv[1]);
        const std::filesystem::path out(argv[2]);
        const auto baseline = out / "reference";
        const auto deferred = out / "deferred";
        std::filesystem::create_directories(baseline);
        std::filesystem::create_directories(deferred);
        NmAirCompiler *compiler = nullptr;
        require(nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &compiler) == NM_AIR_OK, "compiler create");
        NmAirCompiledShader shaders[2]{};
        NmAirCacheKey keys[2]{};
        std::vector<uint8_t> expected[2];
        const char *names[] = {"ssbo_optional_vertex", "ssbo_optional_fragment"};
        double reference_ns[2], admitted_ns[2];
        for (unsigned i = 0; i < 2; ++i) {
            NmAirCompileRequest request{};
            request.metallib_bytes = library.data();
            request.metallib_size = library.size();
            request.function_name = names[i];
            request.flags = NM_AIR_FLAG_ALLOW_FP16 | NM_AIR_FLAG_BINDLESS;
            if (i == 1) request.flags |= NM_AIR_FLAG_FS_DESC_SET_1;
            require(nm_air_cache_compute_key(NM_AIR_CHIP_ADRENO_830, &request, &keys[i]) == NM_AIR_OK, "key");
            const int compiled = nm_air_compile(compiler, &request, &shaders[i]);
            if (compiled) std::fprintf(stderr, "compile status=%d\n", compiled);
            require(compiled == NM_AIR_OK, "actual shader compile");
            expected[i].assign(shaders[i].ir3_bytes, shaders[i].ir3_bytes + shaders[i].ir3_byte_count);
            const auto start = Clock::now();
            require(reference_nm_air_cache_store(baseline.c_str(), &keys[i], &shaders[i]) == NM_AIR_CACHE_STORED,
                    "unmodified reference store");
            reference_ns[i] = ns(start);
        }
        dispatch_queue_t queue = nm_v2_air_cache_writer_queue();
        dispatch_suspend(queue); // Gate only the host fixture's real writer, never a production result.
        std::string transient_dir = deferred.string();
        NmAirCacheKey transient_keys[2] = {keys[0], keys[1]};
        for (unsigned i = 0; i < 2; ++i) {
            const auto start = Clock::now();
            nm_v2_store_air_cache(transient_dir.c_str(), &transient_keys[i], &shaders[i]);
            admitted_ns[i] = ns(start);
            NmAirCompiledShader absent{};
            require(nm_air_cache_load(deferred.c_str(), NM_AIR_CHIP_ADRENO_830, &keys[i], &absent) == NM_AIR_CACHE_MISS,
                    "prepared record must not be a cache hit");
        }
        require(dispatch_semaphore_wait(sNMV2AirCacheWriteSlots, DISPATCH_TIME_NOW) != 0, "admission exceeded two");
        std::fill(transient_dir.begin(), transient_dir.end(), '?');
        std::memset(transient_keys, 0, sizeof(transient_keys));
        for (auto &shader : shaders) nm_air_shader_free(&shader);
        nm_air_compiler_destroy(compiler);
        dispatch_resume(queue);
        dispatch_sync(queue, ^{});
        NmAirCompiledShader restored[2]{};
        for (unsigned i = 0; i < 2; ++i) {
            require(nm_air_cache_load(deferred.c_str(), NM_AIR_CHIP_ADRENO_830, &keys[i], &restored[i]) == NM_AIR_CACHE_HIT,
                    "actual store completed before hit");
            require(restored[i].ir3_byte_count == expected[i].size() &&
                std::memcmp(restored[i].ir3_bytes, expected[i].data(), expected[i].size()) == 0, "snapshot alias");
            require(read(entry(baseline, keys[i])) == read(entry(deferred, keys[i])), "original wire bytes changed");
            std::printf("{\"kind\":\"cache-write\",\"entry\":\"%s\",\"reference_store_ns\":%.3f,"
                "\"admission_serialize_ns\":%.3f,\"original_wire_identical\":true}\n",
                names[i], reference_ns[i], admitted_ns[i]);
        }
        const auto blocked = out / "not-a-directory";
        { std::ofstream file(blocked); file << "fixture"; }
        NmAirCacheStore *pending = nullptr;
        require(nm_air_cache_prepare_store(blocked.c_str(), &keys[0], &restored[0], &pending) == NM_AIR_CACHE_PREPARED,
                "prepare must not pretend to write");
        const int failed = nm_air_cache_commit_store(pending);
        nm_air_cache_free_store(pending);
        const int original_failed = reference_nm_air_cache_store(blocked.c_str(), &keys[0], &restored[0]);
        require(failed == NM_AIR_CACHE_ERR_IO && failed == original_failed, "real I/O error status changed");
        nm_v2_store_air_cache(blocked.c_str(), &keys[0], &restored[0]);
        dispatch_sync(queue, ^{});
        require(dispatch_semaphore_wait(sNMV2AirCacheWriteSlots, DISPATCH_TIME_NOW) == 0, "first slot leaked");
        require(dispatch_semaphore_wait(sNMV2AirCacheWriteSlots, DISPATCH_TIME_NOW) == 0, "second slot leaked");
        require(dispatch_semaphore_wait(sNMV2AirCacheWriteSlots, DISPATCH_TIME_NOW) != 0, "capacity changed");
        dispatch_semaphore_signal(sNMV2AirCacheWriteSlots);
        dispatch_semaphore_signal(sNMV2AirCacheWriteSlots);
        for (auto &shader : restored) nm_air_shader_free(&shader);
        std::printf("{\"kind\":\"semantics\",\"admitted_capacity\":2,\"before_commit_hits\":0,"
            "\"after_commit_hits\":2,\"source_released_before_write\":true,\"real_io_error\":%d,"
            "\"slots_returned_after_error\":2,\"device_execution\":\"not-run\"}\n", failed);
        return 0;
    } catch (const std::exception &error) {
        std::fprintf(stderr, "cache-writer-probe failed: %s\n", error.what());
        return 1;
    }
}
