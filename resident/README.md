# PLQ110 resident loader and Android handoff

Run `bash resident/build.sh` on a clean Ubuntu 24.04 checkout with the dependencies listed in the workflow. The build uses public inputs only.

## Peripheral firmware handoff (AC6XNU06 / AC6XNU07)

The 64-byte mailbox keeps the length and CRC fields of 05 and the packed RAM disk length at +60.
Bytes 44..55 now hold six little-endian uint16 ADT offsets; the tree is smaller than 16 KiB.
Firmware order: Ace6Gmu, Ace6Sqe, Ace6Aqe, Ace6Zap, Ace6Adsp, Ace6Sns. Each property
holds the same 16-byte PA and exact length pair. The loader places each file on a 16 KiB
boundary in the high window. Payloads are supplied locally, never by CI.

07 adds a seventh uint16 offset at +56 for `Ace6Kiwi`, after `Ace6Sns`. Bytes
+58..59 remain reserved. The WLAN firmware uses the same placement and input
CRC rules; the RAM disk remains last and its encoded length stays at +60.
This makes firmware available before any files are installed on volatile Data.

Before the final memory map the loader claims 140.25 MiB of conventional RAM below 4 GiB as
EfiLoaderData, aligned to 4 MiB. Its boot arguments name the physical bases in allocation order:
ac6heap (12 MiB), lowdma (128 MiB, including the 128 KiB speaker tail), ac6cap (64 KiB),
ac6rpc (two 64 KiB slots), ac6meta (32 KiB), ac6pt (32 KiB). These pages are outside XNU
managed memory. The driver owns mapping, initialization and synchronization with its device.

- The application restores the local Android A profile and selects Boot LUN 1. Power restarts Android. Volume or five seconds returns to the DXE launcher to start the kernel.
- This FD has no TimerDxe or MetronomeDxe. The pinned PLQ110 port's `os_stage1.patch_main` and `os-efi-timer.h` stop the CPU0 virtual timer during ExitBootServices, supply the boot-service CRC32 and mask IRQ/FIQ. The board stages a separate DXE core. Error display time uses ArmArchTimerLib.
- The full 6 GiB region starts at 0x900000000. The kernel image keeps its virtual offset within a 32 MiB block. Boot arguments describe the full region. The firmware cleans the low handoff code to PoC before switching off the MMU, following the PLQ110 port's os_native_entry.py. The bottom-right green marker is drawn by firmware.
- Assemble `gzip(BootShim + 3 MiB FD + Mach-O + original TrustCache bundle + firmware span + packed Data for 05/06) + board DTB` locally. Update the ARM64 Image length at +16. The v4 kernel size including DTB must be in [4, 64) MiB. FD offset 0x2fb000 holds AC6TREE1, length, CRC32 and the ADT. The 0x2ff000 page contains AC6SLOT1 and the local A profile. Place the 1024-byte NUL-padded XNU command line at 0x2ffbc0.
- In the 04 layout, the final 64 bytes start with `AC6XNU04`. Little-endian fields: +8 u32 Mach-O bytes, +12 u32 CRC32, +16 u64 source set by BootShim, +24 u32 TrustCache bytes, +28 u32 TrustCache CRC32, +32 u32 display scale, +36 u32 firmware span bytes, +40 u32 firmware CRC32, and +44/+48/+52/+56 u32 ADT value offsets for `Ace6Gmu`, `Ace6Sqe`, `Ace6Aqe`, `Ace6Zap`. Each property is under `/chosen/memory-map` and contains a little-endian u64 physical address followed by a u64 original file length. The assembler leaves the addresses zero. The span contains the four original files in that order, each padded to a 16 KiB boundary. The loader checks the offsets, names, lengths and CRC32, copies the span using DarwinBoot's AddonSize/Layout.Addon allocation and fills the four addresses. These properties are separate from the compressed `NGPUADD2` format named `GpuAddon`.
- The 05 build marks the mailbox `AC6XNU05` and appends an existing `DBRDISK1` packed Data input after the firmware span. +60 u32 is its exact encoded byte count. In 05/06/07, +12 is CRC32 of the entire contiguous Mach-O + original TrustCache + firmware + packed Data span; +28/+40 retain their independent CRC32 values. The same entry still accepts 04 with its original +12 kernel-only CRC and no Data. BootShim's pointer field and the 1024-byte command line stay at their existing addresses.
- For 05, `/chosen/ephemeral-storage` is u32 1 and `/chosen/memory-map/PackedRAMDisk` starts as an empty 16-byte range. The pinned DarwinBoot `RamdiskLayout` validates the original packed header and extent table. `PlaceImage` reserves the encoded size rounded to 4 KiB between the ADT and the firmware; the loader copies the packed input verbatim and writes its physical address and exact encoded length. It does not expand the logical disk in firmware or publish a dense `RAMDisk`. The kernel's packed RAM block consumer supplies the volatile Data volume. The full allocation must remain inside the existing high-RAM window.
- DarwinBoot parses the ADT and validates the original TrustCache bundle. For RELEASE XNU, the loader places that bundle immediately below the kernel collection, rounded down to a 16 KiB boundary. It writes its physical address and exact length to `/chosen/memory-map/TrustCache`. TopOfKernelData includes the firmware span; DarwinEnter cleans the entire range from the TrustCache through that top. Only the local assembler handles the Apple and vendor files. This RAM handoff leaves firmware authentication and driver loading to the kernel.
- The [DarwinBoot](https://github.com/UniXNU/DarwinBoot/tree/98f528dd3c367c22de8635254494b52a0d67e343) parser, image layout, boot_args, GOP helper and ARM64 entry are reused. The [PLQ110 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) supplies OsHighWindow and its HighRam_MapOnly descriptor. Entry transfers control to the kernel after ExitBootServices. The kernel receives a single CPU and the firmware framebuffer. This stage has no root volume.
- `ace6-slots` is the Android ARM64 reader. Give it the locally generated 2200-byte A profile as its sole argument. It opens LUN 0 and 4 read-only, checks both GPT copies, compares the upstream GUID algorithm with the profile in memory, and identifies boot headers. Its results describe the running Android system only.

## Full upstream component

Build the [Ace 6 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) using its own `tools/ace6/mac/local/k90_loader_candidate.py` under Ubuntu 24.04 / LLVM 18. This generates the PLQ110-specific implementation from the K90 base, including its v4 loader identification, physical buttons, UFS interface and Android return path. The source and license pins accompany the EFI artifact.

`loader-candidate.efi` is an ARM64 EFI **application**, not a Mu firmware volume or a boot partition image. Its upstream OS profile is 23G90. It expects the upstream BDS, XNUP payload and reserved memory layout. Unlike the separate RAM diagnostic, the resident application includes persistent slot and storage operations. The build does not run it, select a slot, access a phone or package vendor files.

The generated `slot_choice.h` is included for comparing the actual detector with local boot headers. A positive identification does not establish whether a bootloader accepts an image or whether a slot switch works.
