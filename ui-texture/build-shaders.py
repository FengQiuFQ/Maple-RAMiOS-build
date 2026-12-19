#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the UV + sampled-texture A830 pair with the existing 50472900409 host compiler."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import shlex
import shutil
import subprocess

HERE = Path(__file__).resolve().parent
AIR_OBJECTS = ["mtlb_parser.cpp", "bitcode_reader.cpp", "air_metadata.cpp", "air_to_nir.cpp",
               "ir3_pipeline.cpp", "air_to_nir_cabi.cpp", "air_cache.cpp"]
MESA_LIBS = ["libfreedreno_ir3.a", "libnir.a", "libir3encode.a", "libir3decode.a",
             "libfreedreno_common.a", "libisaspec.a", "libcompiler.a", "libmesa_util.a",
             "libmesa_util_c11.a", "libmesa_util_simd.a", "libblake3.a"]


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--artifacts", type=Path, required=True,
                        help="50472900409 extracted _temp/a830/out directory")
    parser.add_argument("--out", type=Path, required=True, help="new output directory")
    args = parser.parse_args()
    if platform.system() != "Darwin" or platform.machine() != "arm64":
        raise SystemExit("Build host: Apple Silicon macOS with Xcode 16.4; cached host AIR objects are arm64 Mach-O.")
    artifacts = args.artifacts.resolve()
    out = args.out.resolve()
    sources = json.loads((HERE / "sources.json").read_text())
    artifact_report = json.loads((artifacts / "report.json").read_text())
    assert artifact_report["pins"] == sources["pins"]
    assert artifact_report["gpu_chip_id"] == "0x44050000"
    assert artifact_report["air_ir3"] == "passed"
    object_dirs = list(artifacts.glob("simulation/nm_air_a830_*/obj"))
    assert len(object_dirs) == 1
    objects = [object_dirs[0] / (name + ".o") for name in AIR_OBJECTS]
    libraries = [artifacts / "host/lib" / name for name in MESA_LIBS]
    headers = [artifacts / "ios-arm64e/include/air_to_nir" / name
               for name in sources["cabi_headers"]]
    consumed = [*objects, *libraries, *headers, artifacts / "host/ir3-disasm"]
    artifact_hashes = json.loads((artifacts / "sha256.json").read_text())
    for path in consumed:
        assert sha256(path) == artifact_hashes[path.relative_to(artifacts).as_posix()], path
    for header in headers:
        assert sha256(header) == sources["cabi_headers"][header.name], header
    out.mkdir(parents=True, exist_ok=False)
    (out / "cache").mkdir()
    shutil.copyfile(HERE / "ui-texture.metal", out / "ui-texture.metal")
    commands = []

    def run(argv, log):
        argv = [str(arg) for arg in argv]
        commands.append(argv)
        print("+", shlex.join(argv), flush=True)
        result = subprocess.run(argv, stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True)
        (out / log).write_text(result.stdout, encoding="utf-8")
        print(result.stdout, end="", flush=True)
        result.check_returncode()
        return result.stdout.strip()

    xcode = run(["xcodebuild", "-version"], "xcode.txt")
    sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], "sdk.txt")
    assert "Xcode 16.4" in xcode and sdk == "18.5"
    run(["xcrun", "--sdk", "iphoneos", "metal", "-target", "air64-apple-ios18.6",
         "-std=ios-metal2.3", "-c", out / "ui-texture.metal", "-o", out / "ui-texture.air"], "metal.txt")
    run(["xcrun", "--sdk", "iphoneos", "metallib", out / "ui-texture.air",
         "-o", out / "ui-texture.metallib"], "metallib.txt")
    zstd = shlex.split(run(["pkg-config", "--libs", "libzstd"], "zstd.txt"))
    run(["xcrun", "--sdk", "macosx", "clang++", "-arch", "arm64", "-std=c++20", "-O2", "-g",
         "-Wall", "-Wextra", "-Werror", "-fsanitize=address,undefined", "-fno-omit-frame-pointer",
         "-I", artifacts / "ios-arm64e/include", HERE / "compile-pair.cpp", *objects, *libraries,
         "-lpthread", "-lm", "-lz", *zstd, "-o", out / "compile-pair"], "host-link.txt")
    run([out / "compile-pair", out / "ui-texture.metallib", out], "compile-pair.txt")
    for stage in ("vs", "fs"):
        text = run([artifacts / "host/ir3-disasm", "-c", "44050000", out / f"{stage}.a830.ir3.bin"],
                   f"{stage}.external-disasm.txt")
        assert "end" in text and "???" not in text
    report = {
        "target": "Adreno 830 / iOS 18.6",
        "artifact_run": sources["artifact_run"], "pins": sources["pins"],
        "xcode": xcode, "iphoneos_sdk": sdk, "metal_target": "air64-apple-ios18.6",
        "source_sha256": {p.name: sha256(p) for p in (HERE / "ui-texture.metal", HERE / "compile-pair.cpp", HERE / "build-shaders.py")},
        "compiler_inputs_sha256": {p.relative_to(artifacts).as_posix(): sha256(p) for p in consumed},
        "commands": commands, "air_ir3_compile": "passed", "vs_fs_link": "passed",
        "external_ir3_disasm": "passed", "device_execution": "not-run", "image_packaging": "not-run",
    }
    (out / "build.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    hashes = {p.relative_to(out).as_posix(): sha256(p) for p in sorted(out.rglob("*"))
              if p.is_file() and p != out / "compile-pair" and "compile-pair.dSYM" not in p.parts}
    (out / "sha256.json").write_text(json.dumps(hashes, indent=2) + "\n", encoding="utf-8")
    print("PASS: real MSL -> AIR -> NIR -> A830 IR3 + native VS/FS linkage; GPU not run")


if __name__ == "__main__":
    main()
