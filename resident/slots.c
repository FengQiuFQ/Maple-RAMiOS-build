// SPDX-License-Identifier: MIT
// Run the PLQ110 loader's actual GPT and v4 detectors via Android's block layer.
#define _GNU_SOURCE
#include <fcntl.h>
#include <linux/fs.h>
#include <stdio.h>
#include <string.h>
#include <sys/ioctl.h>
#include <unistd.h>
#include "slot-parser.h"
#include "slot_choice.h"
#include "slot-preview.h"
#include "return-a.h"

static uint8_t scratch[11][PLQ110_UFS_BLOCK_BYTES] __attribute__((aligned(4096)));
static struct a_profile baseline;

static bool read_block(void *ctx, uint32_t lba, uint8_t *block)
{
    return pread(*(int *)ctx, block, sizeof(scratch[0]), (off_t)lba * sizeof(scratch[0])) == sizeof(scratch[0]);
}

static int scan(unsigned lun, const char *path)
{
    // The boot partition and its parent LUN have distinct block-device caches.
    int fd = open(path, O_RDONLY | O_CLOEXEC | O_DIRECT);
    uint64_t bytes;
    int block;
    if (fd < 0 || ioctl(fd, BLKGETSIZE64, &bytes) || ioctl(fd, BLKSSZGET, &block)) {
        perror(path);
        return 1;
    }
    struct plq110_gpt_window window;
    struct plq110_ufs_range a, b;
    if (block != PLQ110_UFS_BLOCK_BYTES ||
        !plq110_gpt_parse_window(read_block, &fd, lun, bytes / block, scratch, &window,
                                 lun ? &a : NULL, lun ? &b : NULL)) {
        fprintf(stderr, "LUN%u: GPT or geometry mismatch\n", lun);
        return 1;
    }
    uint32_t count = plq_gpt_u32(scratch[0] + 80);
    uint8_t preview[8 * PLQ110_UFS_BLOCK_BYTES] __attribute__((aligned(8)));
    memcpy(preview, scratch[2], count * 128);
    uint32_t swaps = gpt_swap_ab_type_guids(preview, count, 128, 'a');
    int n = prepare_android_a(&baseline, lun, scratch[0], scratch[2]);
    printf("LUN%u blocks=%llu GPT=both entries=%u upstream_type_swaps=%u A_changes=%d\n",
           lun, (unsigned long long)window.lun_blocks, count, swaps, n);
    if (n < 0) return 1;
    if (!lun) {
        struct plq110_gpt_parts parts;
        printf("Darwin_volume_set=%s\n", plq110_gpt_discover(read_block, &fd, window.lun_blocks,
               scratch, &parts) ? "ready" : "absent-or-invalid");
    } else {
        int detected[2];
        struct plq110_ufs_range ranges[] = {a, b};
        for (int i = 0; i < 2; i++) {
            struct plq110_ufs_range r = ranges[i];
            static uint8_t head[SLOT_HEAD_BYTES] __attribute__((aligned(4096)));
            if (r.blocks * block < sizeof(head) ||
                pread(fd, head, sizeof(head), r.start * block) != sizeof(head)) return 1;
            detected[i] = boot_image_is_loader(head, sizeof(head));
            printf("boot_%c start=%llu blocks=%llu header=%u loader=%d\n", 'a' + i,
                   (unsigned long long)r.start, (unsigned long long)r.blocks,
                   plq_gpt_u32(head + 40), detected[i]);
        }
        char loader, android;
        slot_choose(detected[0], detected[1], &loader, &android);
        printf("loader=%c android=%c\n", loader ? loader : '-', android ? android : '-');
    }
    close(fd);
    return 0;
}

int main(int argc, char **argv)
{
    if (argc != 2) return 1;
    int fd = open(argv[1], O_RDONLY | O_CLOEXEC);
    if (fd < 0 || read(fd, &baseline, sizeof(baseline)) != sizeof(baseline)) return 1;
    close(fd);
    return scan(0, "/dev/block/sda") || scan(4, "/dev/block/sde");
}
