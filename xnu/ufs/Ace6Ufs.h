// SPDX-License-Identifier: BSD-2-Clause-Patent
#pragma once

#include <IOKit/IOTypes.h>

// Filled locally from this phone's DT, inherited route and read-only GPT capture.
// No owner-specific values are part of the public component build.
struct Ace6UfsInputs {
    uint64_t gccBase;
    uint64_t controllerBase;
    uint64_t controllerBytes;
    uint64_t smmuBase;
    uint64_t smmuBytes;
    uint32_t stream;
    uint32_t smmuId1;
    uint32_t smmuId2;
    uint32_t smr;
    uint32_t s2cr;
    uint32_t cbar;
    uint32_t cba2r;
    uint32_t sctlr;
    uint32_t fsr;
    uint32_t lun0Last;
    uint32_t gptHeaderCrc;
    uint32_t gptTableCrc;
};

// Call once from a board kernel thread, before publishing either root window.
// Uses the inherited pass-through route; does not program the SMMU or PHY.
void ace6UfsStart(const Ace6UfsInputs &inputs);
IOReturn ace6UfsRead(uint64_t lba, uint32_t blocks, void *data);
