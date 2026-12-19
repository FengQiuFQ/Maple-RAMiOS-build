/* SPDX-License-Identifier: BSD-2-Clause-Patent */
/* Original firmware bytes in loader-retained RAM; the Adreno8 consumers validate them. */
#include <libkern/OSByteOrder.h>
#include <libkern/libkern.h>
#include <machine/machine_routines.h>
#include <pexpert/device_tree.h>
#include <stdint.h>

const uint8_t *annibale_image_file(const char *dir, const char *name,
    uint64_t *size, int *disk_out);

static const struct {
    const char *name;
    const char *property;
} ace6_gpu_firmware[] = {
    { "gen80000_gmu.bin", "Ace6Gmu" },
    { "gen80000_sqe.fw", "Ace6Sqe" },
    { "gen80000_aqe.fw", "Ace6Aqe" },
    { "gen80000_zap.mbn", "Ace6Zap" },
};

const uint8_t *
annibale_image_file(const char *dir, const char *name, uint64_t *size, int *disk_out)
{
    if (strcmp(dir, "fw") != 0) {
        return NULL;
    }
    for (unsigned i = 0; i < sizeof(ace6_gpu_firmware) / sizeof(ace6_gpu_firmware[0]); i++) {
        if (strcmp(name, ace6_gpu_firmware[i].name) != 0) {
            continue;
        }
        DTEntry entry;
        const void *value;
        unsigned int value_size;
        if (SecureDTLookupEntry(NULL, "/chosen/memory-map", &entry) != kSuccess ||
            SecureDTGetProperty(entry, ace6_gpu_firmware[i].property, &value, &value_size) != kSuccess ||
            value_size != 2 * sizeof(uint64_t)) {
            return NULL;
        }
        uint64_t physical = OSReadLittleInt64(value, 0);
        uint64_t length = OSReadLittleInt64(value, sizeof(uint64_t));
        if (physical == 0 || length == 0) {
            return NULL;
        }
        const uint8_t *bytes = (const uint8_t *)ml_static_ptovirt((vm_offset_t)physical);
        *size = length;
        if (disk_out != NULL) {
            *disk_out = -1; /* Loader-retained RAM, not a registered mdev. */
        }
        printf("Ace6GpuFirmware: fw/%s bytes=%llu from RAM property %s\n",
            name, (unsigned long long)length, ace6_gpu_firmware[i].property);
        return bytes;
    }
    return NULL;
}
