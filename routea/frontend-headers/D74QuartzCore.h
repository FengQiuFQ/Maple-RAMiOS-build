// SPDX-License-Identifier: MIT
#pragma once
#include <dlfcn.h>
#include <mach-o/loader.h>
#include <mach/mach.h>
#include <libkern/OSCacheControl.h>
#include <os/log.h>
#include <stdint.h>
#include <stdlib.h>
#include <string.h>
#if __has_feature(ptrauth_calls)
#include <ptrauth.h>
#endif

namespace d74qc {
// QuartzCore LC_UUID, not the enclosing dyld shared-cache UUID.
static constexpr uint8_t kUuid[16] = {0x84, 0x08, 0x38, 0x89, 0xad, 0x8a, 0x32, 0x01,
                                     0xa2, 0x68, 0x3e, 0x06, 0xb0, 0x10, 0x14, 0xf9};
static constexpr uintptr_t kFramebufferBranchOffset = 0x61a7c;
static constexpr uint32_t kFramebufferBranchWord = 0x37000848;

static unsigned indexNamed(const char *wanted, const char *(*nameAt)(unsigned)) {
    for (unsigned i = 0;; ++i) {
        const char *name = nameAt(i);
        if (!name) return ~0u;
        if (!strcmp(name, wanted)) return i;
    }
}

// The original plugin's private copy of one framebuffer-format branch. Return the
// original Mach error; do not alter signing policy or another QuartzCore branch.
static kern_return_t patchFramebufferBranch(uintptr_t site, const char **step) {
    uint32_t word = 0;
    vm_size_t got = 0;
    *step = "read";
    kern_return_t result = vm_read_overwrite(mach_task_self(), site, sizeof word, (vm_address_t)&word, &got);
    if (result != KERN_SUCCESS) return result;
    if (got != sizeof word) return KERN_INVALID_ADDRESS;
    if (word != kFramebufferBranchWord) return KERN_INVALID_VALUE;
    const vm_address_t page = site & ~(uintptr_t)(vm_page_size - 1);
    *step = "protect-rw";
    result = vm_protect(mach_task_self(), page, vm_page_size, FALSE, VM_PROT_READ | VM_PROT_WRITE | VM_PROT_COPY);
    if (result != KERN_SUCCESS) return result;
    const uint32_t nop = 0xd503201f;
    *step = "write";
    result = vm_write(mach_task_self(), site, (vm_offset_t)&nop, sizeof nop);
    const kern_return_t restored = vm_protect(mach_task_self(), page, vm_page_size, FALSE, VM_PROT_READ | VM_PROT_EXECUTE);
    sys_icache_invalidate((void *)site, sizeof nop);
    if (result != KERN_SUCCESS) return result;
    *step = "protect-rx";
    if (restored != KERN_SUCCESS) return restored;
    *step = "done";
    return KERN_SUCCESS;
}

static bool configure(bool patchBgra) {
    void *start = dlsym(RTLD_DEFAULT, "CARenderServerStart");
#if __has_feature(ptrauth_calls)
    start = ptrauth_strip(start, ptrauth_key_function_pointer);
#endif
    Dl_info info = {};
    if (!start || !dladdr(start, &info)) {
        os_log_error(OS_LOG_DEFAULT, "NativeAdrenoMetal D74: CARenderServerStart lookup failed");
        return false;
    }
    const auto *header = static_cast<const mach_header_64 *>(info.dli_fbase);
    const auto *command = reinterpret_cast<const load_command *>(header + 1);
    const uint8_t *uuid = nullptr;
    for (uint32_t i = 0; i < header->ncmds; ++i) {
        if (command->cmd == LC_UUID) uuid = reinterpret_cast<const uuid_command *>(command)->uuid;
        command = reinterpret_cast<const load_command *>(reinterpret_cast<const uint8_t *>(command) + command->cmdsize);
    }
    if (!uuid || memcmp(uuid, kUuid, sizeof kUuid)) {
        os_log_error(OS_LOG_DEFAULT, "NativeAdrenoMetal D74: QuartzCore LC_UUID mismatch");
        return false;
    }
    auto valueName = reinterpret_cast<const char *(*)(unsigned)>(dlsym(RTLD_DEFAULT, "CAGetDebugValueEnvVariableName"));
    auto optionName = reinterpret_cast<const char *(*)(unsigned)>(dlsym(RTLD_DEFAULT, "CAGetDebugOptionEnvVariableName"));
    auto setValue = reinterpret_cast<void (*)(unsigned, float)>(dlsym(RTLD_DEFAULT, "CASetDebugValueFloat"));
    auto setOption = reinterpret_cast<void (*)(unsigned, bool)>(dlsym(RTLD_DEFAULT, "CASetDebugOption"));
    if (!valueName || !optionName || !setValue || !setOption) {
        os_log_error(OS_LOG_DEFAULT, "NativeAdrenoMetal D74: QuartzCore configuration API missing");
        return false;
    }
    const unsigned headroom = indexNamed("CA_DISPLAY_EDR_HEADROOM", valueName);
    const unsigned force = indexNamed("CA_FORCE_FP16_FRAMEBUFFER", optionName);
    const unsigned mirroring = indexNamed("CA_ALLOW_EDR_MIRRORING", optionName);
    const unsigned compression = indexNamed("CA_DISABLE_FRAMEBUFFER_COMPRESSION", optionName);
    if (headroom == ~0u || force == ~0u || mirroring == ~0u || compression == ~0u) {
        os_log_error(OS_LOG_DEFAULT, "NativeAdrenoMetal D74: QuartzCore configuration name missing");
        return false;
    }
    setenv("CA_DISPLAY_EDR_HEADROOM", "1", 1);
    setenv("CA_FORCE_FP16_FRAMEBUFFER", "0", 1);
    setenv("CA_ALLOW_EDR_MIRRORING", "0", 1);
    setenv("CA_DISABLE_FRAMEBUFFER_COMPRESSION", "1", 1);
    setValue(headroom, 1.0f);
    setOption(force, false);
    setOption(mirroring, false);
    setOption(compression, true);
    const char *step = "not-requested";
    const kern_return_t result = patchBgra ? patchFramebufferBranch((uintptr_t)header + kFramebufferBranchOffset, &step) : KERN_SUCCESS;
    os_log(OS_LOG_DEFAULT, "NativeAdrenoMetal D74: options %u/%u/%u/%u branch %{public}s kr=%d",
           headroom, force, mirroring, compression, step, result);
    return result == KERN_SUCCESS;
}
}
