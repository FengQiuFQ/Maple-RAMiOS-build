#!/usr/bin/env python3
"""Compile only the shared RPMh unit with five and six isolated clients."""
import argparse
import hashlib
import json
from pathlib import Path
import struct
import subprocess
import tarfile

HERE = Path(__file__).resolve().parent
LOCK = json.loads((HERE / "inputs.json").read_text())


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--archive", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    assert sha(args.archive) == LOCK["native_archive_sha256"]
    native = out.parent / "native"
    native.mkdir(exist_ok=True)
    with tarfile.open(args.archive) as bundle:
        bundle.extractall(native, filter="data")
    root = native / "root"
    recipe = root / "build/obj/RELEASE_ARM64_PLQ110_SMP/bsd/RELEASE/kern_clock.o.json"
    row = json.loads(recipe.read_text().strip().rstrip(","))
    assert "ARM64_BOARD_CONFIG_PLQ110_SMP" in row["arguments"]
    smp_header = root / "deps/xnu/pexpert/pexpert/arm64/PLQ110_SMP.h"
    assert sha(smp_header) == LOCK["smp_header_sha256"]
    compiler = subprocess.check_output(["xcrun", "-f", "clang"], text=True).strip()
    version = subprocess.check_output([compiler, "--version"], text=True)
    assert version.startswith("Apple clang version"), version
    sdk = subprocess.check_output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    toolchain = str(Path(compiler).parent.parent)

    def expand(value):
        return value.replace("${ROOT}", str(root)).replace("${SDKROOT}", sdk).replace("${TOOLCHAIN}", toolchain)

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
        "-include", str(xnu / "osfmk/vm/vm_kern_xnu.h"), "-I", str(xnu / "osfmk"),
        "-fptrauth-function-pointer-type-discrimination", "-fptrauth-abi-version=0",
        "-fptrauth-kernel-abi-version", "-mgeneral-regs-only"]
    for name, expected in LOCK["source_files"].items():
        assert sha(HERE / "original" / name) == expected, name
    assert sha(HERE / "usb/sys/annibale_rpmh.h") == LOCK["usb_header_sha256"]
    source = HERE / "original/dev/annibale/annibale_rpmh.c"
    report = dict(compiler=version.strip(), recipe=str(recipe), recipe_sha256=sha(recipe),
        inputs=LOCK, kernel_abi=0, objects={}, kernel_linked=False, device_executed=False)
    for variant, name in (("original", "annibale_rpmh.baseline.o"), ("usb", "annibale_rpmh.o")):
        obj = out / name
        command = [compiler, *common, "-I", str(HERE / variant), "-MD", "-MF",
            str(obj.with_suffix(".d")), str(source), "-o", str(obj)]
        (out / (name + ".command.json")).write_text(json.dumps(command, indent=2) + "\n")
        result = subprocess.run(command, cwd=expand(row["directory"]), capture_output=True)
        (out / (name + ".log")).write_bytes(result.stdout + result.stderr)
        result.check_returncode()
        assert struct.unpack_from("<4I", obj.read_bytes()) == (0xfeedfacf, 0x100000c, 0xc0000002, 1)
        dependencies = obj.with_suffix(".d").read_text()
        assert str(HERE / variant / "sys/annibale_rpmh.h") in dependencies
        assert "/PLQ110_SMP.h" in dependencies
        for options, suffix in ((["-gUj"], "exports"), (["-uj"], "imports")):
            symbols = subprocess.check_output(["xcrun", "nm", *options, obj], text=True)
            (out / (name + "." + suffix + ".txt")).write_text(symbols)
        report["objects"][name] = dict(sha256=sha(obj), bytes=obj.stat().st_size,
            source_sha256=sha(source), header_sha256=sha(HERE / variant / "sys/annibale_rpmh.h"))
    for kind in ("exports", "imports"):
        before = (out / ("annibale_rpmh.baseline.o." + kind + ".txt")).read_text().splitlines()
        after = (out / ("annibale_rpmh.o." + kind + ".txt")).read_text().splitlines()
        assert sorted(before) == sorted(after), kind
    report["baseline_exports_and_imports_unchanged"] = True
    (out / "build.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
