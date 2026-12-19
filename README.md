# Ace 6 RAM boot / PLQ110

GitHub Actions builds an ARM64 UEFI menu for OnePlus Ace 6 (ktm, SM8750, 12 GB) from public sources. Run **Ace 6 RAM boot** and download **ace6-12g-stage0**.

- `BootShim.bin`: prepend to the 3 MiB ktm FD before gzip compression.
- `ktm-menu.ramdisk`: KTM RD01 envelope around an 8 MiB FAT volume containing UniXNU, DarwinBoot and the tools/restart/power menu.
- `ktm-12g.dtb`: XNU hardware description for ADT generation. The Android boot container uses a **separate firmware DTB**.

Stage 0 contains no kernel, OS, device firmware, device identifiers or partition images. Final assembly needs a local ktm firmware volume and matching Android boot DTB.

Pins and toolchain: [build.sh](build.sh) and [workflow](.github/workflows/ace6.yml). Board references: [12 GB hardware](https://github.com/xiaoan919/UniXNU-ace6/tree/8de1723e196dffaaf050fe6ef55bc8c1d1d37b48), [ktm firmware](https://github.com/int57214152/uefi-ktm/tree/2732b26ad6a17b191db89287cfce763777cc9a9b/Platforms/OnePlus/ktmPkg), [SM8750](https://github.com/IssacL04/UniXNU-sm8750-common/tree/669bceeaadc298e085f33d393c941eaca9e2c08c), [UniXNU](https://github.com/UniXNU/UniXNU), [DarwinBoot](https://github.com/UniXNU/DarwinBoot) and [Project Mu](https://github.com/microsoft/mu_basecore).

The independent `ace6-xnu` branch builds pinned XNU 11417.140.69 / arm64e CPU0 objects and a relocatable platform link. [Build inputs](xnu/SOURCES.md) and [verified outputs / remaining link gaps](xnu/RESULTS.md) distinguish these artifacts from a complete kernel or boot image.
