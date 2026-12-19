# Annibale DRM iOS ARM64e shim

This independent recipe compiles the unmodified public `annibale_drm.c` into a static library for `arm64e-apple-ios18.6`, then links a small program that opens the actual Annibale DRM device using iOS IOKit. The program is linked and is not executed by this workflow.

All build inputs are public and pinned in `build.py`: Annibale userland `cde2c822`, Mesa `85fda3b3`, Apple IOKitUser `7f351770`, and Apple XNU headers `43a90889`. The compiler and SDK come from Xcode 16.4 on the GitHub macOS runner. Public Apple IOKit declarations are supplied as headers; their implementations resolve to the actual iOS frameworks at link time. No replacement IOKit implementation is supplied.

```sh
DEVELOPER_DIR=/Applications/Xcode_16.4.app/Contents/Developer \
python3 ace6-drm/build.py --out /absolute/path/ace6-drm-out
```

The artifact contains the ARM64e object and archive, the link-only executable, public source and headers with their licenses, input SHA-256 records, command output, SDK inventory, and a separate target/link report. It contains no Apple SDK files, firmware, device data, or private project input. It does not build Mesa or any graphics compiler.

The recipe is BSD-2-Clause-Patent. The shim retains its upstream MIT license; the Mesa DRM headers retain their embedded licenses; Apple IOKitUser and XNU declarations retain APSL 2.0. Full upstream license texts are fetched alongside the source into `licenses/` in the build artifact.
