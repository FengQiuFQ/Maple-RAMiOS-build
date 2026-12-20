#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Compile the 16 Apple-only A830 units after the paired public SMP build."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess

HERE = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", required=True, type=Path, help="public xnu build root containing deps/ and build/")
    parser.add_argument("--source", required=True, type=Path, help="unmodified pinned A830 source subset")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    root, source, out = args.root.resolve(), args.source.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    lock = json.loads((HERE / "public-inputs.json").read_text())
    recipe = root / "build/obj/RELEASE_ARM64_PLQ110_SMP/bsd/RELEASE/kern_clock.o.json"
    row = json.loads(recipe.read_text().strip().rstrip(","))
    assert {"ARM64_BOARD_CONFIG_PLQ110_SMP", "-mkernel", "arm64e"} <= set(row["arguments"])
    compiler = subprocess.check_output(["xcrun", "-f", "clang"], text=True).strip()
    version = subprocess.check_output([compiler, "--version"], text=True)
    assert version.startswith("Apple clang version"), version
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()

    def expand(value):
        return value.replace("${ROOT}", str(root)).replace("${SDKROOT}", sdk)

    common, index = [], 1
    while index < len(row["arguments"]):
        value = row["arguments"][index]
        if value in ("-o", "-MF", "-MJ", "-MT", "-MQ"):
            index += 2
            continue
        if value not in (row["file"], "-MD", "-MMD", "-MP"):
            common.append(expand(value))
        index += 1
    xnu = root / "deps/xnu"
    common += ["-include", str(xnu / "pexpert/pexpert/arm64/board_config.h"),
               "-include", str(xnu / "osfmk/vm/vm_kern_xnu.h"),
               "-I", str(xnu / "osfmk"),
               "-I", str(source / "xnu26/files/bsd"),
               "-I", str(source / "xnu26/files/bsd/dev/adreno8"),
               "-I", str(source / "xnu26/files/iokit/Kernel"),
               "-I", str(source / "common/drivers/board/ace6"),
               "-mgeneral-regs-only"]
    for name, expected in lock["source_files"].items():
        assert sha(source / name) == expected, name
    header = xnu / "pexpert/pexpert/arm64/PLQ110_SMP.h"
    assert sha(header) == lock["smp_header_sha256"]
    report = dict(native_build=lock["native_build"], native_revision=lock["native_revision"],
                  compiler=version.strip(), recipe=str(recipe), recipe_sha256=sha(recipe),
                  smp_header=str(header), smp_header_sha256=sha(header),
                  kernel_abi=0, max_cpus=8, max_cpu_clusters=2, objects={},
                  kernel_linked=False, guest_executed=False, device_executed=False)
    try:
        for relative in lock["units"]:
            src = HERE / relative if relative == "Ace6HfiIrq.c" else source / relative
            expected = lock["adapter_sha256"] if relative == "Ace6HfiIrq.c" else lock["source_files"][relative]
            assert sha(src) == expected
            obj = out / (src.stem + ".o")
            command = [compiler, *common, "-MD", "-MF", str(obj.with_suffix(".d")),
                       str(src), "-o", str(obj)]
            (out / (src.stem + ".command.json")).write_text(json.dumps(command, indent=2) + "\n")
            result = subprocess.run(command, cwd=expand(row["directory"]),
                                    stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
            (out / (src.stem + ".compile.log")).write_bytes(result.stdout)
            if result.returncode:
                print(result.stdout.decode(errors="replace")[-3000:])
                result.check_returncode()
            assert struct.unpack_from("<4I", obj.read_bytes()) == (0xfeedfacf, 0x100000c, 0xc0000002, 1)
            dependencies = obj.with_suffix(".d").read_text()
            assert "/PLQ110_SMP.h" in dependencies and "PLQ110_CPU0" not in dependencies
            report["objects"][obj.name] = dict(path=str(obj), bytes=obj.stat().st_size, sha256=sha(obj),
                source=str(src), source_sha256=sha(src), dependency_file=str(obj.with_suffix(".d")),
                dependency_sha256=sha(obj.with_suffix(".d")), command=command)
            print(obj.name, report["objects"][obj.name]["sha256"], flush=True)
    finally:
        report["complete"] = len(report["objects"]) == len(lock["units"])
        (out / "build.json").write_text(json.dumps(report, indent=2) + "\n")
        (out / "objects.txt").write_text("".join(item["path"] + "\n" for item in report["objects"].values()))


if __name__ == "__main__":
    main()
