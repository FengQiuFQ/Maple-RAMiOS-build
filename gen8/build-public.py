#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build pinned public NativeMetal A830 compiler and PM4 artifacts on macOS."""
import argparse
import hashlib
import json
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys

PINS = {
    "native_metal": ("UniXNU/NativeMetal", "ed1ac63e1560812135eeaf1ef1be6c9f80560351"),
    "elden": ("Thxsry/unixnu-elden", "dc8756a7057618a7da4c5b40a4dac31a09c6be9b"),
    "mesa": ("chaotic-cx/mesa-mirror", "85fda3b36405bcaea8bffc64aa4f2651dc90770d"),
}
ARCHIVES = [
    "src/freedreno/ir3/libfreedreno_ir3.a", "src/compiler/nir/libnir.a",
    "src/freedreno/isa/libir3encode.a", "src/freedreno/isa/libir3decode.a",
    "src/freedreno/common/libfreedreno_common.a", "src/compiler/isaspec/libisaspec.a",
    "src/compiler/libcompiler.a", "src/util/libmesa_util.a",
    "src/c11/impl/libmesa_util_c11.a", "src/util/libmesa_util_simd.a",
    "src/util/blake3/libblake3.a",
]
AIR_SOURCES = ["mtlb_parser.cpp", "bitcode_reader.cpp", "air_metadata.cpp",
               "air_to_nir.cpp", "ir3_pipeline.cpp", "air_to_nir_cabi.cpp", "air_cache.cpp"]
MESA_OPTIONS = [
    "-Dbuildtype=release", "-Dgallium-drivers=", "-Dvulkan-drivers=",
    "-Dfreedreno-kmds=", "-Dplatforms=", "-Dglx=disabled", "-Degl=disabled",
    "-Dgbm=disabled", "-Dopengl=false", "-Dgles1=disabled", "-Dgles2=disabled",
    "-Dllvm=disabled", "-Dxmlconfig=disabled", "-Dshader-cache=enabled",
    "-Dtools=freedreno", "-Dbuild-tests=false", "-Dvideo-codecs=", "-Dvulkan-layers=",
    "-Dzstd=disabled", "-Dlibunwind=disabled", "-Dexpat=disabled",
]


def run(args, cwd=None, log=None):
    args = [str(arg) for arg in args]
    print("+", " ".join(args), flush=True)
    if log is None:
        subprocess.run(args, cwd=cwd, check=True)
        return
    with log.open("w") as output:
        proc = subprocess.Popen(args, cwd=cwd, stdout=subprocess.PIPE,
                                stderr=subprocess.STDOUT, text=True)
        for line in proc.stdout:
            print(line, end="", flush=True)
            output.write(line)
        if proc.wait():
            raise subprocess.CalledProcessError(proc.returncode, args)


def output(args):
    return subprocess.check_output([str(arg) for arg in args], text=True).strip()


def checkout(root, name):
    repo, revision = PINS[name]
    dest = root / name
    if not dest.exists():
        run(["git", "init", dest])
        run(["git", "-C", dest, "fetch", "--depth=1", f"https://github.com/{repo}.git", revision])
        run(["git", "-c", "core.autocrlf=false", "-C", dest, "checkout", "--detach", "FETCH_HEAD"])
    assert output(["git", "-C", dest, "rev-parse", "HEAD"]) == revision
    return dest


def prepare(root):
    root.mkdir(parents=True, exist_ok=True)
    base = checkout(root, "native_metal")
    elden = checkout(root, "elden")
    native = root / "native-a830"
    if not native.exists():
        run(["git", "-C", base, "worktree", "add", "--detach", native, PINS["native_metal"][1]])
        patch = elden / "gpu-metal/native-metal-a830/patches/feat-a830-ipados27-phase1-delta.patch"
        run(["git", "-C", native, "apply", "--whitespace=nowarn", patch])
    return native


def keep_outputs(native, dest):
    for part, prefix in [("air-to-nir/tools/run_a830_air_tests.py", "nm_air_a830_"),
                         ("pm4-a830/tools/run_pm4_a830_tests.py", "nm_pm4_a830_")]:
        path = native / "cpp" / part
        source = path.read_text()
        before = f'tempfile.TemporaryDirectory(prefix="{prefix}")'
        after = f'tempfile.TemporaryDirectory(prefix="{prefix}", dir={str(dest)!r}, delete=False)'
        source = source.replace(before, after)
        source = source.replace("max_workers=len(lib_srcs)", "max_workers=3")
        path.write_text(source)


