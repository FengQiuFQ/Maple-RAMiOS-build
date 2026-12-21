# A830 Route A for iOS 18

The same workflow also compiles `routea-iosurface-event-probe`, a separately
invoked normal Metal API check. Its `probe_only` input compiles just that check
without rebuilding Turnip or the bundle. The executable uses
`MTLCreateSystemDefaultDevice`, a 1272 x 2800 BGRA IOSurface, and a GPU signal /
host release in the middle of a command buffer. It checks original-alias CPU
reads of a GPU clear, then GPU reads of CPU writes, before whole-buffer
completion. CPU writes made after the second signal must also survive final
completion. It returns a JSON receipt and a nonzero exit status on failure.
The build never installs or runs it. It is a separate artifact and does not
add members to the six-file component installation.

This job builds Mesa's MSM KMD with the public Annibale user DRM bridge for
`arm64e-apple-ios18.0`. It takes no firmware, device identifiers, system images,
device logs or private source as input. `build.py` records every source revision,
patch digest, shim digest, compiler and output digest.

Public source inputs:

- Mesa `85fda3b36405bcaea8bffc64aa4f2651dc90770d`, mirrored by `chaotic-cx/mesa-mirror`.
- `iidamie/hackios-xnu-userland` `cde2c82209311da20afe65b4e696e3c9ab20a9f7`,
  `tools/mesa/annibale-drm/{annibale_drm.c,xf86drm.h}`.

The source patches adapt Darwin compilation and memory mapping, pair the
map/unmap operations, keep absolute fence deadlines in the kernel's clock domain,
and wait for completed input dependencies before submitting to another queue.
The A830 ID is already in this Mesa revision. Buffer addresses remain allocated
by the existing kernel; this build does not enable a new hardware coherency mode.
The Metal runtime creates its Vulkan instance without presentation. This build
therefore omits Mesa WSI; the original CA/IOMFB path submits completed IOSurfaces.
The fixed Turnip revision waits on `timeline_cond` only in its KGSL KMD. Its
monotonic condition-variable clock setup is therefore built only with KGSL;
the MSM KMD keeps its original syncobj and fence waits. This avoids calling
`pthread_condattr_setclock`, which the iOS SDK does not declare, without
changing the clock domain of an active timed wait.

Darwin's linker still requires explicit resolution for undefined weak imports.
The build first compiles the actual link inputs, then reads their Mach-O symbols.
Only undefined weak references from Mesa's generated entrypoint objects may enter
the `-U` response file. Any symbol defined by an input, or required by a strong
reference in any input, is excluded. Missing required implementations therefore
remain link errors. The artifact records the symbol inputs and exact optional
list; there is no global undefined-symbol relaxation.

Run in a fresh output directory on macOS with Xcode 16.4 and the iPhoneOS SDK:

```sh
DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer \
python3 -B routea/build.py --out routea-out
```

The output is a Turnip library and its build record. A built library is not a
qualified Metal plugin, deployed system component or hardware rendering result.
IOSurface import, the Metal frontend, deployment and actual GPU completion must
be paired and verified separately before enabling the full path.

The PLQ110 client recipe carries the fixed Ace6T-compatible iOS 18 pipeline
library function lookup, de-duplicates AIR definitions in stitching request 14,
and dispatches the seven callback-form pipeline creation APIs through two serial
compile lanes. Completion callbacks run on the existing user-initiated GCD
executor. Synchronous APIs and the original display owner are unchanged.

The dependent `bundle` job uses the public source revisions pinned in `bundle.py`
and the Turnip artifact from the same workflow run. It compiles the production
frontend objects before the Rust archive, preserves the arm64e/PAC build steps,
and packages the complete bundle, publish marker, signature hashes and build
record. The runtime patches follow the original fifteen public translator patches.
They admit the real noncoherent host-memory type and implement mapped-memory
flush/invalidate; the KMD also maintains the original IOSurface client alias.
The production access set covers bound resources, `useResource`, `useHeap` and
runtime copies independently of the bounded diagnostic manifest. A real GPU
event boundary acquires the earlier imported-allocation generations before its
value is exposed to the CPU. A host event release flushes the following segment's
imports before submission. Copied-texture seed decisions run when that segment
is ready, after its host waits, so a CPU ownership transition keeps the actual
upload. Final command retirement uses the same generations before publishing
its status and handlers; acquiring a generation again performs no invalidation.
The frontend leaves this handoff to the runtime. No hardware coherency capability
is invented.

```sh
python3 -B routea/bundle.py \
  --turnip routea-out/libvulkan_freedreno.dylib \
  --turnip-record routea-out/turnip-build.json --out bundle-out
```

The bundle job does not install a LaunchDaemon or change a signature or mount
authorization policy. Deployment through the system's accepted interface and
same-build hardware rendering remain separate qualification steps. Intermediate
shared-event handoff and final retirement are checked by the separate probe; a
successful build does not record that probe as executed. `bundle-build.json`
records the normal host `codesign --verify --strict` command, exit code, stdout
and stderr separately from target policy acceptance.

The iOS 18 frontend also recognizes the 22G100 CameraUI/RenderBox `archive.metallib`
as an Apple GPU Mach-O cache. Route A never feeds that native GPU image into the
portable archive reader. The exact RenderBox archive reports its explicit
incompatibility so RenderBox can use its shader library; other Apple GPU Mach-O
`.metallib` inputs use an empty cache. Other native archive files and I/O errors
retain the bridge's normal error path.
