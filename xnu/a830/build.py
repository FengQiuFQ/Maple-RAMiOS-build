#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Prepare and compile the pinned A830 kernel sources with real XNU 11417 recipes."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[2] / "work/ace6/metal-kernel"
LOCK = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def verify(source):
    for name, expected in LOCK["files"].items():
        if digest(source / name) != expected:
            raise ValueError(f"Source digest differs: {name}")


def prepare(args):
    archive = args.archive.resolve()
    archive.parent.mkdir(parents=True, exist_ok=True)
    if not archive.is_file():
        request = urllib.request.Request(LOCK["kernel"]["url"], headers={"User-Agent": "Maple-A830-XNU"})
        with urllib.request.urlopen(request) as response, archive.open("wb") as output:
            shutil.copyfileobj(response, output)
    if digest(archive) != LOCK["kernel"]["sha256"]:
        raise ValueError(f"Kernel archive digest differs: {archive}")
    source = args.source.resolve()
    prefix = "hackios-xnu-kernel-" + LOCK["kernel"]["commit"] + "/"
    with tarfile.open(archive) as upstream:
        for name in LOCK["files"]:
            output = source / name
            output.parent.mkdir(parents=True, exist_ok=True)
            output.write_bytes(upstream.extractfile(prefix + name).read())
    verify(source)
    shutil.copy2(HERE / "sources.json", source)
    print(f"Prepared {len(LOCK['files'])} public files, {len(LOCK['units'])} compilation units: {source}")


def install_pmap(args):
    source, xnu = args.source.resolve(), args.xnu.resolve()
    verify(source)
    directory = xnu / "osfmk/arm/pmap"
    target = directory / "pmap.c"
    include = '#include "ace6_zap_window.inc"'
    if include.encode() in target.read_bytes():
        raise ValueError(f"ZAP window is already installed: {target}")
    overlay = source / "common/kernel/overlay/osfmk/arm/pmap"
    for name in ("ace6_zap_window.inc", "ace6_zap_window_abi.h"):
        shutil.copy2(overlay / name, directory / name)
    with target.open("ab") as output:
        output.write(("\n" + include + "\n").encode())
    print(f"Installed unchanged PLQ110 PAS13 window in {target}; pmap object compilation is next")


def recipe(path, component):
    row = json.loads(path.read_text(encoding="utf-8").strip().rstrip(","))
    arguments = row["arguments"]
    if not any(arg.startswith("--target=arm64e-apple-ios18.") for arg in arguments):
        raise ValueError(f"Expected arm64e iOS 18 XNU recipe: {path}")
    if "ARM64_BOARD_CONFIG_PLQ110_CPU0" not in arguments:
        raise ValueError(f"Expected PLQ110_CPU0 XNU recipe: {path}")
    if f"/{component}/" not in row["file"].replace("\\", "/"):
        raise ValueError(f"Expected a real {component} component recipe: {path}")
    if component == "bsd" and not any(arg in ("BSD_KERNEL_PRIVATE", "-DBSD_KERNEL_PRIVATE") for arg in arguments):
        raise ValueError(f"Expected BSD_KERNEL_PRIVATE from the XNU BSD recipe: {path}")
    command, index = [], 0
    while index < len(arguments):
        arg = arguments[index]
        if arg in ("-o", "-MF", "-MJ", "-MT", "-MQ"):
            index += 2
            continue
        if arg not in (row["file"], "-MMD", "-MD", "-MP"):
            command.append(arg)
        index += 1
    return command, row["directory"]


def run(command, cwd, log):
    command = list(map(str, command))
    print("+ " + shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, capture_output=True, text=True)
    log.write_text("$ " + shlex.join(command) + "\n" + result.stdout + result.stderr, encoding="utf-8")
    if result.returncode:
        print((result.stdout + result.stderr)[-7000:], flush=True)
    result.check_returncode()
    return result.stdout


def macho(path):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count = struct.unpack_from("<5I", data)
    if (magic, cpu, subtype & 0xff, kind) != (0xfeedfacf, 0x100000c, 2, 1):
        raise ValueError(f"Expected arm64e MH_OBJECT: {path}")
    offset, deployment = 32, None
    for _ in range(count):
        cmd, size = struct.unpack_from("<II", data, offset)
        if cmd == 0x32:
            platform, minimum, sdk = struct.unpack_from("<III", data, offset + 8)
            if platform != 2 or minimum != 18 << 16:
                raise ValueError(f"Expected iOS 18.0 object: {path}")
            deployment = {"platform": platform, "minimum": minimum, "sdk": sdk}
        offset += size
    if deployment is None:
        raise ValueError(f"Missing deployment load command: {path}")
    return {"bytes": len(data), "sha256": digest(path), "deployment": deployment}


