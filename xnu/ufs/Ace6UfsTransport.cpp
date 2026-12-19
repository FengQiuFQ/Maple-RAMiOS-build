// SPDX-License-Identifier: BSD-2-Clause-Patent
// KTM 23e6cfef transport adaptation; shared queue/commands remain Pagani f5017376.
#include <IOKit/IOPlatformExpert.h>
#include <IOKit/IOBufferMemoryDescriptor.h>
#include <IOKit/IOLib.h>
#include <kern/clock.h>
#include <kern/debug.h>
#include <kern/task.h>
#include <libkern/crc.h>
#include "Ace6Ufs.h"

#define NATIVE_UFS_SM8750 1
#define NATIVE_UFS_READ_ONLY 1
// Required by the shared register header, unused by this transport-only unit.
#define UFS_ROOT_PARTITION ""
#include <Sm8750Platform/GccUfs.h>
#include "RootDiagnostics.h"
#include "TransferPoll.h"

namespace {
#include "RootTransportLayout.h"

UfsRootDiagnostics gRootDiagnostic;
struct ProbeTransport {
    IOMemoryMap *hc;
    IOBufferMemoryDescriptor *dma;
    uint8_t *virt;
    uint64_t phys;
    IOLock *lock;
    bool ready;
    bool poisoned;
} gHost;

static OSSharedPtr<IOMemoryMap> map_mmio(uint64_t address, uint64_t bytes, bool readOnly)
{
    auto memory = OSSharedPtr<IODeviceMemory>(IODeviceMemory::withRange(address, bytes), OSNoRetain);
    return OSSharedPtr<IOMemoryMap>(memory ? memory->map(kIOMapAnywhere | kIOMapInhibitCache |
        (readOnly ? kIOMapReadOnly : 0)) : nullptr, OSNoRetain);
}

static uint32_t read32(IOMemoryMap *mapping, unsigned offset)
{
    return *reinterpret_cast<const volatile uint32_t *>(mapping->getVirtualAddress() + offset);
}

static void hostWrite(unsigned offset, uint32_t value)
{
    auto *address = reinterpret_cast<volatile uint32_t *>(gHost.hc->getVirtualAddress() + offset);
    __asm__ volatile("dsb sy" ::: "memory");
    *address = value;
    __asm__ volatile("dsb sy" ::: "memory");
}

static void cacheCivac(const void *start, size_t bytes)
{
    const auto first = reinterpret_cast<uintptr_t>(start);
    for (uintptr_t line = first; line < first + bytes; line += 64) {
        __asm__ volatile("dc civac, %0" :: "r"(line) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

static void cacheInvalidate(const void *start, size_t bytes)
{
    const auto first = reinterpret_cast<uintptr_t>(start);
    __asm__ volatile("dsb sy" ::: "memory");
    for (uintptr_t line = first; line < first + bytes; line += 64) {
        __asm__ volatile("dc ivac, %0" :: "r"(line) : "memory");
    }
    __asm__ volatile("dsb sy" ::: "memory");
}

static IOReturn recordTransport(IOReturn result, uint32_t ocs)
{
    gRootDiagnostic.result = static_cast<uint32_t>(result);
    gRootDiagnostic.ocs = ocs;
    return result;
}

#include "RootQueue.h"
#include "RootCommands.h"

static void __attribute__((noreturn)) failure(const char *reason)
{
    char message[2048];
    formatUfsRootDiagnostics(message, sizeof(message), gRootDiagnostic, reason, "ACE6 UFS");
    panic("%s", message);
}

static uint32_t le32(const uint8_t *field)
{
    return uint32_t(field[0]) | (uint32_t(field[1]) << 8) |
        (uint32_t(field[2]) << 16) | (uint32_t(field[3]) << 24);
}

static uint64_t le64(const uint8_t *field)
{
    return le32(field) | (uint64_t(le32(field + 4)) << 32);
}

static unsigned addressBits(unsigned encoding)
{
    // ARM SMMU ID2 IAS/OAS/UBS encodings, not a board-selected DMA width.
    static const unsigned widths[] = {32, 36, 40, 42, 44, 48, 52};
    if (encoding >= sizeof(widths) / sizeof(widths[0])) {
        failure("SMMU address width");
    }
    return widths[encoding];
}
} // namespace

void ace6UfsStart(const Ace6UfsInputs &inputs)
{
    if (gHost.hc) {
        failure("transport already started");
    }
    constexpr unsigned gccPage = 0x77000;
    const auto gcc = map_mmio(inputs.gccBase + gccPage, 0x1000, true);
    if (!gcc || !ufsBusClocksOn(read32(gcc.get(), GCC_UFS_PHY_GDSCR - gccPage),
            read32(gcc.get(), GCC_UFS_PHY_AXI_ENABLE - gccPage),
            read32(gcc.get(), GCC_UFS_PHY_AHB_ENABLE - gccPage),
            read32(gcc.get(), GCC_AGGRE_UFS_PHY_AXI_ENABLE - gccPage))) {
        failure("UFS bus clocks");
    }
    const auto host = map_mmio(inputs.controllerBase, inputs.controllerBytes, false);
    const auto smmu = map_mmio(inputs.smmuBase, inputs.smmuBytes, true);
    if (!host || !smmu) {
        failure("controller/SMMU mapping");
    }
    gHost.hc = host.get();
    auto &d = gRootDiagnostic;
    d.cap = read32(gHost.hc, 0x00);
    d.version = read32(gHost.hc, 0x08);
    d.hcs = read32(gHost.hc, 0x30);
    d.hce = read32(gHost.hc, 0x34);
    const uint32_t cr0 = read32(smmu.get(), 0x00);
    const uint32_t id0 = read32(smmu.get(), 0x20);
    d.smmuId1 = read32(smmu.get(), 0x24);
    d.smmuId2 = read32(smmu.get(), 0x28);
    d.gfsrBefore = read32(smmu.get(), 0x48);
    d.memcfg = d.version >= 0x400 && (d.cap & (1U << 30)) ? read32(gHost.hc, 0x300) : ~0U;
    unsigned matches = 0, bankReferences = 0;
    const unsigned scanned = (id0 & 0xff) < 128 ? (id0 & 0xff) : 128;
    const unsigned bank = inputs.s2cr & 0xff;
    for (unsigned index = 0; index < scanned; ++index) {
        const uint32_t smr = read32(smmu.get(), 0x800 + 4 * index);
        const uint32_t route = read32(smmu.get(), 0xc00 + 4 * index);
        if (!(smr & (1U << 31))) {
            continue;
        }
        if (((route >> 16) & 3) == 0 && (route & 0xff) == bank) {
            ++bankReferences;
        }
        if (((smr ^ inputs.stream) & 0x7fff & ~((smr >> 16) & 0x7fff)) == 0) {
            ++matches;
            d.smmuSlot = index;
            d.smr = smr;
            d.s2cr = route;
        }
    }
    const unsigned pageBytes = (d.smmuId1 & (1U << 31)) ? 0x10000 : 0x1000;
    const unsigned globalPages = 1U << (((d.smmuId1 >> 28) & 7) + 1);
    const unsigned context = (globalPages + bank) * pageBytes;
    if (!(id0 & (1U << 27)) || (cr0 & 9) || d.gfsrBefore || matches != 1 || bankReferences != 1 ||
        d.smmuId1 != inputs.smmuId1 || d.smmuId2 != inputs.smmuId2 || d.smr != inputs.smr ||
        d.s2cr != inputs.s2cr || ((d.s2cr >> 16) & 3) || bank >= (d.smmuId1 & 0xff) ||
        context + 0x5c > inputs.smmuBytes || d.memcfg || read32(gHost.hc, 0x58) ||
        read32(gHost.hc, 0x60) != 1 || read32(gHost.hc, 0x78) || read32(gHost.hc, 0x80)) {
        failure("inherited route/queue");
    }
    d.cbar = read32(smmu.get(), pageBytes + 4 * bank);
    d.cba2r = read32(smmu.get(), pageBytes + 0x800 + 4 * bank);
    d.sctlr = read32(smmu.get(), context);
    d.fsrBefore = read32(smmu.get(), context + 0x58);
    if (d.cbar != inputs.cbar || d.cba2r != inputs.cba2r || d.sctlr != inputs.sctlr ||
        d.fsrBefore != inputs.fsr || ((d.cbar >> 16) & 3) != 1 || !(d.cba2r & 1) || (d.sctlr & 1)) {
        failure("inherited context");
    }

    d.stage = "DMA arena";
    const IOOptionBits options = static_cast<IOOptionBits>(kIODirectionInOut) |
        static_cast<IOOptionBits>(kIOMemoryPhysicallyContiguous) |
        static_cast<IOOptionBits>(kIOMemoryMapperNone);
    gHost.dma = IOBufferMemoryDescriptor::inTaskWithOptions(kernel_task, options, kDmaBytes, 4096);
    gHost.lock = IOLockAlloc();
    if (!gHost.dma || !gHost.lock) {
        failure("DMA allocation");
    }
    gHost.virt = static_cast<uint8_t *>(gHost.dma->getBytesNoCopy());
    IOByteCount contiguous = 0;
    gHost.phys = gHost.dma->getPhysicalSegment(0, &contiguous, kIOMemoryMapperNone);
    unsigned bits = (d.cap & (1U << 24)) ? 64 : 32;
    for (unsigned shift = 0; shift <= 8; shift += 4) {
        const unsigned width = addressBits((d.smmuId2 >> shift) & 15);
        if (width < bits) {
            bits = width;
        }
    }
    d.dma = gHost.phys;
    d.contiguous = contiguous;
    if (!gHost.virt || !gHost.phys || (gHost.phys & 4095) || contiguous < kDmaBytes ||
        gHost.phys > (1ULL << bits) - kDmaBytes) {
        failure("DMA range");
    }
    // DMA and controller mapping live until reset, including incomplete commands.
    host->retain();
    bzero(gHost.virt, kDmaBytes);
    cacheCivac(gHost.virt, kDmaBytes);
    d.stage = "legacy queue";
    const char *why = nullptr;
    if (!hostStopQueue(&why) || !hostStartQueue(&why) || hostNop() != kIOReturnSuccess) {
        failure(why ? why : "NOP OUT");
    }
    d.stage = "power query";
    uint32_t power = 0, scsi = 0;
    if (hostQueryRead(3, 2, &power) != kIOReturnSuccess) {
        failure("current power mode");
    }
    if ((power & 0xff) != 0x11) {
        const uint8_t wake[6] = {0x1b, 0, 0, 0, 0x10, 0};
        if (hostScsi(0xd0, wake, sizeof(wake), false, 0, 500000, &scsi) != kIOReturnSuccess) {
            failure("START STOP UNIT");
        }
    }
    d.stage = "LUN 0 ready";
    const uint8_t tur[6] = {};
    IOReturn ready = kIOReturnNotReady;
    for (unsigned attempt = 0; attempt < 8; ++attempt) {
        ready = hostScsi(0, tur, sizeof(tur), false, 0, 200000, &scsi);
        if (ready == kIOReturnSuccess || gHost.poisoned || scsi != 2 ||
            ((d.sense >> 16) != 2 && (d.sense >> 16) != 6)) {
            break;
        }
        uint64_t deadline;
        clock_interval_to_deadline(10, kMillisecondScale, &deadline);
        while (mach_absolute_time() < deadline) {
            __asm__ volatile("yield");
        }
    }
    if (ready != kIOReturnSuccess) {
        failure("TEST UNIT READY");
    }
    d.stage = "capacity";
    const uint8_t capacity[10] = {0x25};
    if (hostScsi(0, capacity, sizeof(capacity), true, 8, 500000, &scsi) != kIOReturnSuccess ||
        loadBe32(gHost.virt + kDataOffset) != inputs.lun0Last ||
        loadBe32(gHost.virt + kDataOffset + 4) != 4096) {
        failure("READ CAPACITY(10)");
    }
    gHost.ready = true;
    d.stage = "GPT blocks";
    uint8_t header[4096];
    if (hostRead4k(0, 1, 1, header) != kIOReturnSuccess || memcmp(header, "EFI PART", 8) ||
        le32(header + 8) != 0x10000 || le32(header + 12) < 92 || le32(header + 12) > 4096 ||
        le32(header + 20) || le64(header + 24) != 1 || le64(header + 32) != inputs.lun0Last ||
        le64(header + 72) != 2 || !le32(header + 80) || le32(header + 84) < 128 ||
        (le32(header + 84) & 127)) {
        failure("GPT geometry");
    }
    const uint64_t tableBytes = uint64_t(le32(header + 80)) * le32(header + 84);
    const uint64_t allocation = (tableBytes + 4095) & ~uint64_t(4095);
    if (allocation > kDataMax || 2 + allocation / 4096 > le64(header + 40) ||
        le64(header + 40) > le64(header + 48) || le64(header + 48) >= inputs.lun0Last) {
        failure("GPT table bounds");
    }
    auto *table = static_cast<uint8_t *>(IOMalloc(allocation));
    if (!table || hostRead4k(0, 2, static_cast<uint32_t>(allocation / 4096), table) != kIOReturnSuccess) {
        failure("GPT table read");
    }
    const uint32_t headerCrc = le32(header + 16);
    const uint32_t tableCrc = le32(header + 88);
    bzero(header + 16, 4);
    const bool verified = headerCrc == inputs.gptHeaderCrc && tableCrc == inputs.gptTableCrc &&
        crc32(0, header, le32(header + 12)) == headerCrc && crc32(0, table, tableBytes) == tableCrc;
    IOFree(table, allocation);
    d.fsr = read32(smmu.get(), context + 0x58);
    d.gfsr = read32(smmu.get(), 0x48);
    if (!verified || d.fsr != d.fsrBefore || d.gfsr) {
        failure("GPT or SMMU verification");
    }
    d.stage = "ready";
    IOLog("ACE6 UFS: 4K LUN0 capacity=%llu GPT=%08x/%08x DMA=%llx bits=%u\n",
        static_cast<unsigned long long>(inputs.lun0Last) + 1, headerCrc, tableCrc,
        static_cast<unsigned long long>(gHost.phys), bits);
}

IOReturn ace6UfsRead(uint64_t lba, uint32_t blocks, void *data)
{
    return hostRead4k(0, lba, blocks, data);
}
