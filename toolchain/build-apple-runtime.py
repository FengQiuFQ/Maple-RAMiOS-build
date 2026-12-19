#!/usr/bin/env python3
"""Build seven public compiler-rt members with Xcode 16.4's kernel ABI.

Run on macos-15 with Xcode 16.4 selected, using only Python 3 and Xcode.
No XNU checkout, link kit, private input, or prebuilt runtime archive is used.
"""
import hashlib
import json
from pathlib import Path
import re
import shlex
import struct
import subprocess
import urllib.request

ROOT = Path(__file__).resolve().parent
SOURCE = ROOT / "apple-runtime-source"
OUT = ROOT / "apple-runtime-out"
PROFILE_REV = "cd708029e0b2869e80abe31ddb175f7c35361f90"  # llvmorg-19.1.7
PROBE_REV = "8176f61383c596bc30ab1b7707ccf493b88cffd6"  # complete Darwin probe, PR 238571
NAMES = (
    "InstrProfiling", "InstrProfilingBuffer", "InstrProfilingPlatformDarwin",
    "InstrProfilingWriter", "InstrProfilingInternal", "InstrProfilingVersionVar",
)
COMMANDS = []


def run(command):
    command = list(map(str, command))
    print("+ " + shlex.join(command), flush=True)
    result = subprocess.run(command, text=True, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT)
    if result.returncode:
        print(result.stdout, flush=True)
        result.check_returncode()
    COMMANDS.append({"argv": command, "output": result.stdout})
    return result.stdout


def fetch(revision, path, destination):
    url = f"https://raw.githubusercontent.com/llvm/llvm-project/{revision}/compiler-rt/{path}"
    data = urllib.request.urlopen(url, timeout=30).read()
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(data)
    return {"url": url, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}


def main():
    OUT.mkdir(exist_ok=True)
    xcode = run(["xcodebuild", "-version"])
    clang = run(["xcrun", "--sdk", "iphoneos", "clang", "--version"])
    assert xcode.splitlines() == ["Xcode 16.4", "Build version 16F6"], xcode
    assert "Apple clang version 17.0.0 (clang-1700.0.13.5)" in clang, clang
    sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"]).strip()
    sdk_version = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"]).strip()
    assert sdk_version == "18.5", sdk_version

    sources = {}
    profile = SOURCE / "profile"
    paths = [f"lib/profile/{name}.c" for name in NAMES]
    paths += [f"lib/profile/{name}.h" for name in (
        "InstrProfiling", "InstrProfilingInternal", "InstrProfilingPort", "InstrProfilingUtil")]
    paths += ["include/profile/InstrProfData.inc", "include/profile/instr_prof_interface.h", "LICENSE.TXT"]
    for path in paths:
        sources["profile/" + path] = fetch(PROFILE_REV, path, profile / path)
    for path in ("lib/builtins/aarch64/chkstk_darwin.S", "lib/builtins/assembly.h"):
        sources["probe/" + path] = fetch(PROBE_REV, path, SOURCE / "probe" / path)
    raw = (profile / "include/profile/InstrProfData.inc").read_text()
    assert re.search(r"^#define INSTR_PROF_RAW_VERSION 10$", raw, re.MULTILINE)

    # Use Apple's original -mkernel ABI selection, not a header/subtype rewrite.
    flags = ["-target", "arm64e-apple-ios18.0", "-isysroot", sdk,
             "-march=armv8.3-a", "-mkernel", "-DKERNEL_USE", "-O2", "-g",
             "-ffreestanding", "-fno-builtin", "-fno-common", "-fno-stack-protector",
             "-fno-strict-aliasing", "-momit-leaf-frame-pointer", "-fno-lto",
             "-I", profile / "lib/profile", "-I", profile / "include", "-isystem", Path(sdk) / "usr/include"]
    inputs = [(profile / "lib/profile" / (name + ".c"), name + ".o") for name in NAMES]
    inputs += [(SOURCE / "probe/lib/builtins/aarch64/chkstk_darwin.S", "chkstk_darwin.o")]
    objects, records = [], {}
    for source, name in inputs:
        output = OUT / name
        run(["xcrun", "--sdk", "iphoneos", "clang", *flags, "-c", source, "-o", output])
        data = output.read_bytes()
        magic, cpu, subtype, kind = struct.unpack_from("<4I", data)
        assert (magic, cpu, subtype, kind) == (0xFEEDFACF, 0x100000C, 0xC0000002, 1), (
            name, hex(magic), hex(cpu), hex(subtype), kind)
        objects.append(output)
        records[name] = {"type": "MH_OBJECT", "cpu": hex(cpu), "subtype": hex(subtype),
                         "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}

    archive = OUT / "libcc_kext-public-arm64e-kernel.a"
    run(["xcrun", "libtool", "-static", "-o", archive, *objects])
    (OUT / "symbols.txt").write_text(run(["xcrun", "nm", "-g", archive]))
    (OUT / "headers.txt").write_text(run(["xcrun", "otool", "-hv", archive]))
    (OUT / "LICENSE.TXT").write_bytes((profile / "LICENSE.TXT").read_bytes())
    (OUT / "sources.json").write_text(json.dumps(sources, indent=2) + "\n")
    (OUT / "commands.json").write_text(json.dumps(COMMANDS, indent=2) + "\n")
    data = archive.read_bytes()
    manifest = {"xcode": xcode.strip(), "clang": clang.strip(), "sdk_version": sdk_version,
                "target": "arm64e-apple-ios18.0", "kernel_subtype": "0xc0000002",
                "profile_revision": PROFILE_REV, "profile_raw_version": 10,
                "stack_probe_revision": PROBE_REV, "objects": records,
                "archive": archive.name, "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest()}
    (OUT / "manifest.json").write_text(json.dumps(manifest, indent=2) + "\n")
    print(json.dumps(manifest, indent=2))


if __name__ == "__main__":
    main()
