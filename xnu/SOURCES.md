# PLQ110 CPU0 XNU object build

Run **Ace 6 XNU CPU0 objects** on `ace6-xnu`, or run `python3 xnu/build.py` on macOS with Xcode 16.4, CMake and Ninja. Source revisions are in [sources.json](sources.json). The workflow records the hosted image, compiler and SDK versions.

The target source is Apple's `xnu-11417.140.69`, serving D74AP iOS 18.6.2 / 22G100. Objects use `arm64e-apple-ios18.0`; 18.0 is the object deployment minimum. The installed Xcode SDK is a build tool dependency and is not included in artifacts.

The public `macos-156` distribution pairs this exact XNU release with `libplatform-349.140.6`, `libdispatch-1521.140.2` and `AvailabilityVersions-151`. DriverKit headers are generated from this XNU release's public `.iig` definitions by Xcode's IIG. The complete build additionally imports the five published `EXTERNAL_HEADERS/TrustCache` headers from Apple `xnu-8796.141.3`, pinned separately as `TrustCacheHeaders`; the `11417` source omits that directory. This is a compilation dependency and does not establish runtime ABI compatibility.

The full kernel compiles with `IMAGE4_STRIP_AVAILABILITY=1`, the option documented in this release's `EXTERNAL_HEADERS/image4/image4.h` for build environments that import `API_AVAILABLE` definitions. It omits API availability annotations; Image4 validation code is unchanged.

The exact `xnu-11417` patches come from `pubglite55/UniXNU-nuwa@d82fc195e22df547770e56ae16648db91c1be429`. Its `public-entitlements-header.patch` supplies the four public web-browser entitlement name strings and includes the published CoreEntitlements header in `necp_client.c` and `kern_exec.c`, where Apple's private `CodeSignature/Entitlements.h` is absent. `public-entitlements-v2-header.patch` declares two opaque pointer types used by the public interfaces. Entitlement decisions remain unchanged. The selected machine patches guard Apple CPU type/tuning, retain the non-monitor cache entry symbol, and select Apple AMCC source files only for machines declaring that hardware. Patches that supply empty SART/UAT or page-lockdown implementations are not selected.

`PLQ110_CPU0.h` defines a single CPU compilation profile with ARM architectural timer and 64-byte cache-line constants. Its `MASTER.arm64` copy selects the official `nos_arm_asm` and `nos_arm_pmap` sources and leaves Apple implementation-specific CPU counter features unselected, following the exact-version upstream machine recipe. `CPMU_PMC_COUNT=10` sizes XNU's retained counter state; it is not a claim that SM8750 has Apple CPMU hardware. The two XNU header additions select this profile and the corresponding cache-line constants. Runtime GIC addresses, redistributor stride, PSCI conduit and 19.2 MHz timebase belong to the SM8750 device tree; these component archives contain no compiled board addresses. ArmCpu's upstream SMP and sleep code remains present, and this object build does not validate either path.

The build exports XNU headers, runs the official `doconf` / `config` tools, compiles `IOPlatformExpert.cpp`, and replays its actual C++ command for unmodified `ArmCpu.cpp` and `ArmDTPlatform.cpp`. It then compiles `pe_init.c`, `arm_init.c` and `start.s`. The pinned [UniXNU CPU tunables patch](https://github.com/UniXNU/UniXNU/blob/137740473de6ce9026484f69eb3c5d1703cf77ee/patches/xnu/apple-only-cpu-tunables.patch) confines Apple-specific CPU tuning to Apple cores. SM8750 does not use the missing Apple tuning assembly.

All six objects and the `ld -r` link are required for CI success. The resulting `plq110-cpu0-platform.partial.o` is a relocatable `MH_OBJECT`, not a kernel executable. The report lists its members and retains its unresolved symbols.

Apple source objects use XNU's `BUILD_WERROR=0` because Xcode 16.4 reports existing override and unused-variable warnings. The two external components retain `-Wall -Wextra -Werror`; their individual command files list the compatibility warning exceptions.

Artifact `ace6-xnu-11417-cpu0-objects` contains:

- Actual Mach-O `MH_OBJECT` files and the two single-member static archives.
- The separate relocatable partial-link result when the linker accepts the object set.
- Source pins, licenses, compiler commands, build logs and source adaptation diff.
- Mach-O architecture / deployment checks, SHA256 values and unresolved-symbol listings.
- A JSON report of completed objects; a failed compilation stops the build and preserves its log.

Complete XNU linking requires the rest of the kernel objects, a PLQ110 machine layer and the kernel support archives. See [RESULTS.md](RESULTS.md) for the measured build state.

The complete target installs this XNU release's kernel headers, compiles `libdispatch-1521.140.2`'s real `libfirehose_kernel` Xcode target, and force-loads the two platform archives. Its IOKit config table contains the selected `ArmCpu` and `ArmDTPlatform` personalities from the pinned upstream recipe. `NO_MONITOR=1` selects the same absent-Apple-reset-monitor ABI declaration used by Apple's public VMAPPLE and BCM2837 board headers; secondary CPU start remains ArmCpu's PSCI path. This does not enable a page-protection monitor or validate suspend/resume.

Public board reference: `IssacL04/UniXNU-sm8750-common@669bceeaadc298e085f33d393c941eaca9e2c08c`. Component catalog reference: `UniXNU/UniXNU@137740473de6ce9026484f69eb3c5d1703cf77ee`.