def air_flags(native, mesa_src, mesa_build):
    flags = ["-std=c++20", "-O2", "-DNDEBUG", "-DNM_AIR_HAS_MESA=1",
             "-DHAVE_FUNC_ATTRIBUTE_PACKED=1", "-DUTIL_ARCH_LITTLE_ENDIAN=1",
             "-DUTIL_ARCH_BIG_ENDIAN=0", "-DHAVE_PTHREAD=1", "-DHAVE_TIMESPEC_GET=1",
             "-DHAVE_STRUCT_TIMESPEC=1", f"-I{native / 'cpp/air-to-nir/include'}",
             f"-I{native / 'cpp/air-to-nir/src'}"]
    for path in [mesa_src / "include", mesa_src / "src", mesa_src / "src/compiler",
                 mesa_src / "src/compiler/nir", mesa_src / "src/freedreno",
                 mesa_src / "src/freedreno/common", mesa_src / "src/freedreno/ir3",
                 mesa_build / "src", mesa_build / "src/compiler",
                 mesa_build / "src/compiler/nir", mesa_build / "src/freedreno/ir3",
                 mesa_build / "src/freedreno/isa"]:
        flags += ["-isystem", str(path)]
    return flags


def build_connected(native, host, dest):
    fixture = dest / "simulation/connected"
    fixture.mkdir()
    here = Path(__file__).parent
    run(["xcrun", "metal", "-std=metal3.0", "-c", here / "write-constant.metal",
         "-o", fixture / "write-constant.air"])
    run(["xcrun", "metallib", fixture / "write-constant.air", "-o", fixture / "write-constant.metallib"])
    objects = next(dest.glob("simulation/nm_air_a830_*/obj"))
    run(["clang++", "-std=c++20", "-O2", "-g", "-fsanitize=address,undefined",
         "-fno-omit-frame-pointer", f"-I{native / 'cpp/air-to-nir/include'}",
         f"-I{native / 'schema/include'}", f"-I{native / 'cpp/pm4-a740/include'}",
         f"-I{native / 'cpp/pm4-a830/include'}",
         f"-I{native / 'cpp/pm4-a740/third_party/mesa-registers/generated'}",
         here / "compile-and-emit.cpp", native / "cpp/pm4-a740/src/ib_writer.cpp",
         native / "cpp/pm4-a830/src/descriptors_a830.cpp", native / "cpp/pm4-a830/src/pm4_a830.cpp",
         *(objects / (name + ".o") for name in AIR_SOURCES),
         *(host / "build" / name for name in ARCHIVES), "-lpthread", "-lm", "-lz",
         *shlex.split(output(["pkg-config", "--libs", "libzstd"])),
         "-o", fixture / "compile-and-emit"])
    run([fixture / "compile-and-emit", fixture / "write-constant.metallib", fixture],
        log=dest / "logs/connected.txt")
    disasm = output([host / "build/src/freedreno/isa/ir3-disasm", "-c", "44050000",
                     fixture / "shader.a830.ir3.bin"])
    assert "end" in disasm and "???" not in disasm
    (fixture / "shader.external-disasm.txt").write_text(disasm + "\n")
    decode = output([host / "build/src/freedreno/decode/cffdump", "--no-color", fixture / "connected.rd"])
    assert "SP_CS_BASE: 0x20000000" in decode and "opcode: CP_EXEC_CS (33)" in decode
    (fixture / "connected.txt").write_text(decode + "\n")


