# PLQ110 CPU0 XNU object build

Run **Ace 6 XNU CPU0 objects** on `ace6-xnu`, or run `python3 xnu/build.py` on macOS with Xcode 16.4, CMake and Ninja. Source revisions are in [sources.json](sources.json). The workflow records the hosted image, compiler and SDK versions.

The target source is Apple's `xnu-11417.140.69`, serving D74AP iOS 18.6.2 / 22G100. Objects use `arm64e-apple-ios18.0`; 18.0 is the object deployment minimum. The installed Xcode SDK is a build tool dependency and is not included in artifacts.

The public `macos-156` distribution pairs this exact XNU release with `libplatform-349.140.6`, `libdispatch-1521.140.2` and `AvailabilityVersions-151`. DriverKit headers are generated from this XNU release's public `.iig` definitions by Xcode's IIG. No older XNU headers are needed for this build.

`PLQ110_CPU0.h` defines a single CPU compilation profile with ARM architectural timer and 64-byte cache-line constants. The original `MASTER.arm64` selects kernel features; its CPU0 copy adds only `ARM_EXTRAS_BASE = [ nos_arm_asm ]` to select the official assembly sources. The two XNU header additions select this profile and the corresponding cache-line constants. Runtime GIC addresses, redistributor stride, PSCI conduit and 19.2 MHz timebase belong to the SM8750 device tree; these component archives contain no compiled board addresses. ArmCpu's upstream SMP and sleep code remains present, and this object build does not validate either path.

The build exports real XNU headers, runs the official `doconf` / `config` tools, compiles `IOPlatformExpert.cpp`, and replays its actual C++ command for unmodified `ArmCpu.cpp` and `ArmDTPlatform.cpp`. It then attempts `pe_init.c`, `arm_init.c` and `start.s` separately, retaining each result and log.

Successful objects are passed to `ld -r`. The resulting `plq110-cpu0-platform.partial.o` is a relocatable `MH_OBJECT`, not a kernel executable. The report lists its members and retains its unresolved symbols; a failed partial link has its own status and log.

Apple source objects use XNU's `BUILD_WERROR=0` because Xcode 16.4 reports existing override and unused-variable warnings. The two external components retain `-Wall -Wextra -Werror`; their individual command files list the compatibility warning exceptions.

Artifact `ace6-xnu-11417-cpu0-objects` contains:

- Actual Mach-O `MH_OBJECT` files and the two single-member static archives.
- The separate relocatable partial-link result when the linker accepts the object set.
- Source pins, licenses, compiler commands, build logs and source adaptation diff.
- Mach-O architecture / deployment checks, SHA256 values and unresolved-symbol listings.
- A JSON report that distinguishes successful and failed entry-object attempts.

These artifacts are component compilation results. Complete XNU linking requires the missing startup-assembly input, the rest of the kernel objects, a PLQ110 machine layer and the kernel support archives. A loadable kernel, kernel collection, boot image, OS image and device validation are later deliverables. Exact verified outputs and the startup-assembly failure are recorded in [RESULTS.md](RESULTS.md).

Public board reference: `IssacL04/UniXNU-sm8750-common@669bceeaadc298e085f33d393c941eaca9e2c08c`. Component catalog reference: `UniXNU/UniXNU@137740473de6ce9026484f69eb3c5d1703cf77ee`.