def objects(args):
    source, out = args.source.resolve(), args.out.resolve()
    verify(source)
    out.mkdir(parents=True, exist_ok=True)
    recipes = {".c": recipe(args.c_recipe, "bsd"), ".cpp": recipe(args.cxx_recipe, "iokit")}
    adapters = [HERE / "Ace6GpuFirmware.c", args.irq_source.resolve()]
    units = [(name, source / name) for name in LOCK["units"]] + [(path.name, path) for path in adapters]
    report = {"target": LOCK["xnu"], "kernel_source": LOCK["kernel"], "objects": {},
              "recipes": {"c": digest(args.c_recipe), "cxx": digest(args.cxx_recipe)},
              "adapters": {path.name: {"bytes": path.stat().st_size, "sha256": digest(path)} for path in adapters},
              "kernel_link": "not performed", "hardware": "not run"}
    includes = [source / "xnu26/files/bsd", source / "xnu26/files/iokit/Kernel",
                source / "common/drivers/board/ace6"]
    paths = []
    report["failed"] = []
    try:
        for unit, path in units:
            target = out / (path.stem + ".o")
            command, cwd = recipes[path.suffix]
            flags = [value for directory in includes for value in ("-I", str(directory))]
            if path.suffix == ".c":
                flags += ["-include", "vm/vm_kern_xnu.h"]
            report["compiling"] = unit
            try:
                run([*command, *flags, path, "-o", target], cwd, out / (path.stem + ".log"))
            except subprocess.CalledProcessError:
                report["failed"].append(unit)
                continue
            report["objects"][unit] = macho(target)
            paths.append(target)
        report.pop("compiling")
        if report["failed"]:
            raise RuntimeError("Compilation failed: " + ", ".join(report["failed"]))
        partial = out / "ace6-annibale.partial.o"
        sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], out, out / "sdk.log").strip()
        run(["xcrun", "ld", "-r", "-arch", "arm64e", "-platform_version", "ios", "18.0", sdk,
             "-o", partial, *paths], out, out / "partial-link.log")
        report["partial_link"] = macho(partial)
        archive = out / "libace6_annibale.a"
        run(["xcrun", "ar", "rcs", archive, partial], out, out / "archive.log")
        report["archive"] = {"bytes": archive.stat().st_size, "sha256": digest(archive)}
        imports = run(["xcrun", "nm", "-uj", partial], out, out / "required-symbols.log")
        (out / "required-symbols.txt").write_text(imports, encoding="utf-8")
        report["required_symbols"] = sorted(set(imports.splitlines()))
        if args.kernel:
            symbols = run(["xcrun", "nm", "-Uj", args.kernel.resolve()], out, out / "kernel-symbols.txt")
            globals_ = run(["xcrun", "nm", "-gUj", args.kernel.resolve()], out, out / "kernel-globals.txt")
            required, defined = set(imports.splitlines()), set(symbols.splitlines())
            absent = sorted(required - defined)
            (out / "absent-baseline-symbols.txt").write_text("\n".join(absent) + "\n", encoding="utf-8")
            report["kernel"] = {"sha256": digest(args.kernel), "absent_symbols": absent,
                                "localized_symbols": sorted(required & defined - set(globals_.splitlines())),
                                "comparison": "symbol presence only; full kernel relink is separate"}
        (out / "link-flags.txt").write_text("-Wl,-force_load," + str(archive) + "\n", encoding="utf-8")
        report["status"] = "real kernel objects and archive built"
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare", help="stage only pinned public driver sources")
    prep.add_argument("--archive", type=Path, default=WORK / "kernel.tar.gz")
    prep.add_argument("--source", type=Path, default=WORK / "prepared")
    pmap = commands.add_parser("install-pmap", help="append the original PAS13 single-page window to a build source copy")
    pmap.add_argument("--source", type=Path, default=WORK / "prepared")
    pmap.add_argument("--xnu", type=Path, required=True, help="XNU 11417 build source copy")
    build = commands.add_parser("objects", help="compile against XNU's generated SDK and real recipes")
    build.add_argument("--source", type=Path, default=WORK / "prepared")
    build.add_argument("--c-recipe", type=Path, required=True, help="bsd/RELEASE/kern_clock.o.json from XNU 11417 PLQ110_CPU0")
    build.add_argument("--cxx-recipe", type=Path, required=True, help="IOPlatformExpert.cpo.json from the same XNU build")
    build.add_argument("--irq-source", type=Path, required=True, help="the public Ace6HfiIrq.c adapter")
    build.add_argument("--out", type=Path, default=WORK / "out")
    build.add_argument("--kernel", type=Path, help="compare imports with this unstripped CPU0 kernel")
    args = parser.parse_args()
    {"prepare": prepare, "install-pmap": install_pmap, "objects": objects}[args.action](args)


if __name__ == "__main__":
    main()
