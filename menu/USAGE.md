# PLQ110 RAM menu

The menu is a real GOP screen controlled by the phone's physical buttons. Volume-up and volume-down move the highlight; a released-then-pressed power key selects the highlighted item. It starts with the USB RAM service selected and remains in the menu until a key is pressed.

- **USB RAM service** starts the existing polling DWC3 USB2 service with its 16 MiB UEFI-allocated RAM buffer. Power stops the controller, frees the transfer buffers and RAM window, and returns to the menu. The service can then be entered again. The source-constant USB identity is `2a70:d00d`, serial `ACE6RAM01`.
- **Hardware information** displays the current exception level, MIDR, timer frequency, installed GOP mode/framebuffer and the actual UEFI conventional-memory summary. The 12 GB label identifies the build profile; the EFI map is the firmware's allocatable map rather than a complete physical DRAM inventory. Power returns to the menu.
- **Restart** calls the standard PSCI system reset through the pinned EDK `ResetSystemLib`. The platform and bootloader decide the next boot target.

The USB host commands and deterministic 16 MiB round-trip operation are documented in `USB-USAGE.md`; select USB RAM service before running `roundtrip.py`. The existing five-minute command-idle and thirty-second data-idle limits end the USB session and display its result. Power returns from the result page to the menu. The artifact has no OS payload or OS handoff, and no persistent storage, slot-selection or variable driver is added.

Build with `bash loader/build.sh menu` on Ubuntu 24.04 using clang/llvm/lld 18, make, gcc, g++, nasm, uuid-dev, git and Python 3. Without the `menu` argument, the same script builds the standalone USB Stage1. The `Ace 6 RAM menu` workflow publishes `ace6-12g-menu` with:

- `ace6-12g-menu.fd`: exactly 3,145,728 bytes, FD base `0xA7100000`.
- `BootShim.bin`: the pinned public KTM shim for that exact address and size.
- `ace6-12g-menu.Image.gz`: deterministic gzip of `BootShim.bin + FD` for local Android boot-container assembly.
- `FVMAIN.Fv.txt`, `Guid.xref`, public source/license records, `roundtrip.py` and `SHA256SUMS`.

The gzip kernel blob is separate from an Android boot image. Final container assembly uses the matching local firmware DTB and bootloader handoff. Device-specific inputs and the assembled boot container stay local. The owner confirms the device and this exact image before a RAM-only boot from bootloader fastboot. This build does not issue device commands.

Actions compilation, the exact FD length and gzip assembly are build results. GOP visibility, physical-key input, USB enumeration/roundtrip, menu re-entry and reset behavior require a separate owner-confirmed device run. The upstream smoke result and inherited transport results describe those source revisions, not an on-device result for this menu candidate.
