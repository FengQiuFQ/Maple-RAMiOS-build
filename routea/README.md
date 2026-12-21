# A830 Turnip for iOS 18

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

Run in a fresh output directory on macOS with Xcode 16.4 and the iPhoneOS SDK:

```sh
DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer \
python3 -B routea/build.py --out routea-out
```

The output is a Turnip library and its build record. A built library is not a
qualified Metal plugin, deployed system component or hardware rendering result.
IOSurface import, the Metal frontend, deployment and actual GPU completion must
be paired and verified separately before enabling the full path.
