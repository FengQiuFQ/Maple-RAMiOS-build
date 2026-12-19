# PLQ110 resident loader and Android handoff

Run `bash resident/build.sh` on a clean Ubuntu 24.04 checkout with the dependencies listed in the workflow. The build uses public inputs only.

- `ace6-12g-handoff.fd` uses the [standalone Mu package](../diagnostic/SOURCES.md) with a UFSHCI mapping and a GOP-triggered launcher for `return-a.efi`. Pack the local `AC6TREE1` record (8-byte magic, little-endian u32 length and CRC32, ADT bytes) in the 16 KiB at FD offset 0x2fb000, followed by the 4096-byte `AC6SLOT1` record. An unpopulated slot page cannot select Android.
- Stage the upstream `HighRam_MapOnly` row and `OsHighWindow` routine from the pinned PLQ110 sources. The application selects Android A for the next boot before copying the local ADT to the first page, both sides of the bank boundary, and the last 16 KiB of the 6 GiB allocation. The screen reports mapped range and readback CRC after cache maintenance.
- `return-a.efi` uses the PLQ110 controller and primary/backup GPT parser directly. It requires Boot LUN 2 and a single loader on B. Power or ten seconds selects Android A, and volume shows the EL, GOP mode and EFI free memory. The return path writes only verified GPT windows and the UFS boot selector. Only paired partition types and the slot attribute byte are reconstructed from the known A profile. Both full table CRCs and header CRCs must match before selection. The loader reads both copies back before selecting Boot LUN 1. No XNU, Darwin volumes, USB commands or boot partition updates are used in this entry.
- `ace6-slots` is the Android ARM64 reader. Give it the locally generated 2200-byte A profile as its sole argument. It opens LUN 0 and 4 read-only, checks both GPT copies, compares the upstream GUID algorithm with the profile in memory, and identifies boot headers. Its results describe the running Android system only.

## Full upstream component

Build the [Ace 6 port](https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110/tree/89072c191cee1c3472084d6248ee64d522401175) using its own `tools/ace6/mac/local/k90_loader_candidate.py` under Ubuntu 24.04 / LLVM 18. This generates the PLQ110-specific implementation from the K90 base, including its v4 loader identification, physical buttons, UFS interface and Android return path. The source and license pins accompany the EFI artifact.

`loader-candidate.efi` is an ARM64 EFI **application**, not a Mu firmware volume or a boot partition image. Its upstream OS profile is 23G90. It expects the upstream BDS, XNUP payload and reserved memory layout. Unlike the separate RAM diagnostic, the resident application includes persistent slot and storage operations. The build does not run it, select a slot, access a phone or package vendor files.

The generated `slot_choice.h` is included for comparing the actual detector with local boot headers. A positive identification does not establish whether a bootloader accepts an image or whether a slot switch works.
