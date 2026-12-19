#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Prepare the pinned read-only KTM UFS component and compile with XNU's real recipe."""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import struct
import subprocess
import tarfile
import urllib.request

HERE = Path(__file__).resolve().parent
WORK = HERE.parents[1] / "work/ace6/ktm-ufs"
LOCK = json.loads((HERE / "sources.json").read_text(encoding="utf-8"))


def digest(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def selected_files():
    for source in LOCK["sources"]:
        for entry in source["files"].values():
            yield entry["path"], entry["sha256"]
    yield from LOCK["overlays"].items()
    yield from LOCK["adapted"].items()


def verify(source):
    for name, expected in selected_files():
        if digest(source / name) != expected:
            raise ValueError(f"Source digest differs: {name}")


def replace(code, old, new):
    if code.count(old) != 1:
        raise ValueError(f"Expected one compatibility anchor: {old}")
    return code.replace(old, new)


def adapt(source):
    code = (source / "reference/IOBlockStorageDevice.cpp").read_text(encoding="utf-8")
    code = replace(code, "OSDefineMetaClassAndAbstractStructors(IOBlockStorageDevice,IOService)", """extern "C" const OSMetaClass *ace6_storage_parent();
OSDefineMetaClassWithInit(IOBlockStorageDevice, IOService, )
IOBlockStorageDevice::MetaClass::MetaClass()
    : OSMetaClass("Ace6BlockStorageDevice", ace6_storage_parent(), sizeof(IOBlockStorageDevice)) {}
OSDefineAbstractStructors(IOBlockStorageDevice, IOService)
OSDefineOperatorMethods(IOBlockStorageDevice)""")
    (source / "IOBlockStorageDevice.cpp").write_text(code, encoding="utf-8", newline="\n")
    code = (source / "reference/KtmUfsBlock.cpp").read_text(encoding="utf-8")
    code = replace(code, 'void ktm_storage_static_init() __asm__("__GLOBAL__sub_I_KtmUfsBlock.cpp");',
                   'void ktm_storage_static_init() __asm__("__GLOBAL__sub_I_KtmUfsBlock.cpp");\n'
                   'void ace6_storage_base_init() __asm__("__GLOBAL__sub_I_IOBlockStorageDevice.cpp");')
    code = replace(code, "kern_return_t ktmStorageInit()", """static const OSMetaClass *gStorageParent;
extern "C" const OSMetaClass *ace6_storage_parent() { return gStorageParent; }

kern_return_t ktmStorageInit()""")
    code = replace(code, "parent != &IOBlockStorageDevice::gMetaClass ||", "!parent ||")
    code = replace(code, "    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);",
                   "    gStorageParent = parent;\n    void *handle = OSMetaClass::preModLoad(g_kernel_kmod_info.name);")
    code = replace(code, "    ktm_storage_static_init();", "    ace6_storage_base_init();\n    ktm_storage_static_init();")
    (source / "KtmUfsBlock.cpp").write_text(code, encoding="utf-8", newline="\n")


def prepare(args):
    source, archives = args.source.resolve(), args.archives.resolve()
    archives.mkdir(parents=True, exist_ok=True)
    for entry in LOCK["sources"]:
        archive = archives / (entry["repo"].split("/")[-1] + "-" + entry["commit"] + ".tar.gz")
        if not archive.is_file():
            request = urllib.request.Request(entry["url"], headers={"User-Agent": "Maple-Ace6-UFS"})
            with urllib.request.urlopen(request) as response, archive.open("wb") as output:
                shutil.copyfileobj(response, output)
        if digest(archive) != entry["sha256"]:
            raise ValueError(f"Archive digest differs: {archive}")
        prefix = entry["repo"].split("/")[-1] + "-" + entry["commit"] + "/"
        with tarfile.open(archive) as upstream:
            for name, item in entry["files"].items():
                target = source / item["path"]
                target.parent.mkdir(parents=True, exist_ok=True)
                target.write_bytes(upstream.extractfile(prefix + name).read())
    for name, expected in LOCK["overlays"].items():
        if digest(HERE / name) != expected:
            raise ValueError(f"Component digest differs: {name}")
        shutil.copy2(HERE / name, source / name)
    adapt(source)
    verify(source)
    shutil.copy2(HERE / "sources.json", source)
    report = {"sources": LOCK["sources"], "files": dict(selected_files()),
              "units": LOCK["units"], "status": "public sources prepared",
              "component_compile": "not performed", "kernel_link": "not performed", "hardware": "not run"}
    (source / "prepare-report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    print(f"Prepared {len(report['files'])} public files, {len(LOCK['units'])} C++ units: {source}")


def recipe(path):
    row = json.loads(path.read_text(encoding="utf-8").strip().rstrip(","))
    arguments = row["arguments"]
    if not any(arg.startswith("--target=arm64e-apple-ios18.") for arg in arguments):
        raise ValueError(f"Expected arm64e iOS 18 XNU recipe: {path}")
    if "ARM64_BOARD_CONFIG_PLQ110_CPU0" not in arguments or "/iokit/" not in row["file"].replace("\\", "/"):
        raise ValueError(f"Expected the real PLQ110_CPU0 IOKit recipe: {path}")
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


def late_assembly(code, initializer):
    """Export the compiler's constructor and remove only its automatic pointer."""
    symbol = '"?' + re.escape(initializer) + '"?'
    label = re.compile(r'(?m)^[ \t]*' + symbol + r':[ \t]*(?:[#;][^\n]*)?$')
    if len(label.findall(code)) != 1:
        raise ValueError(f"Expected one original constructor label: {initializer}")
    code = label.sub(lambda match: ".globl " + initializer + "\n" + match.group(), code)
    pointer = re.compile(
        r'(?m)^[ \t]*\.section[ \t]+__DATA,[ \t]*__mod_init_func,[ \t]*mod_init_funcs[^\n]*\n'
        r'[ \t]*\.p2align[ \t]+3(?:,[^\n]*)?\n'
        r'[ \t]*\.quad[ \t]+' + symbol + r'[ \t]*(?:[#;][^\n]*)?\n')
    if len(pointer.findall(code)) != 1:
        raise ValueError(f"Expected one automatic constructor pointer: {initializer}")
    code = pointer.sub("", code)
    if "__mod_init_func" in code:
        raise ValueError(f"Automatic constructor section remains: {initializer}")
    return code


def late_object(command, includes, source, target, cwd, out):
    initializer = "__GLOBAL__sub_I_" + source.name
    original = macho(target)
    if "__DATA,__mod_init_func" not in original["sections"] or command.count("-c") != 1:
        raise ValueError("Expected the real C++ object and one compile action")
    generate = list(command)
    generate[generate.index("-c")] = "-S"
    assembly = out / (source.stem + ".s")
    run([generate[0], *includes, *generate[1:], source, "-o", assembly],
        cwd, out / (source.stem + "-assembly.log"))
    late_source = out / (source.stem + ".late.s")
    late_source.write_text(late_assembly(assembly.read_text(), initializer), encoding="utf-8")
    late = out / (source.stem + ".late.o")
    target_flags = [value for value in command if value.startswith(("--target=", "-march=", "-mcpu="))]
    run([command[0], *target_flags, "-mkernel", "-isysroot", "/", "-x", "assembler", "-c",
         late_source, "-o", late], cwd, out / (source.stem + "-late.log"))
    metadata = macho(late)
    globals_ = run(["xcrun", "nm", "-gUj", late], out, out / (source.stem + "-late-symbols.log"))
    if "__DATA,__mod_init_func" in metadata["sections"] or initializer not in globals_.splitlines():
        raise ValueError("Constructor was not retained for explicit late registration")
    return late, {"input": original, "output": metadata, "symbol": initializer,
                  "assembly_sha256": digest(assembly), "late_assembly_sha256": digest(late_source),
                  "method": "original compiler assembly; export constructor and remove its sole initializer pointer"}


def macho(path):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count = struct.unpack_from("<5I", data)
    if (magic, cpu, subtype & 0xff, kind) != (0xfeedfacf, 0x100000c, 2, 1):
        raise ValueError(f"Expected arm64e MH_OBJECT: {path}")
    offset, deployment, sections = 32, None, []
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, offset)
        if command == 0x32:
            platform, minimum, sdk = struct.unpack_from("<III", data, offset + 8)
            if platform != 2 or minimum != 18 << 16:
                raise ValueError(f"Expected iOS 18.0 object: {path}")
            deployment = {"platform": platform, "minimum": minimum, "sdk": sdk}
        if command == 0x19:
            for index in range(struct.unpack_from("<I", data, offset + 64)[0]):
                at = offset + 72 + index * 80
                section, segment = struct.unpack_from("<16s16s", data, at)
                sections.append(segment.rstrip(b"\0").decode() + "," + section.rstrip(b"\0").decode())
        offset += size
    if deployment is None:
        raise ValueError(f"Missing deployment load command: {path}")
    return {"bytes": len(data), "sha256": digest(path), "deployment": deployment, "sections": sections}


def dispatch(path, table):
    """Read the real arm64e authenticated vtable relocations, without a header shim."""
    data = path.read_bytes()
    sections, offset = [], 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<II", data, offset)
        if command == 0x19:
            for index in range(struct.unpack_from("<I", data, offset + 64)[0]):
                sections.append(struct.unpack_from("<QQ4I", data, offset + 72 + index * 80 + 32))
        if command == 2:
            symoff, count, stroff, _ = struct.unpack_from("<4I", data, offset + 8)
        offset += size
    symbols = []
    for index in range(count):
        name, kind, section, _, value = struct.unpack_from("<IBBHQ", data, symoff + index * 16)
        end = data.index(b"\0", stroff + name)
        symbols.append((data[stroff + name:end].decode(), kind, section, value))
    [(section, base)] = [(section, value) for name, kind, section, value in symbols
                         if name == table and kind & 14 == 14]
    address, _, fileoff, _, relocations, count = sections[section - 1]
    if data[fileoff + base - address:fileoff + base - address + 16] != bytes(16):
        raise ValueError(f"Expected an Itanium vtable header: {table}")
    slots = {}
    for index in range(count):
        at, flags = struct.unpack_from("<II", data, relocations + index * 8)
        if flags >> 28 != 11:
            continue
        word, = struct.unpack_from("<Q", data, fileoff + at)
        if flags >> 24 & 15 != 14 or not word >> 63 or word & 0xffffffff:
            raise ValueError(f"Unexpected authenticated-pointer relocation: {table}")
        slots[address + at] = {"symbol": symbols[flags & 0xffffff][0],
                               "metadata": [1, (word >> 49) & 3, (word >> 32) & 65535, (word >> 48) & 1]}
    result, at = [], base + 16
    while at in slots:
        result.append(slots[at])
        at += 8
    return result


def objects(args):
    source, out = args.source.resolve(), args.out.resolve()
    verify(source)
    out.mkdir(parents=True, exist_ok=True)
    command, cwd = recipe(args.cxx_recipe)
    includes = ["-I", source, "-I", source / "include"]
    report = {"target": LOCK["xnu"], "source_lock": digest(HERE / "sources.json"),
              "recipe": digest(args.cxx_recipe), "objects": {}, "kernel_link": "not performed", "hardware": "not run"}
    paths, by_unit = [], {}
    try:
        for unit in LOCK["units"]:
            path, target = source / unit, out / (Path(unit).stem + ".o")
            report["compiling"] = unit
            run([command[0], *includes, *command[1:], path, "-o", target], cwd, out / (path.stem + ".log"))
            if unit in ("IOBlockStorageDevice.cpp", "KtmUfsBlock.cpp"):
                target, metadata = late_object(command, includes, path, target, cwd, out)
                report.setdefault("late_constructors", {})[unit] = metadata
            report["objects"][unit] = macho(target)
            paths.append(target)
            by_unit[unit] = target
        report.pop("compiling")
        parent = dispatch(by_unit["IOBlockStorageDevice.cpp"], "__ZTV20IOBlockStorageDevice")
        child = dispatch(by_unit["KtmUfsBlock.cpp"], "__ZTV11KtmUfsBlock")
        if len(parent) != 190 or [slot["metadata"] for slot in parent] != [slot["metadata"] for slot in child] or \
                any("pure_virtual" in slot["symbol"] for slot in child):
            raise ValueError("Expected 190 matching iOS storage slots and a concrete read-only child")
        report["storage_abi"] = {"parent": parent, "child": child,
                                 "class_size": "checked against the original runtime metaclass before constructors",
                                 "original_D74AP_comparison": "not performed by the public build"}
        partial = out / "ace6-ufs.partial.o"
        sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], out, out / "sdk.log").strip()
        run(["xcrun", "ld", "-r", "-arch", "arm64e", "-platform_version", "ios", "18.0", sdk,
             "-o", partial, *paths], out, out / "partial-link.log")
        report["partial_link"] = macho(partial)
        if "__DATA,__mod_init_func" in report["partial_link"]["sections"]:
            raise ValueError("UFS partial object still has automatic module constructors")
        archive = out / "libace6_ufs.a"
        run(["xcrun", "ar", "rcs", archive, partial], out, out / "archive.log")
        report["archive"] = {"bytes": archive.stat().st_size, "sha256": digest(archive)}
        imports = run(["xcrun", "nm", "-uj", partial], out, out / "required-symbols.log")
        (out / "required-symbols.txt").write_text(imports, encoding="utf-8")
        report["required_symbols"] = sorted(set(imports.splitlines()))
        report["storage_family_imports"] = [name for name in report["required_symbols"] if "IOBlockStorageDevice" in name]
        if report["storage_family_imports"]:
            raise ValueError("Public source base did not resolve its storage-class methods")
        if args.kernel:
            symbols = run(["xcrun", "nm", "-Uj", args.kernel.resolve()], out, out / "kernel-symbols.log")
            absent = sorted(set(imports.splitlines()) - set(symbols.splitlines()))
            (out / "absent-baseline-symbols.txt").write_text("\n".join(absent) + "\n", encoding="utf-8")
            report["kernel"] = {"sha256": digest(args.kernel), "absent_symbols": absent,
                                "comparison": "symbol presence only; original storage bindings and full relink are separate"}
        (out / "link-flags.txt").write_text("-Wl,-force_load," + str(archive) + "\n", encoding="utf-8")
        report["status"] = "three real component objects, two late constructors and partial archive built"
    finally:
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    commands = parser.add_subparsers(dest="action", required=True)
    prep = commands.add_parser("prepare", help="stage only pinned public sources and the storage API headers")
    prep.add_argument("--archives", type=Path, default=WORK / "archives")
    prep.add_argument("--source", type=Path, default=WORK / "prepared")
    build = commands.add_parser("objects", help="compile with the generated XNU SDK and its real IOKit recipe")
    build.add_argument("--source", type=Path, default=WORK / "prepared")
    build.add_argument("--cxx-recipe", type=Path, required=True, help="IOPlatformExpert.cpo.json from XNU 11417 PLQ110_CPU0")
    build.add_argument("--out", type=Path, default=WORK / "out")
    build.add_argument("--kernel", type=Path, help="compare imports with this unstripped CPU0 kernel")
    args = parser.parse_args()
    {"prepare": prepare, "objects": objects}[args.action](args)


if __name__ == "__main__":
    main()
