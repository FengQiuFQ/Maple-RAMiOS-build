#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the unmodified public Annibale DRM shim for ARM64e iOS 18.6."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess
import urllib.request

PINS = {
    "annibale": ("iidamie/hackios-xnu-userland", "cde2c82209311da20afe65b4e696e3c9ab20a9f7"),
    "mesa": ("chaotic-cx/mesa-mirror", "85fda3b36405bcaea8bffc64aa4f2651dc90770d"),
    "iokit_user": ("apple-oss-distributions/IOKitUser", "7f351770710d3b93bcd894244d3824bcf2631afd"),
    "xnu_headers": ("apple-oss-distributions/xnu", "43a90889846e00bfb5cf1d255cdc0a701a1e05a4"),
}
INPUTS = {
    "src/annibale_drm.c": ("annibale", "tools/mesa/annibale-drm/annibale_drm.c"),
    "include/xf86drm.h": ("annibale", "tools/mesa/annibale-drm/xf86drm.h"),
    "licenses/annibale-MIT.txt": ("annibale", "licenses/K90-userland.LICENSE"),
    "include/drm-uapi/drm.h": ("mesa", "include/drm-uapi/drm.h"),
    "include/drm-uapi/drm_mode.h": ("mesa", "include/drm-uapi/drm_mode.h"),
    "include/drm-uapi/msm_drm.h": ("mesa", "include/drm-uapi/msm_drm.h"),
    "licenses/mesa-license.rst": ("mesa", "docs/license.rst"),
    "include/IOKit/IOKitLib.h": ("iokit_user", "IOKitLib.h"),
    "licenses/IOKitUser-APSL.txt": ("iokit_user", "APPLE_LICENSE"),
    "include/IOKit/IOTypes.h": ("xnu_headers", "iokit/IOKit/IOTypes.h"),
    "include/IOKit/IOReturn.h": ("xnu_headers", "iokit/IOKit/IOReturn.h"),
    "include/IOKit/IOKitKeys.h": ("xnu_headers", "iokit/IOKit/IOKitKeys.h"),
    "include/IOKit/IOMapTypes.h": ("xnu_headers", "iokit/IOKit/IOMapTypes.h"),
    "include/IOKit/OSMessageNotification.h": ("xnu_headers", "iokit/IOKit/OSMessageNotification.h"),
    "include/libkern/OSTypes.h": ("xnu_headers", "libkern/libkern/OSTypes.h"),
    "include/device/device_types.h": ("xnu_headers", "osfmk/device/device_types.h"),
    "licenses/xnu-APSL.txt": ("xnu_headers", "APPLE_LICENSE"),
}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    inputs = {}
    for name, (pin, path) in INPUTS.items():
        repo, commit = PINS[pin]
        url = f"https://raw.githubusercontent.com/{repo}/{commit}/{path}"
        data = urllib.request.urlopen(url).read()
        dest = out / name
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_bytes(data)
        inputs[name] = {"url": url, "sha256": hashlib.sha256(data).hexdigest(), "bytes": len(data)}
    (out / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    sdk_path = Path(sdk)
    audit = {"sdk": sdk, "sdk_version": subprocess.check_output(
        ["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], text=True).strip(),
        "xcode": subprocess.check_output(["xcodebuild", "-version"], text=True).strip(),
        "sdk_iokit_header": (sdk_path / "System/Library/Frameworks/IOKit.framework/Headers/IOKitLib.h").exists(),
        "sdk_iokit_framework_tbd": (sdk_path / "System/Library/Frameworks/IOKit.framework/IOKit.tbd").exists(),
        "sdk_iokit_library_tbd": (sdk_path / "usr/lib/libIOKit.tbd").exists()}
    (out / "sdk.json").write_text(json.dumps(audit, indent=2) + "\n")
    print(json.dumps(audit, indent=2), flush=True)
    commands = []

    def run(argv):
        argv = [str(arg) for arg in argv]
        print("+", " ".join(argv), flush=True)
        proc = subprocess.run(argv, capture_output=True, text=True)
        commands.append({"argv": argv, "returncode": proc.returncode,
                         "stdout": proc.stdout, "stderr": proc.stderr})
        (out / "commands.json").write_text(json.dumps(commands, indent=2) + "\n")
        print(proc.stdout, end="", flush=True)
        print(proc.stderr, end="", flush=True)
        proc.check_returncode()

    flags = ["-target", "arm64e-apple-ios18.6", "-isysroot", sdk, "-O2", "-std=c11",
             "-fblocks", "-Wall", "-Wextra", "-Werror", "-I", out / "include"]
    obj = out / "annibale_drm-arm64e.o"
    run(["xcrun", "--sdk", "iphoneos", "clang", *flags, "-c", out / "src/annibale_drm.c", "-o", obj])
    lib = out / "libannibale-drm-arm64e.a"
    run(["xcrun", "--sdk", "iphoneos", "ar", "rcs", lib, obj])
    probe = out / "link-probe.c"
    probe.write_text('#include "xf86drm.h"\nint main(void) { return drmOpenWithType("msm", 0, 0) < 0; }\n')
    run(["xcrun", "--sdk", "iphoneos", "clang", *flags, probe, lib,
         "-framework", "IOKit", "-framework", "CoreFoundation", "-o", out / "annibale-drm-link-probe"])
    run(["xcrun", "nm", "-u", obj])
    run(["xcrun", "otool", "-L", out / "annibale-drm-link-probe"])
    data = obj.read_bytes()
    magic, cpu, subtype, kind, count, _, _, _ = struct.unpack_from("<8I", data)
    assert (magic, cpu, subtype & 0xffffff, kind) == (0xfeedfacf, 0x100000c, 2, 1)
    offset, target = 32, None
    for _ in range(count):
        command, size = struct.unpack_from("<2I", data, offset)
        if command == 0x32:
            platform, minimum, sdk_version, _ = struct.unpack_from("<4I", data, offset + 8)
            assert (platform, minimum) == (2, 0x120600)
            target = {"cpu": "arm64e", "platform": "iOS", "minimum": "18.6.0", "sdk": sdk_version}
        offset += size
    assert target
    shutil.copy2(Path(__file__), out / "build-public.py")
    report = {"pins": {key: {"repo": repo, "commit": commit} for key, (repo, commit) in PINS.items()},
              "shim_source": "unmodified", "target": target, "object_compile": "passed",
              "ios_system_link": "passed", "gpu_execution": "not-run", "device_boot": "not-run"}
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    files = {str(path.relative_to(out)): hashlib.sha256(path.read_bytes()).hexdigest()
             for path in sorted(out.rglob("*")) if path.is_file()}
    (out / "sha256.json").write_text(json.dumps(files, indent=2) + "\n")
    print(json.dumps(report, indent=2), flush=True)


if __name__ == "__main__":
    main()
