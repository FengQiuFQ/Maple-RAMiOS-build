// SPDX-License-Identifier: MIT
// The last FD page is populated on the host, from the phone's known-good A boot.
// Only paired partition types and the OEM slot byte participate in a handoff.
#ifndef PLQ_RETURN_A_H
#define PLQ_RETURN_A_H

struct a_record {
    uint8_t type[16];
    uint8_t flags;
};

struct a_profile {
    uint8_t magic[8];
    uint32_t header_crc[2];
    uint32_t entries_crc[2];
    struct a_record entries[32 + 96];
};

static bool paired_name(const uint8_t *entry)
{
    const uint8_t *p = entry + 56;
    unsigned n = 0;
    while (n < 36 && (p[2*n] || p[2*n + 1])) n++;
    return n >= 3 && p[2*n - 4] == '_' && !p[2*n - 3] &&
           (p[2*n - 2] == 'a' || p[2*n - 2] == 'b') && !p[2*n - 1];
}

// Called only after plq110_gpt_parse_window has verified both copies. Prepare
// the original table in memory and match both original CRCs before issuing I/O.
static int prepare_android_a(const struct a_profile *a, unsigned lun,
                             const uint8_t *header, uint8_t *entries)
{
    unsigned index = lun == 4, count = index ? 96 : 32;
    if (memcmp(a->magic, "AC6SLOT1", 8) || plq_gpt_u32(header + 80) != count ||
        plq_gpt_u32(header + 84) != 128) return -1;
    static uint8_t check[PLQ110_UFS_BLOCK_BYTES];
    uint32_t size = plq_gpt_u32(header + 12);
    if (size < 92 || size > sizeof(check)) return -1;
    memcpy(check, header, size);
    memcpy(check + 88, &a->entries_crc[index], 4);
    if (plq_gpt_crc(check, size, true) != a->header_crc[index]) return -1;

    int changed = 0;
    for (unsigned i = 0; i < count; ++i) {
        uint8_t *e = entries + i * 128;
        if (!paired_name(e) || plq_gpt_zero(e, 16)) continue;
        const struct a_record *r = &a->entries[(index ? 32 : 0) + i];
        if (memcmp(e, r->type, 16) || e[54] != r->flags) {
            memcpy(e, r->type, 16);
            e[54] = r->flags;
            changed++;
        }
    }
    return plq_gpt_crc(entries, 128 * count, false) == a->entries_crc[index] ? changed : -1;
}
#endif
