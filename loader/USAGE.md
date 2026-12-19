# PLQ110 USB RAM Stage1

The cloud artifact contains a real polling DWC3 USB2 device service. The implemented host commands are `getvar:version`, `getvar:product`, `getvar:serialno`, `getvar:max-download-size`, `download`, `getvar:ram-bytes`, `getvar:ram-crc32` and `upload`. It receives one complete blob of up to 16 MiB in UEFI-allocated RAM and can return the whole blob to the host. The USB identity is the upstream fixture VID/PID `2a70:d00d`, serial `ACE6RAM01`; this serial is a source constant, not a phone identifier.

The FD reuses the public 12 GB KTM map: base `0xA7100000`, size `0x300000`, DXE heap `0xBE360000 + 0x16AC3000`. It does not add high DRAM banks. Before USB service it reports the actual EFI conventional-memory descriptors: segment count, total free bytes, largest contiguous descriptor and any allocatable range above 4 GiB. EFI descriptors describe memory advertised to UEFI, not the full physical RAM installed in the phone.

Build with `bash loader/build.sh` on Ubuntu 24.04, with clang/llvm/lld 18, make, gcc, g++, nasm, uuid-dev, git and Python 3. Download the `ace6-12g-usb-stage1` Actions artifact. It includes:

- `ace6-12g-usb-stage1.fd`: 3 MiB firmware volume.
- `BootShim.bin`: public KTM shim configured for that exact FD address and size.
- `ace6-12g-usb-stage1.Image.gz`: gzip of `BootShim.bin + FD`, ready for local Android boot-container assembly.
- `FVMAIN.Fv.txt` and `Guid.xref`: built module evidence, plus licenses and hashes.

The kernel blob is not an Android boot image. Final boot-container assembly needs the separate, matching local firmware DTB and the board's bootloader handoff. A running fastbootd instance does not execute UEFI firmware. Enter bootloader fastboot before an owner-confirmed RAM boot of the assembled image. Keep device-specific inputs and the assembled boot container local. This project does not issue phone commands or flash a partition.

Once Stage1 is booted, its display should show `EFI ALLOCATABLE MAP`, `USB RAM ALLOC ... status=Success` and `ACE6 USB RAM SERVICE READY; serial=ACE6RAM01 max=01000000`. Clock, PHY and inherited stream-mapping status are reported if initialization stops. The inherited clock/power/PHY state and a USB stream with address identity are prerequisites. The code does not program GCC clock rates, external PHY state, or SMMU mappings. It does perform the upstream DWC3 controller reset and QSCRATCH USB2 session setup.

With AOSP fastboot available on the host, run the functional round trip only after the Stage1 service appears:

```powershell
python roundtrip.py --fastboot C:\path\to\fastboot.exe --output .\usb-roundtrip
```

The script creates a deterministic 16 MiB probe with a distinct counter in every 4 KiB block, sends it with `fastboot stage`, checks the RAM byte count and CRC32, reads all bytes with `fastboot get_staged`, and compares the returned SHA256. The acceptance line is `RAM ROUNDTRIP PASS ...`. Probe and returned bytes stay in the specified local directory. Windows uses the upstream WinUSB descriptor and the standard AOSP fastboot interface GUID. This profile has no OS handoff, menu, storage, flash, erase, slot or reset command. Restart using the phone's hardware keys. An idle service stops after the upstream five-minute command timeout.

Compilation and gzip assembly are separate from on-device results. No phone boot, USB enumeration or transfer has been executed for this candidate. The upstream V38 hardware result is evidence for the transport design, not for this changed heap-backed profile.
