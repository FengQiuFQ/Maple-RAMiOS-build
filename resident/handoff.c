// SPDX-License-Identifier: MIT
// PLQ110 first-stage B menu. The only persistent action selects Android A.
#define efi_main full_loader_main
#include "loader.c"
#undef efi_main
#include "return-a.h"

static const struct a_profile *const original = (void *)0xa73ff000ULL;
static struct plq110_ufs_range boot[2];
static void note(int y, const char *s);

static int prepare_unit(unsigned index)
{
    struct plq110_k90_read_adapter adapter = {plq110_ro_hc_read, &plq_k90_host};
    struct plq110_gpt_window *w = index ? &plq_k90_lun4_win : &plq_k90_lun0_win;
    struct plq110_k90_gpt_device *d = index ? &plq_k90_slot_devices.unit4 : &plq_k90_slot_devices.unit0;
    uint64_t blocks = index ? plq_k90_lun4_ctx.blocks : plq_k90_host.capacity_blocks;
    if (!plq110_gpt_parse_window(index ? plq110_k90_lun4_read_block : plq110_k90_read_gpt_block,
            index ? (void *)&plq_k90_lun4_ctx : (void *)&adapter, index * 4, blocks,
            plq_k90_slot_scratch, w, index ? &boot[0] : NULL, index ? &boot[1] : NULL))
        return -1;
    struct plq110_ufs_range unit = {0, blocks};
    plq110_k90_init_ro_dev(&d->base, index + 1, unit, false,
        index ? plq110_k90_lun4_read : plq110_ro_hc_read,
        index ? (void *)&plq_k90_lun4_ctx : (void *)&plq_k90_host);
    d->host = &plq_k90_host;
    d->window = w;
    d->base.media.read_only = 0;
    d->base.io.write_blocks = plq110_k90_gpt_write_blocks;
    d->base.io.flush_blocks = plq110_k90_gpt_flush;
    if (index) plq_k90_unit4_bio = &d->base.io;
    else plq_k90_unit0_bio = &d->base.io;
    return prepare_android_a(original, index * 4, plq_k90_slot_scratch[0], plq_k90_slot_scratch[2]);
}

static int discover(void)
{
    uint32_t lun;
    note(600, "01 / UFS controller");
    if (!plq_k90_storage_start()) return 0;
    note(600, "02 / Boot LUN 2");
    if (!plq110_ro_hc_boot_lun_get(&plq_k90_host, &lun) || lun != 2) return 0;
    plq_k90_lun4_ctx.host = &plq_k90_host;
    note(600, "03 / LUN 4 capacity");
    if (!plq110_ro_hc_capacity_lun(&plq_k90_host, 4, &plq_k90_lun4_ctx.blocks)) return 0;
    note(600, "04 / LUN 0 GPT");
    if (prepare_unit(0) < 0) return 0;
    note(600, "05 / LUN 4 GPT");
    if (prepare_unit(1) < 0) return 0;
    int found[2];
    for (unsigned i = 0; i < 2; i++) {
        note(600, i ? "07 / Read boot_b" : "06 / Read boot_a");
        if (boot[i].blocks != (96u << 20) / PLQ110_UFS_BLOCK_BYTES ||
            !plq110_k90_lun4_read(&plq_k90_lun4_ctx, boot[i].start, 2, ufs_buffer) ||
            memcmp(ufs_buffer, "ANDROID!", 8) || plq_gpt_u32(ufs_buffer + 40) != 4) return 0;
        found[i] = boot_image_is_loader(ufs_buffer, SLOT_HEAD_BYTES);
    }
    note(600, "08 / Identify loader and Android");
    slot_choose(found[0], found[1], &loader_slot, &android_slot);
    return loader_slot == 'b' && android_slot == 'a';
}

static int restore_unit(unsigned index)
{
    int changed = prepare_unit(index);
    if (changed <= 0) return changed == 0;
    efi_block_io *bio = index ? plq_k90_unit4_bio : plq_k90_unit0_bio;
    const struct plq110_gpt_window *w = index ? &plq_k90_lun4_win : &plq_k90_lun0_win;
    memcpy(ufs_buffer, plq_k90_slot_scratch[2], w->entry_blocks * PLQ110_UFS_BLOCK_BYTES);
    return gpt_write_slot_entries(bio, plq_k90_slot_scratch[0], w->entry_blocks,
               w->backup_entries_lba, original->entries_crc[index]) &&
           !EFI_ERROR(bio->flush_blocks(bio)) && prepare_unit(index) == 0;
}

static void note(int y, const char *s)
{
    ui_fill(0, y, SCREEN.width, 60, UI_BG);
    ui_draw_menu_note(s, y);
    clean_dcache(SCREEN.base + y * SCREEN.stride, SCREEN.base + (y + 60) * SCREEN.stride);
}

