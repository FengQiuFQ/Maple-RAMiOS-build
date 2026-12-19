# PLQ110 CPU0 XNU source build

Run **Ace 6 XNU CPU0 complete build** on `ace6-xnu`, or run `python3 xnu/build.py` on macOS with Xcode 16.4, CMake and Ninja. Source revisions are in [sources.json](sources.json). The workflow records the hosted image, compiler and SDK versions.

The target source is Apple's `xnu-11417.140.69`, serving D74AP iOS 18.6.2 / 22G100. `XNU_ARCH=arm64` currently builds the independent CPU0 entry target. The separate `arm64e` result is retained in run `50472647952`; that configuration lacks the matching PAC/JOP machine interfaces. The plain arm64 target does not establish compatibility with D74AP arm64e userspace. 18.0 is the object deployment minimum. The installed Xcode SDK is a build tool dependency and is not included in artifacts.

The public `macos-156` distribution pairs this exact XNU release with `libplatform-349.140.6`, `libdispatch-1521.140.2` and `AvailabilityVersions-151`. DriverKit headers are generated from this XNU release's public `.iig` definitions by Xcode's IIG. The complete build additionally imports the five published `EXTERNAL_HEADERS/TrustCache` headers from Apple `xnu-8796.141.3`, pinned separately as `TrustCacheHeaders`; the `11417` source omits that directory. This is a compilation dependency and does not establish runtime ABI compatibility.

The full kernel compiles with `IMAGE4_STRIP_AVAILABILITY=1`, the option documented in this release's `EXTERNAL_HEADERS/image4/image4.h` for build environments that import `API_AVAILABLE` definitions. It omits API availability annotations; Image4 validation code is unchanged.

The exact `xnu-11417` patches come from `pubglite55/UniXNU-nuwa@d82fc195e22df547770e56ae16648db91c1be429`. Its `public-entitlements-header.patch` supplies the four public web-browser entitlement name strings and includes the published CoreEntitlements header in `necp_client.c` and `kern_exec.c`, where Apple's private `CodeSignature/Entitlements.h` is absent. `public-entitlements-v2-header.patch` declares two opaque pointer types used by the public interfaces. Entitlement decisions remain unchanged. The selected machine patches guard Apple CPU type/tuning, retain the non-monitor cache entry symbol, and select Apple AMCC source files only for machines declaring that hardware. Patches that supply empty SART/UAT or page-lockdown implementations are not selected.

`PLQ110_CPU0.h` defines a single CPU compilation profile with ARM architectural timer and 64-byte cache-line constants. Its `MASTER.arm64` copy selects the official `nos_arm_asm` and `nos_arm_pmap` sources and leaves Apple implementation-specific CPU counter features unselected, following the exact-version upstream machine recipe. `CPMU_PMC_COUNT=10` sizes XNU's retained counter state; it is not a claim that SM8750 has Apple CPMU hardware. The two XNU header additions select this profile and the corresponding cache-line constants. Runtime GIC addresses, redistributor stride, PSCI conduit and 19.2 MHz timebase belong to the SM8750 device tree; these component archives contain no compiled board addresses. ArmCpu's upstream SMP and sleep code remains present, and this object build does not validate either path.

