# PLQ110 12 GB display diagnostic FD

This is a standalone SEC + DXE display firmware, not an iOS image. It includes SEC, DXE core, PCD, Arm CPU, SimpleFb GOP and the display diagnostic DXE. It has no BDS, XNU, storage, USB or variable drivers. Build with `bash diagnostic/build.sh` on Ubuntu 24.04 with clang/llvm/lld 18, make, gcc, g++, nasm, uuid-dev, git and Python 3.

Pinned public source inputs:

- int57214152/uefi-ktm at `2732b26ad6a17b191db89287cfce763777cc9a9b`: Silicium SEC, SimpleFb, framebuffer text library and library defaults; BSD-2-Clause and per-file notices. KTM MemoryMapLib is copied with only the 12 GB DXE heap changed to `0xBE360000 + 0x16AC3000` (ends `0xD4E23000`, before hwfence).
- iidamie/hakios-device-ace6 at `31c961e43d9cef6e04c7d0930211f7b999531fd8`: MIT minimal diagnostic DSC/FDF and PlatformSecLib copied from `uefi/files/ace6Pkg`; GOP reporting and the library-default staging method are adapted from its diagnostic and stage-uefi.py. The 4 MiB HakiOS FD layout is replaced by the public KTM geometry below; none of its generated device facts, payloads or private inputs are used.
- microsoft/mu_basecore at `42d6d889f7c1f27e3226b44074b8a0ffe21cd988`, with its pinned Brotli, libfdt and MipiSysT submodules.
- microsoft/mu_plus at `566cf5c8c2c8adf8e1a337ced1d147bc6246856f` and microsoft/mu_oem_sample at `9292f9254adb94c5e5bb09a370b9662fcd66a953`: package/library defaults required by the pinned Silicium DSC. Their own license files and original source notices apply.

Hardware constants come from the public KTM DSC and memory map: FD `0xA7100000`, size `0x300000`; stack `0xA760D000`, size `0x40000`; GIC distributor `0x16000000`, redistributors `0x16080000`; framebuffer reservation `0xFC800000`, public mode `1272x2800x32`. The installed GOP reports its actual framebuffer size, stride and pixel format. Four GOP video-fill markers occupy the bottom sixteenth of the screen (red, green, blue, white); text uses the upstream framebuffer serial library. PlatformSecLib preserves the bootloader's active display and IOMMU state.

Output: `out/ace6-12g-display.fd`, exactly 3 MiB, at the FD address expected by public KTM BootShim. This build does not package a boot image or include firmware, vendor binaries, device tree snapshots or OS volumes. BootShim and an existing bootloader-initialized display are runtime prerequisites. Compilation and packaging results do not establish hardware boot or display operation; this candidate has no device test result.