static void show_tree(void)
{
    const uint8_t *record = (const void *)0xa73fb000ULL;
    uint32_t bytes = plq_gpt_u32(record + 8), crc = plq_gpt_u32(record + 12);
    static const uint64_t at[] = {0x900000000ULL, 0x97fffc000ULL, 0x980000000ULL, 0xa7fffc000ULL};
    note(1320, "13 / XNU high memory map");
    if (!plq_k90_reserved_window()) {
        note(1320, "13 / No single LoaderData window");
        return;
    }
    note(1320, "13 / LoaderData 900000000 - a80000000 / 6144 MiB");
    if (memcmp(record, "AC6TREE1", 8) || !bytes || bytes > 16384 - 16) {
        note(1400, "14 / ADT record missing");
        return;
    }
    for (unsigned i = 0; i < sizeof(at) / sizeof(at[0]); i++) {
        uint32_t mark = log_len;
        print("14 / ADT %d B at %x", (uint64_t)bytes, at[i]);
        log_buf[log_len] = 0;
        note(1400, log_buf + mark);
        log_len = mark;
        for (uint32_t p = 0; p < bytes; p += 4096) {
            if (!plq_k90_identity(at[i] + p, 1)) {
                note(1480, "15 / MMU translation failed");
                return;
            }
        }
        uint8_t *dest = (void *)(uintptr_t)at[i];
        memcpy(dest, record + 16, bytes);
        flush_dcache(at[i], at[i] + bytes);
        if (plq_gpt_crc(dest, bytes, false) != crc) {
            note(1480, "15 / ADT readback failed");
            return;
        }
    }
    uint32_t mark = log_len;
    print("15 / ADT 4 of 4 / CRC32 %x", (uint64_t)crc);
    log_buf[log_len] = 0;
    note(1480, log_buf + mark);
    log_len = mark;
}

efi_status EFIAPI efi_main(efi_handle image, efi_system_table *st)
{
    static const efi_guid gop_guid = EFI_GOP_GUID;
    ST = st;
    BS = st->bs;
    IMAGE = image;
    PLAT = &platform_annibale;
    screen_quiet = 1;
    if (EFI_ERROR(BS->locate_protocol(&gop_guid, NULL, (void **)&GOP))) return EFI_ERROR_BIT | 14;
    SCREEN.base = GOP->mode->fb_base;
    SCREEN.width = GOP->mode->info->width;
    SCREEN.height = GOP->mode->info->height;
    SCREEN.stride = GOP->mode->info->pixels_per_scanline * 4;
    ui_fill(0, 0, SCREEN.width, SCREEN.height, UI_BG);
    ui_draw_text_ex(96, 380, "MAPLE / ACE 6", 4, 32, UI_WHITE, UI_BG, 0, 1);
    clean_dcache(SCREEN.base, SCREEN.base + SCREEN.height * SCREEN.stride);
    if (!discover()) {
        ui_log();
        clean_dcache(SCREEN.base, SCREEN.base + SCREEN.height * SCREEN.stride);
        for (;;) __asm__ volatile("wfe");
    }
    note(600, "09 / Restore LUN 4");
    if (!restore_unit(1)) goto failed;
    note(600, "10 / Restore LUN 0");
    if (!restore_unit(0)) goto failed;
    note(600, "11 / Select Boot LUN 1");
    if (!plq110_ro_hc_boot_lun_set(&plq_k90_host, 1)) goto failed;
    note(600, "PLQ110   /   Loader B   /   Next Android A   /   LUN 1");
    show_tree();
    note(840, "Power   /   Return to Android A");
    note(920, "Volume   /   Show firmware memory");
    note(1140, "Automatic Android return in 10 s");
    struct spmi_btn_ctx keys;
    spmi_buttons_init(&keys);
    uint64_t start = ui_now(), freq = ui_freq(), last = start;
    while (ui_now() - start < 10 * freq) {
        if (ui_now() - last < freq / 100) continue;
        last = ui_now();
        uint8_t rt;
        int volume = 0;
        if (keys.pon_ch >= 0 && spmi_obsrv_read(keys.pon_ch, 0x10, &rt, 1)) {
            if (spmi_btn_edge(&keys.pwr, !!(rt & 0x80u))) break;
            volume = spmi_btn_edge(&keys.vol_up, !!(rt & 0x40u));
        }
        if (keys.pin_ch >= 0 && spmi_obsrv_read(keys.pin_ch, 0x10, &rt, 1))
            volume |= spmi_btn_edge(&keys.vol_down, !(rt & 1u));
        if (volume) {
            static uint8_t map[65536];
            uint64_t size = sizeof(map), key, stride, pages = 0;
            uint32_t version, mark = log_len;
            if (EFI_ERROR(BS->get_memory_map(&size, map, &key, &stride, &version))) continue;
            for (uint64_t n = 0; n < size; n += stride) {
                efi_memory_descriptor *d = (void *)(map + n);
                if (d->type == EfiConventionalMemory) pages += d->pages;
            }
            print("EL%d    GOP %dx%d    EFI free %d MiB", READ_SYSREG(CurrentEL) >> 2,
                  (uint64_t)SCREEN.width, (uint64_t)SCREEN.height, pages >> 8);
            log_buf[log_len] = 0;
            note(1600, log_buf + mark);
            log_len = mark;
        }
    }
    note(1140, "16 / Restart Android A");
    reboot();
failed:
    note(1220, "Android handoff stopped");
    for (;;) __asm__ volatile("wfe");
}
