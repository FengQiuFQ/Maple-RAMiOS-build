# CPU0 full-build result — 2026-12-19

Run [50485457687](https://github.com/FengQiuFQ/Maple-RAMiOS-build/actions/runs/50485457687), commit `02af056b711f8caf0c0ac782166358f82598321e`, passed the arm64e RELEASE build with the D74AP void initializer using the actual MAC registration result. The unstripped no-CTF executable has 16,858,248 bytes, SHA-256 `8ac8a41cfc0d10322d307fece5e27453aab15f64f33ac6e61fe9c338667ec5c8`, entry `0xfffffff007306488`, zero undefined symbols, chained fixups and split-segment relocation data. It contains no Apple device collection, system volume or GPU firmware.

Run [50480240293](https://github.com/FengQiuFQ/Maple-RAMiOS-build/actions/runs/50480240293), commit `05d281cfba2f15ed7d498197db031b467095d551`, passed the complete arm64e RELEASE build and export checks. The unstripped no-CTF executable is 16,840,952 bytes, SHA-256 `924dfdee131329927ddf266fed2a6b0894abe7bc5341705b84ec4e5fc9273bcd`. It contains chained fixups and split-segment relocation data. Its link-time entry is `0xfffffff007306488`. This is an input for local prelink, not an on-device result.

Run `50476515301`, source `e37a142631535fde1d21126e2e22109c5621be26`, completed at 10:34 UTC and retained all three real executable variants. The collector completed every Mach-O audit, then reported the unchanged `make all` export-set failure. Local parsing matched all sizes and hashes, confirmed zero undefined symbols, and found identical `__TEXT_EXEC` bytes across all three variants and the previous run.

| Executable variant | Bytes | SHA256 | Symbols | Virtual image span |
|---|---:|---|---:|---|
| `mach.development.plq110_cpu0` | 17237976 | `5424aaae44f09f2ca7a68051fd48582e22576184d517ee2cfecaa6950ae2a931` | 81213 | `0x1148000` |
| `mach.development.plq110_cpu0.unstripped` | 23535752 | `bd762aa4fb31c200f64c3a1c5f5e4418420b84ab3cb8b733465c8934b4704c27` | 306676 | `0x1748000` |
| `mach.development.plq110_cpu0.unstripped.noctf` | 23535752 | `bd762aa4fb31c200f64c3a1c5f5e4418420b84ab3cb8b733465c8934b4704c27` | 306676 | `0x1748000` |

All three use arm64 `MH_EXECUTE`, virtual base `0xfffffff007004000`, and `__start` / ARM64 thread entry `0xfffffff007470488`. The two unstripped variants have a larger `__LINKEDIT` mapping. Load segments by their own virtual addresses and sizes, not by file length or a zero-length prelink placeholder. The runtime instruction segment is identical to run `50475797969`; these are separate build files with distinct file hashes. Retrieve the complete artifact with the same download command below, replacing its run number with `50476515301`.

Run `50475797969`, source `1bd1957b0f89e695dad9f02b71ace22ab753abdb`, linked the complete CPU0 kernel at 10:26 UTC. The seven link symbols from the prior run are resolved by the published UBSan minimal runtime and the normal machine interfaces.

| Actual executable | Bytes | SHA256 | ARM64 thread entry |
|---|---:|---|---|
| `mach.development.plq110_cpu0` | 17237976 | `9ca0f2d571e538eec4fde86f8cd8ecfde068c3ffae1f207efef85bbee6161e20` | `0xfffffff007470488` |

The downloaded file was independently parsed as arm64 `MH_EXECUTE`, with 81,213 symbols and zero undefined symbols. Its entry lies in `__TEXT_EXEC`; `__TEXT` starts at `0xfffffff007004000`. It has no `LC_DYLD_CHAINED_FIXUPS` or `LC_LOAD_DYLINKER`, and its `__thread_starts` section has size zero. Nonzero-slide execution has not been measured. Its version banner is Darwin 24.6.0; its public source is the pinned XNU 11417.140.69. This plain arm64 CPU0 result does not establish D74AP arm64e userspace compatibility.

The official build linked `.unstripped.noctf`, generated its dSYM, stripped the final executable and emitted its static archive. `make all` then returned 2 because `check_all_exports` and `Private.symbolset` list unavailable Apple-only IOMMU/UAT and private Tightbeam exports. No empty implementations or symbol-check omissions were added. The collector preserved the audited final executable, then stopped when the prefix glob reached the dSYM directory. The next revision filters that observed directory from file collection so the unstripped executables are retained too. CI remains failed for the actual export-set errors; no image-package, device-boot or interaction result is claimed.

Retrieve with `gh run download 50475797969 --repo FengQiuFQ/Maple-RAMiOS-build --name ace6-xnu-11417-cpu0-arm64 --dir out-arm64`. The artifact includes the real kernel, its load commands and undefined-symbol audit, the six objects, component/runtime archives, source pins and full build log.

Run `50474691113`, source `05a1ae6a68de37c3fde2a72262914aa9ceae14d0`, completed at 10:14 UTC. All XNU sources and the real pthread-536 archive compiled. The official final link reached `mach.development.plq110_cpu0.unstripped.noctf` and stopped with seven missing symbols: the five UBSan minimal signed-overflow handlers, `arm64_platform_sleep_hook`, and `pmap_pending_preemption`. The pthread archive is 58,592 bytes, SHA256 `e46f740703b505db1950524caf524bfb3835da73312acfcd444f198de067bcb0`. No complete executable was emitted. The next revision selects XNU's published minimal runtime and connects the normal machine interfaces.

Run `50473905887`, source `24162458218837a8c6434cef80b6f68bac817904`, completed at 10:06 UTC. All six arm64 objects and their relocatable platform link compiled with the source-level console markers. Generated `assym.s` records `PGBYTES=4096`, `BOOTSTRAP_TABLE_BYTES=65536`, and video base/rowbytes/height offsets `40/56/72`. The whole compile reported five errors, all in public `pmap.c`: a missing panic-diagnostic helper, the missing forward declaration of a later static function, and two private CS helpers parsed outside their caller conditions. No complete executable was linked. The next revision addresses those exact compile boundaries and builds the real pthread-536 provider.

Run `50472647952`, source `7a4f9544aa8ac3dacd5dac8ebcb98232c510bc01`, completed both independent architectures on 2026-12-19 at 09:52 UTC. Neither produced a complete kernel executable.

- Both arm64 and arm64e compiled six real objects, including `start.o`, built `libArmCpu.a`, `libArmDTPlatform.a` and the real `libfirehose_kernel.a`, and passed their relocatable platform links.
- Local checks matched every reported object/archive size and SHA256. Each partial link remains `MH_OBJECT` with 444 undefined symbols.
- arm64 reached the public pmap implementation and stopped at the absent `arm64/ppl/sart.h` include. Its BSD file list completed.
- arm64e stopped on absent matching PAC/JOP machine definitions in `osfmk/arm64/status.c` and `bsd/dev/arm64/sysctl.c`. This configuration remains available in its separate artifact.

| Artifact | Bytes | SHA256 |
|---|---:|---|
| arm64 `libfirehose_kernel.a` | 38320 | `94851b155ae06e99860dd24207b0611c390a4be1c1a7854e150cc18b9fe21ebf` |
| arm64 `plq110-cpu0-platform.partial.o` | 308112 | `bf854efd8dc082e41fc43a5718f5c3cf7c6fa6a757e8af4042f8f2de52301f1e` |
| arm64e `libfirehose_kernel.a` | 37984 | `72cf2d6a90e211fc86064073310eed03ebf4d83d7017a2d0ec11526513f1ce2e` |

Retrieve the two artifacts with `gh run download 50472647952 --repo FengQiuFQ/Maple-RAMiOS-build --name ace6-xnu-11417-cpu0-arm64 --dir out-arm64` and the corresponding `ace6-xnu-11417-cpu0-arm64e` name.

The next source revision selects arm64 only, adds the sixteen-page 4 KiB startup pool and source-level video checkpoints, and compiles the Apple DMA bootstrap under its published hardware selectors. Its result must be read from that revision's own Actions report. This branch has no image-package, device-boot or interaction result.

## Historical five-object result

- Build source: `3175af1e016d43557a613a6ef3f2266327832df6`, branch `ace6-xnu`.
- [Actions run 50457289926](https://github.com/FengQiuFQ/Maple-RAMiOS-build/actions/runs/50457289926): success, job duration 59 seconds, 2026-12-19 06:59–07:00 UTC.
- Host: `macos15`, image `20261215.0602.1`, ARM64, Xcode 16.4 / Apple clang 17.0.0 (`clang-1700.0.13.5`). Build SDK: iPhoneOS 18.5.
- All five successful source objects and the partial link are Mach-O `MH_OBJECT`, CPU subtype `arm64e`, platform iOS, minimum deployment 18.0. The intended system is D74AP iOS 18.6.2 / 22G100; runtime compatibility has not been measured.
- Downloaded artifacts were checked locally against every listed size and SHA256 and against the Mach-O / archive headers.

## Actual outputs

| Artifact | Bytes | SHA256 |
|---|---:|---|
| `ArmCpu.o` | 288488 | `b74f270fb62d622abf075b00668b03cd60ce180d639f829a0020fdf58fcb5a2a` |
| `libArmCpu.a` | 291280 | `db8f1c98908b74314904280fced6417114b5c500183c7f089f65f80e2a7ec0e9` |
| `ArmDTPlatform.o` | 200872 | `b44a75d469e248fe3bb62fa9848546d1add98259e0155dd6ff8aaca7142f005d` |
| `libArmDTPlatform.a` | 202408 | `1ab2d7ed8bd346c2158a4344d747f4db59c7648b2beed30f1b10d7b40decb343` |
| `IOPlatformExpert.o` | 466104 | `b2f6d8192db187de7f815cc4f4ed514a46f27bd63e42827011e6d64ab3334d0a` |
| `pe_init.o` | 144456 | `23c70fc2f3af9bdfe8cd2dc06636b9b16ef1103fbe473de40e110cc88339999e` |
| `arm_init.o` | 129832 | `af6f499f9d71e7fd0273b7a9bd5f333d6dc27ade9405bead3fb0aad96e8eab2e` |
| `plq110-cpu0-platform.partial.o` | 308864 | `177ff81c7b0a98a3734bb0b4577a3931b19d2f8e20bda9b9bca30eeed1e7aa31` |

The static archives each contain their corresponding single object. `ArmCpu.cpp` and `ArmDTPlatform.cpp` are unmodified pinned sources. ArmCpu emits three sign-conversion warnings; the log retains them. Apple source objects retain their upstream warnings under `BUILD_WERROR=0`.

## Entry assembly and link state

`GENASSYM` completed from the official `osfmk/arm64/genassym.c`. The subsequent real `start.s` assembly stopped at:

```text
osfmk/arm64/start.s:36:10: fatal error: 'arm64/tunables/tunables.s' file not found
```

That include is absent from the pinned official public XNU tree. No `start.o` was emitted. The error and the complete make invocation are in `start.o.log`.

The five successful objects passed `ld -r`. Its output is a **relocatable partial link**, with **443 unresolved symbols** listed in `plq110-cpu0-platform.partial.o.undefined.txt`. Examples include `_LowResetVectorBase`, `_kernel_thread_start`, `_rtclock_intr`, `_ml_processor_register`, the IOKit/libkern class implementations, and the original `_configure_misc_apple_regs` / `_configure_timer_apple_regs` calls. Resolving these requires the remaining real startup, scheduler, VM, IOKit and machine-layer implementation, plus the kernel support archives. No stubs or fabricated symbol providers were added.

There is no complete kernel executable, kernel collection, image packaging, hardware boot or interaction result from this build. No device, partition or slot was accessed.

## Retrieve

```sh
gh run download 50457289926 --repo FengQiuFQ/Maple-RAMiOS-build \
  --name ace6-xnu-11417-cpu0-objects --dir xnu/out/verified-50457289926
```

The artifact includes `report.json`, source pins, actual compiler commands for both components, make arguments and logs, architecture/deployment listings, unresolved-symbol reports, the CPU0 profile, source adaptations and licenses. Build inputs and the public-source workflow are described in [SOURCES.md](SOURCES.md).
