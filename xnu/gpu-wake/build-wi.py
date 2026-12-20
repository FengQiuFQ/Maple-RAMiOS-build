#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the whole native WI caller and its observer with Apple's real compiler."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

import overlay

HERE = Path(__file__).resolve().parent


def sha(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(command, cwd, log):
    command = list(map(str, command))
    result = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
    log.write_bytes(result.stdout)
    result.check_returncode()
    return result.stdout.decode()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", required=True, type=Path)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--make-args", required=True, help="original osfmk component arguments as JSON")
    args = parser.parse_args()
    xnu, kernel, out = args.xnu.resolve(), args.kernel.resolve(), args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    source = xnu / "osfmk/kern/work_interval.c"
    original = source.read_bytes()
    patched = overlay.work_interval(original)
    source.write_text(patched, encoding="utf-8", newline="\n")
    observer = HERE / "interval-owner/Ace6GpuWorkInterval.c"
    header = HERE / "interval-owner/Ace6GpuWorkInterval.h"
    shutil.copyfile(header, source.with_name(header.name))
    (out / "work-interval-observer.patch").write_text("".join(difflib.unified_diff(
        original.decode().splitlines(True), patched.splitlines(True),
        fromfile="a/osfmk/kern/work_interval.c", tofile="b/osfmk/kern/work_interval.c")))
    directory = kernel / "osfmk/RELEASE"
    make_args = json.loads(args.make_args)
    # Direct object targets do not recurse into the normal Mach MIG pass.
    # Generate its real kernel-side headers/sources before the full native TU.
    mig = ["make", "build_all_recurse_into_mach", *make_args]
    (out / "mach-mig.command.json").write_text(json.dumps(mig, indent=2) + "\n")
    run(mig, directory, out / "mach-mig.log")
    make = ["make", "work_interval.o", *make_args]
    (out / "make.command.json").write_text(json.dumps(make, indent=2) + "\n")
    run(make, directory, out / "work_interval.log")
    shutil.copyfile(directory / "work_interval.o", out / "work_interval.o")
    record = json.loads((directory / "work_interval.o.json").read_text().strip().rstrip(","))
    command, i = [], 0
    while i < len(record["arguments"]):
        arg = record["arguments"][i]
        if arg in ("-o", "-MF", "-MJ", "-MT", "-MQ"):
            i += 2
            continue
        if arg not in (record["file"], "-MMD", "-MD", "-MP"):
            command.append(arg)
        i += 1
    command += ["-fptrauth-function-pointer-type-discrimination", str(observer),
                "-o", str(out / "Ace6GpuWorkInterval.o")]
    (out / "Ace6GpuWorkInterval.command.json").write_text(json.dumps(command, indent=2) + "\n")
    run(command, record["directory"], out / "Ace6GpuWorkInterval.log")
    report = {"whole_translation_unit": True, "original_work_interval_sha256": overlay.WI_SHA256,
              "source_sha256": sha(source), "objects": {}, "device_executed": False,
              "perfcontrol_provider_registered": False, "kernel_linked": False,
              "mach_mig_headers": {p.name: sha(p) for p in sorted((directory / "mach").glob("*.h"))}}
    for name in ("work_interval.o", "Ace6GpuWorkInterval.o"):
        path = out / name
        defined = run(["xcrun", "nm", "-gUj", path], out, out / (name + ".defined.txt"))
        undefined = run(["xcrun", "nm", "-uj", path], out, out / (name + ".undefined.txt"))
        report["objects"][name] = {"bytes": path.stat().st_size, "sha256": sha(path),
                                  "defined": sorted(set(defined.splitlines())),
                                  "undefined": sorted(set(undefined.splitlines()))}
    assert "_kern_work_interval_notify" in report["objects"]["work_interval.o"]["defined"]
    assert "_ace6_gpu_interval_observe" in report["objects"]["work_interval.o"]["undefined"]
    assert "_ace6_gpu_interval_observe" in report["objects"]["Ace6GpuWorkInterval.o"]["defined"]
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__":
    main()