The build exports XNU headers, runs the official `doconf` / `config` tools, compiles `IOPlatformExpert.cpp`, and replays its actual C++ command for unmodified `ArmCpu.cpp` and `ArmDTPlatform.cpp`. It then compiles `pe_init.c`, `arm_init.c` and `start.s`. The pinned [UniXNU CPU tunables patch](https://github.com/UniXNU/UniXNU/blob/137740473de6ce9026484f69eb3c5d1703cf77ee/patches/xnu/apple-only-cpu-tunables.patch) confines Apple-specific CPU tuning to Apple cores. SM8750 does not use the missing Apple tuning assembly.

All six objects, the `ld -r` link and a complete official `make all` kernel are required for CI success. The intermediate `plq110-cpu0-platform.partial.o` is a relocatable `MH_OBJECT`, not a kernel executable. The report lists its members and retains its unresolved symbols.

Apple source objects use XNU's `BUILD_WERROR=0` because Xcode 16.4 reports existing override and unused-variable warnings. The two external components retain `-Wall -Wextra -Werror`; their individual command files list the compatibility warning exceptions.

Artifact `ace6-xnu-11417-cpu0-arm64` contains:

- Actual Mach-O `MH_OBJECT` files and the two single-member static archives.
- The separate relocatable partial-link result when the linker accepts the object set.
- Source pins, licenses, compiler commands, build logs and source adaptation diff.
- Mach-O architecture / deployment checks, SHA256 values and unresolved-symbol listings.
- A JSON report of completed objects; a failed compilation stops the build and preserves its log.

Complete XNU linking requires the rest of the kernel objects, a PLQ110 machine layer and the kernel support archives. See [RESULTS.md](RESULTS.md) for the measured build state.

The complete target installs this XNU release's kernel headers, compiles `libdispatch-1521.140.2`'s real `libfirehose_kernel` Xcode target, and force-loads the two platform archives. Its IOKit config table contains the selected `ArmCpu` and `ArmDTPlatform` personalities from the pinned upstream recipe. `NO_MONITOR=1` selects the same absent-Apple-reset-monitor ABI declaration used by Apple's public VMAPPLE and BCM2837 board headers; secondary CPU start remains ArmCpu's PSCI path. This does not enable a page-protection monitor or validate suspend/resume.

Public board reference: `IssacL04/UniXNU-sm8750-common@669bceeaadc298e085f33d393c941eaca9e2c08c`. Component catalog reference: `UniXNU/UniXNU@137740473de6ce9026484f69eb3c5d1703cf77ee`.

The 4 KiB entry uses Nuwa's exact-version `native-4k-bootstrap-capacity` patch: the non-Apple pool has sixteen pages for a 6 GiB window, the generated assembly records its full byte count, and the startup code clears that complete pool. The separate eight-GiB profile is not selected. `zzx-pmap-sync-64bit-pa` widens physical page numbers before shifting; `native-at-par-sync` supplies the architectural synchronization before reading a translation result. The SART and UAT headers and bootstrap calls are compiled only under their existing `XNU_MONITOR_ANS2_SART` / `XNU_MONITOR_UAT_PPL` hardware conditions. No replacement implementations are supplied.

[early-console.patch](early-console.patch) derives the video offsets with `offsetof(boot_args, Video.*)`. The single-CPU target writes a blue marker at cold entry, a magenta marker before enabling the MMU and a green marker through the video console's native mapping. Subsequent text uses XNU's existing console implementation. `assym.s` is retained for inspection of the actual page size and boot-argument offsets. A marker before the MMU write does not establish completion of that write. Console diagnostics use `debug=0x8 -enable_kprintf_spam` in the local loader command line.

The kernel is linked with Apple's official static ARM64 kernel flags. The collector rejects `LC_DYLD_CHAINED_FIXUPS` and `LC_LOAD_DYLINKER`, and records the full load commands and undefined-symbol listing before accepting a standalone `MH_EXECUTE` result. `make -k all` retains all encountered compilation errors in one run; it remains a failing command if any required source or link step fails.

The pthread provider uses Apple's published `libpthread-536@1ebf56b3a702df53213c2996e5e128a535d2577e`. [build-pthread.py](build-pthread.py) builds its three real kernel C sources against the installed XNU headers, applies the pinned UniXNU `explicit-kernel-address.patch`, and isolates the two known static-link global collisions. A fourth object calls the original `pthread_start` registration at `EARLY_BOOT/SECOND`. The final kernel force-loads the complete archive; the component report does not claim a runtime registration result. XNU's default `-lcc_kext` remains the Apple clang compiler runtime and is distinct from a corecrypto runtime provider.

The public pmap adaptation adds the missing forward declaration of the existing `pmap_phys_write_disable` implementation, prints the raw IOMMU PTE in an existing panic diagnostic, and compiles the two private CS lockdown helpers under the same `PMAP_CS_PPL_MONITOR || PMAP_CS_INCLUDE_CODE_SIGNING` conditions as their callers. The original read-only mapping update, panic conditions and enabled-monitor implementations are retained.
