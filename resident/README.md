# PLQ110 resident loader and Android handoff

Run `bash resident/build.sh` on a clean Ubuntu 24.04 checkout with the dependencies listed in the workflow. The build uses public inputs only.

- The application restores the local Android A profile and selects Boot LUN 1. Power restarts Android. Volume or five seconds returns to the DXE launcher to start the kernel.
- This FD has no TimerDxe or MetronomeDxe. The pinned PLQ110 port's `os_stage1.patch_main` and `os-efi-timer.h` stop the CPU0 virtual timer during ExitBootServices, supply the boot-service CRC32 and mask IRQ/FIQ. The board stages a separate DXE core. Error display time uses ArmArchTimerLib.
- The full 6 GiB region starts at 0x900000000. The kernel image keeps its virtual offset within a 32 MiB block. Boot arguments describe the full region. The firmware cleans the low handoff code to PoC before switching off the MMU, following the PLQ110 port's os_native_entry.py. The bottom-right green marker is drawn by firmware.
- Assemble `gzip(BootShim + 3 MiB FD + Mach-O + original TrustCache bundle) + board DTB` locally. Update the ARM64 Image length at +16. The v4 kernel size including DTB must be in [4, 64) MiB. FD offset 0x2fb000 holds AC6TREE1, length, CRC32 and the ADT. The 0x2ff000 page contains AC6SLOT1 and the local A profile. Place the 1024-byte NUL-padded XNU command line at 0x2ffbc0.
- The final 64 bytes start with `AC6XNU03`. Little-endian fields: +8 u32 Mach-O bytes, +12 u32 CRC32, +16 u64 source set by BootShim, +24 u32 TrustCache bytes, +28 u32 TrustCache CRC32, +32 u32 display scale. DarwinBoot parses the ADT, validates the bundle and computes its physical location. The loader fills the two u64 fields at `/chosen/memory-map/TrustCache` and includes the bundle in the final cache clean. Only the local assembler handles the Apple inputs.
- The [DarwinBoot](https://github.com/UniXNU/DarwinBoot/tree/98f528dd3c367c22de8635254494b52a0d67e343) parser, image layout, boot_args, GOP helper and ARM64 entry are reused. The [PLQ110 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) supplies OsHighWindow and its HighRam_MapOnly descriptor. Entry transfers control to the kernel after ExitBootServices. The kernel receives a single CPU and the firmware framebuffer. This stage has no root volume.
- `ace6-slots` is the Android ARM64 reader. Give it the locally generated 2200-byte A profile as its sole argument. It opens LUN 0 and 4 read-only, checks both GPT copies, compares the upstream GUID algorithm with the profile in memory, and identifies boot headers. Its results describe the running Android system only.

## Full upstream component

Build the [Ace 6 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) using its own `tools/ace6/mac/local/k90_loader_candidate.py` under Ubuntu 24.04 / LLVM 18. This generates the PLQ110-specific implementation from the K90 base, including its v4 loader identification, physical buttons, UFS interface and Android return path. The source and license pins accompany the EFI artifact.

`loader-candidate.efi` is an ARM64 EFI **application**, not a Mu firmware volume or a boot partition image. Its upstream OS profile is 23G90. It expects the upstream BDS, XNUP payload and reserved memory layout. Unlike the separate RAM diagnostic, the resident application includes persistent slot and storage operations. The build does not run it, select a slot, access a phone or package vendor files.

The generated `slot_choice.h` is included for comparing the actual detector with local boot headers. A positive identification does not establish whether a bootloader accepts an image or whether a slot switch works.
