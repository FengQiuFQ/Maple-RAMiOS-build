// SPDX-License-Identifier: MIT
#include "air_to_nir/air_to_nir_cabi.h"
#include <cstdio>
#include <filesystem>
#include <fstream>
#include <iterator>
#include <vector>
#include "sampler-word.hpp"

int main(int argc, char **argv) {
    if (argc != 2) return 2;
    NmAirCompiler *compiler = nullptr;
    if (nm_air_compiler_create(NM_AIR_CHIP_ADRENO_830, &compiler) != NM_AIR_OK) return 1;
    std::printf("%s\n", nm_air_compiler_revision());
    const bool valid = sampler_word_probe(compiler, argv[1]);
    nm_air_compiler_destroy(compiler);
    return valid ? 0 : 1;
}