def build_ios(native, mesa_src, dest, *, air_only=False):
    sdk = output(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"])
    cc = output(["xcrun", "--sdk", "iphoneos", "--find", "clang"])
    cxx = output(["xcrun", "--sdk", "iphoneos", "--find", "clang++"])
    flags = ["-target", "arm64e-apple-ios18.6", "-isysroot", sdk]
    cross = dest / "ios-cross.ini"
    cross.write_text("[binaries]\n" + "\n".join([
        "c = " + repr([cc, *flags]), "cpp = " + repr([cxx, *flags]),
        "objc = " + repr([cc, *flags]), "objcpp = " + repr([cxx, *flags]),
        "ar = ['xcrun', '--sdk', 'iphoneos', 'ar']", "strip = ['xcrun', '--sdk', 'iphoneos', 'strip']",
        "[host_machine]", "system = 'darwin'", "cpu_family = 'aarch64'", "cpu = 'arm64e'",
        "endian = 'little'", "[properties]", "needs_exe_wrapper = true", ""]))
    build = dest.parent / "mesa-ios"
    run(["meson", "setup", build, mesa_src, "--cross-file", cross, *MESA_OPTIONS])
    targets = ARCHIVES
    if air_only:
        # This incremental artifact consumes the generated Mesa headers, not
        # the static libraries already packaged with the pinned device target.
        outputs = output(["ninja", "-C", build, "-t", "targets", "all"])
        names = (line.partition(": ")[0] for line in outputs.splitlines())
        targets = [name for name in names
                   if name.startswith(("src/compiler/", "src/freedreno/", "src/util/"))
                   and name.endswith((".h", ".hpp", ".inc"))]
        assert "src/compiler/nir/nir_opcodes.h" in targets
    run(["ninja", "-j3", "-C", build, *targets])
    ios = dest / "ios-arm64e"
    obj = ios / "obj"
    lib = ios / "lib"
    obj.mkdir(parents=True, exist_ok=True)
    lib.mkdir()
    air_objects = []
    for name in AIR_SOURCES:
        target = obj / (name + ".o")
        run([cxx, *flags, *air_flags(native, mesa_src, build), "-c",
             native / "cpp/air-to-nir/src" / name, "-o", target])
        air_objects.append(target)
    run(["xcrun", "libtool", "-static", "-o", lib / "libNativeMetalA830AIR.a", *air_objects])
    if air_only:
        shutil.copytree(native / "cpp/air-to-nir/include/air_to_nir", ios / "include/air_to_nir")
        (dest / "target.txt").write_text(ios_target_log(air_objects))
        return
    pm4_objects = []
    for source in ["cpp/pm4-a740/src/ib_writer.cpp", "cpp/pm4-a830/src/descriptors_a830.cpp",
                   "cpp/pm4-a830/src/pm4_a830.cpp"]:
        target = obj / (Path(source).name + ".o")
        run([cxx, *flags, "-std=c++20", "-O2", "-DNDEBUG",
             f"-I{native / 'schema/include'}", f"-I{native / 'cpp/pm4-a740/include'}",
             f"-I{native / 'cpp/pm4-a830/include'}",
             f"-I{native / 'cpp/pm4-a740/third_party/mesa-registers/generated'}",
             "-c", native / source, "-o", target])
        pm4_objects.append(target)
    run(["xcrun", "libtool", "-static", "-o", lib / "libNativeMetalA830PM4.a", *pm4_objects])
    for archive in ARCHIVES:
        shutil.copy2(build / archive, lib)
    for name, source in [("air_to_nir", "cpp/air-to-nir/include/air_to_nir"),
                         ("pm4_a740", "cpp/pm4-a740/include/pm4_a740"),
                         ("pm4_a830", "cpp/pm4-a830/include/pm4_a830"),
                         ("mesa-registers", "cpp/pm4-a740/third_party/mesa-registers/generated"),
                         ("native_metal", "schema/include/native_metal")]:
        shutil.copytree(native / source, ios / "include" / name)
    (dest / "logs/ios-target.txt").write_text(ios_target_log([air_objects[0], pm4_objects[-1]]))


def ios_target_log(objects):
    target_log = ""
    for path in objects:
        data = path.read_bytes()
        magic, cpu, subtype, _, commands, _, _, _ = struct.unpack_from("<8I", data)
        assert magic == 0xfeedfacf and cpu == 0x100000c and subtype & 0xffffff == 2
        position, target = 32, False
        for _ in range(commands):
            command, length = struct.unpack_from("<2I", data, position)
            if command == 0x32:
                platform, minimum = struct.unpack_from("<2I", data, position + 8)
                assert platform == 2 and minimum == 0x120600
                target = True
            position += length
        assert target
        target_log += output(["otool", "-hv", path]) + "\n"
        target_log += output(["otool", "-l", path]) + "\n"
    return target_log


def build(root, native):
    dest = root / "out"
    (dest / "logs").mkdir(parents=True, exist_ok=True)
    (dest / "simulation").mkdir(exist_ok=True)
    mesa_git = checkout(root, "mesa")
    host = root / "mesa-host"
    report = {"pins": {k: {"repo": v[0], "commit": v[1]} for k, v in PINS.items()},
              "gpu_chip_id": "0x44050000", "cpu_target": "arm64e-apple-ios18.6",
              "mesa_host": "not-run", "air_ir3": "not-run", "pm4_decode": "not-run",
              "connected_air_pm4": "not-run", "ios_static_libraries": "not-run",
              "device_execution": "not-run", "image_packaging": "not-run"}
    stage = "mesa_host"
    try:
        run([sys.executable, native / "tools/build_mesa_host.py", "--mesa-git", mesa_git,
             "--out-root", host], log=dest / "logs/mesa-host.txt")
        run([sys.executable, native / "tools/verify_mesa_pin.py"], log=dest / "logs/mesa-headers.txt")
        host_lib = dest / "host/lib"
        host_lib.mkdir(parents=True)
        for archive in ARCHIVES:
            shutil.copy2(host / "build" / archive, host_lib)
        for name in ["src/freedreno/isa/ir3-disasm", "src/freedreno/decode/cffdump"]:
            shutil.copy2(host / "build" / name, dest / "host" / Path(name).name)
        report[stage] = "passed"
        keep_outputs(native, dest / "simulation")
        stage = "air_ir3"
        run([sys.executable, native / "cpp/air-to-nir/tools/run_a830_air_tests.py",
             "--mesa-src", host / "src", "--mesa-build", host / "build"], log=dest / "logs/air.txt")
        for path in dest.glob("simulation/nm_air_a830_*/ir3_out/*.a830.ir3.bin"):
            disasm = output([host / "build/src/freedreno/isa/ir3-disasm", "-c", "44050000", path])
            path.with_suffix(".txt").write_text(disasm + "\n")
        report[stage] = "passed"
        stage = "pm4_decode"
        run([sys.executable, native / "cpp/pm4-a830/tools/run_pm4_a830_tests.py",
             "--cffdump", host / "build/src/freedreno/decode/cffdump", "--require-cffdump"],
            log=dest / "logs/pm4.txt")
        for path in dest.glob("simulation/nm_pm4_a830_*/*.rd"):
            decode = output([host / "build/src/freedreno/decode/cffdump", "--no-color", path])
            path.with_suffix(".txt").write_text(decode + "\n")
        report[stage] = "passed"
        stage = "connected_air_pm4"
        build_connected(native, host, dest)
        report[stage] = "passed"
        stage = "ios_static_libraries"
        build_ios(native, host / "src", dest)
        report[stage] = "passed"
    except Exception:
        report[stage] = "failed"
        raise
    finally:
        for name in ["build-public.py", "compile-and-emit.cpp", "write-constant.metal"]:
            shutil.copy2(Path(__file__).parent / name, dest / name)
        shutil.copy2(root / "elden/gpu-metal/native-metal-a830/patches/feat-a830-ipados27-phase1-delta.patch",
                     dest / "phase1.patch")
        shutil.copytree(mesa_git / "licenses", dest / "licenses/mesa", dirs_exist_ok=True)
        (dest / "report.json").write_text(json.dumps(report, indent=2) + "\n")
        records = {str(p.relative_to(dest)): hashlib.sha256(p.read_bytes()).hexdigest()
                   for p in sorted(dest.rglob("*")) if p.is_file()}
        (dest / "sha256.json").write_text(json.dumps(records, indent=2) + "\n")


def build_air_names(root, native):
    """Compile the upstream descriptor ABI against the same A830 Mesa backend."""
    commit = "80ef94b38ef25e6c671149c409f5d52013f47aad"
    header = "cpp/air-to-nir/include/air_to_nir/air_to_nir_cabi.h"
    source = "cpp/air-to-nir/src/air_to_nir_cabi.cpp"
    run(["git", "-C", native, "fetch", "--depth=2",
         "https://github.com/UniXNU/NativeMetal.git", commit])
    change = subprocess.check_output(["git", "-C", native, "diff",
                                      commit + "^", commit, "--", header, source])
    subprocess.run(["git", "-C", native, "apply", "-"], input=change, check=True)
    dest = root / "out"
    dest.mkdir()
    mesa = checkout(root, "mesa")
    for patch in sorted((native / "patches").glob("000*.patch")):
        run(["patch", "-d", mesa, "-p1", "-i", patch])
    build_ios(native, mesa, dest, air_only=True)
    manifest = {"pins": PINS, "names": commit, "target": "arm64e-apple-ios18.6",
                "sources": {p: hashlib.sha256((native / p).read_bytes()).hexdigest()
                            for p in (header, source)}}
    (dest / "report.json").write_text(json.dumps(manifest, indent=2) + "\n")
    files = {str(p.relative_to(dest)): hashlib.sha256(p.read_bytes()).hexdigest()
             for p in sorted(dest.rglob("*")) if p.is_file()}
    (dest / "sha256.json").write_text(json.dumps(files, indent=2) + "\n")


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("action", choices=["prepare", "build", "air-names"])
    parser.add_argument("--root", type=Path, required=True)
    args = parser.parse_args()
    root = args.root.resolve()
    native = prepare(root)
    if args.action == "build":
        build(root, native)
    elif args.action == "air-names":
        build_air_names(root, native)


if __name__ == "__main__":
    main()
