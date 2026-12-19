#!/usr/bin/env python3
"""Build Apple's real libpthread-536 kernel sources against a PLQ110 XNU SDK."""
import argparse
import hashlib
import json
from pathlib import Path
import shutil
import struct
import subprocess

REVISION = "1ebf56b3a702df53213c2996e5e128a535d2577e"
BOOTSTRAP = """/* SPDX-License-Identifier: BSD-2-Clause-Patent */
#include <kern/startup.h>
#include <kern/debug.h>
#include <libkern/section_keywords.h>
#include <mach/kmod.h>
extern kern_return_t pthread_start(kmod_info_t *, void *);
SECURITY_READ_ONLY_LATE(kern_return_t) source_pthread_status = KERN_FAILURE;
static void source_pthread_bootstrap(void)
{
    static kmod_info_t info = {
        .info_version = KMOD_INFO_VERSION,
        .name = "source-libpthread",
        .version = "536",
    };
    source_pthread_status = pthread_start(&info, NULL);
    if (source_pthread_status != KERN_SUCCESS) {
        panic("source libpthread registration failed: %d", source_pthread_status);
    }
}
STARTUP(EARLY_BOOT, STARTUP_RANK_SECOND, source_pthread_bootstrap);
"""


def run(command, log=None, cwd=None):
    command = list(map(str, command))
    result = subprocess.run(command, cwd=cwd, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    if log:
        log.write_text("$ " + json.dumps(command) + "\n" + result.stdout)
    if result.returncode:
        raise SystemExit(result.stdout[-6000:])
    return result.stdout.strip()


def audit(path, arch, deployment):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count = struct.unpack_from("<5I", data)
    assert (magic, cpu, subtype & 255, kind) == (0xFEEDFACF, 0x100000C, {"arm64": 0, "arm64e": 2}[arch], 1), path
    offset, actual = 32, None
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, offset)
        if command == 0x32:
            actual = struct.unpack_from("<II", data, offset + 8)
        offset += size
    major, minor = map(int, (deployment.split(".") + ["0"])[:2])
    assert actual == (2, major << 16 | minor << 8), (path, actual)
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "architecture": arch, "deployment": deployment, "kind": "MH_OBJECT"}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    for name in ("source", "compat-patch", "recipe", "sdk", "out"):
        parser.add_argument("--" + name, required=True, type=Path)
    parser.add_argument("--arch", required=True, choices=("arm64", "arm64e"))
    parser.add_argument("--config", required=True, choices=("RELEASE", "DEVELOPMENT"))
    parser.add_argument("--deployment", default="18.0")
    args = parser.parse_args()
    source, patch, recipe, sdk, out = (path.resolve() for path in
        (args.source, args.compat_patch, args.recipe, args.sdk, args.out))
    assert run(["git", "-C", source, "rev-parse", "HEAD"]) == REVISION
    assert not run(["git", "-C", source, "status", "--porcelain"])
    framework = sdk / "System/Library/Frameworks/Kernel.framework/Versions/A"
    assert (framework / "PrivateHeaders").is_dir(), framework
    record = json.loads(recipe.read_text().strip().rstrip(","))
    out.mkdir(parents=True)
    work = out / "source"
    run(["git", "clone", "--quiet", "--shared", source, work])
    run(["git", "-C", work, "apply", "--check", patch])
    run(["git", "-C", work, "apply", patch])
    (out / "source.diff").write_text(run(["git", "-C", work, "diff"]))
    namespace = out / "namespace.h"
    namespace.write_text("#define pthread_kern plq110_pthread_kern\n"
                         "#define current_uthread plq110_current_uthread\n")
    iphone_sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"])
    command = ["xcrun", "--sdk", "iphoneos", "clang", "-target",
               args.arch + "-apple-ios" + args.deployment, "-isysroot", iphone_sdk,
               "-mkernel", "-ffreestanding", "-fno-builtin", "-std=gnu11",
               "-fblocks", "-O2", "-mno-implicit-float", "-fstack-protector-strong",
               "-DKERNEL=1", "-DKERNEL_PRIVATE=1", "-DXNU_KERNEL_PRIVATE=1",
               "-DMACH_KERNEL_PRIVATE=1",
               "-D__PTHREAD_EXPOSE_INTERNALS__=1", "-DABSOLUTETIME_SCALAR_TYPE=1",
               "-DNEEDS_SCHED_CALL_T=1", "-Wno-deprecated-declarations"]
    if args.config == "DEVELOPMENT":
        command += ["-DMACH_ASSERT=1", "-DDEVELOPMENT=1"]
    for directory in (work / "private", work / "include", work,
                      framework / "PrivateHeaders", framework / "Headers"):
        command += ["-I", str(directory)]
    objects, report = [], {"source_repository": "apple-oss-distributions/libpthread",
        "revision": REVISION, "source_tag": "libpthread-536", "objects": {},
        "architecture": args.arch, "deployment": args.deployment,
        "namespace": ["pthread_kern", "current_uthread"], "registration": "pthread_start",
        "runtime_registration_observed": False}
    for name in ("kern_init", "kern_support", "kern_synch"):
        output = out / (name + ".o")
        run([*command, "-include", namespace, "-c", work / "kern" / (name + ".c"),
             "-o", output], log=out / (name + ".log"))
        report["objects"][output.name] = audit(output, args.arch, args.deployment)
        objects.append(output)
    bootstrap = out / "source_pthread_bootstrap.c"
    bootstrap.write_text(BOOTSTRAP)
    output, replay, index = out / "source_pthread_bootstrap.o", [], 0
    arguments = record["arguments"]
    while index < len(arguments):
        value = arguments[index]
        if value in ("-o", "-MF", "-MT", "-MQ", "-MJ"):
            if value == "-o":
                replay += ["-o", str(output)]
            index += 2
            continue
        if value not in ("-MD", "-MP"):
            replay.append(str(bootstrap) if value == record["file"] else value)
        index += 1
    (out / "bootstrap-command.json").write_text(json.dumps(replay, indent=2) + "\n")
    run(replay, log=out / "source_pthread_bootstrap.log", cwd=record["directory"])
    report["objects"][output.name] = audit(output, args.arch, args.deployment)
    objects.append(output)
    archive = out / "libpthread_kernel.a"
    run(["xcrun", "ar", "rcs", archive, *objects])
    defined = run(["xcrun", "nm", "-gUj", archive])
    for name in ("_pthread_start", "_plq110_pthread_kern", "_plq110_current_uthread"):
        assert name in defined.splitlines(), name
    report.update(archive=str(archive), archive_sha256=hashlib.sha256(archive.read_bytes()).hexdigest(),
                  link_argument="-Wl,-force_load," + str(archive),
                  final_kernel_link="not performed by this component builder")
    (out / "defined.txt").write_text(defined + "\n")
    (out / "undefined.txt").write_text(run(["xcrun", "nm", "-uj", archive]) + "\n")
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(archive)


if __name__ == "__main__":
    main()
