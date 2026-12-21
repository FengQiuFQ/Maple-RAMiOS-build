#!/usr/bin/env python3
"""Build the A830 MSM Turnip library for arm64e iOS 18 from public inputs."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import re
import shutil
import subprocess
import sys


HERE = Path(__file__).resolve().parent
PINS = {
    "mesa": {
        "url": "https://github.com/chaotic-cx/mesa-mirror.git",
        "commit": "85fda3b36405bcaea8bffc64aa4f2651dc90770d",
    },
    "shim": {
        "url": "https://github.com/iidamie/hackios-xnu-userland.git",
        "commit": "cde2c82209311da20afe65b4e696e3c9ab20a9f7",
    },
}
TRIPLE = "arm64e-apple-ios18.0"


def run(command, **kwargs):
    return subprocess.run([str(part) for part in command], check=True, **kwargs)


def read(command):
    return subprocess.check_output([str(part) for part in command], text=True).strip()


def digest(path):
    with Path(path).open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def checkout(spec, path):
    run(["git", "init", path])
    run(["git", "-C", path, "remote", "add", "origin", spec["url"]])
    run(["git", "-C", path, "fetch", "--depth=1", "origin", spec["commit"]])
    run(["git", "-C", path, "checkout", "--detach", "FETCH_HEAD"])
    assert read(["git", "-C", path, "rev-parse", "HEAD"]) == spec["commit"]


def prepare(work):
    mesa = work / "mesa"
    shim = work / "shim"
    checkout(PINS["mesa"], mesa)
    checkout(PINS["shim"], shim)
    shim_dest = mesa / "src/annibale-drm"
    shim_dest.mkdir()
    shim_files = {}
    for name in ("annibale_drm.c", "xf86drm.h"):
        source = shim / "tools/mesa/annibale-drm" / name
        shutil.copyfile(source, shim_dest / name)
        shim_files[name] = digest(source)
    patches = sorted((HERE / "mesa-patches").glob("*.patch"))
    assert patches, "missing the MSM/Darwin source adaptation"
    for patch in patches:
        run(["git", "-C", mesa, "apply", "--check", patch])
        run(["git", "-C", mesa, "apply", patch])
    diff = subprocess.check_output(["git", "-C", str(mesa), "diff", "HEAD", "--binary"])
    identity = {
        "pins": PINS,
        "target": TRIPLE,
        "kmd": "msm",
        "shim": shim_files,
        "patches": {patch.name: digest(patch) for patch in patches},
        "mesa_diff_sha256": hashlib.sha256(diff).hexdigest(),
        "build_script_sha256": digest(__file__),
    }
    (work / "inputs.json").write_text(json.dumps(identity, indent=2) + "\n")
    return mesa, identity


def build(mesa, work, artifact, identity):
    sdk = read(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"])
    find = lambda tool: read(["xcrun", "--sdk", "iphoneos", "--find", tool])
    flags = ["-target", TRIPLE, "-isysroot", sdk, "-fstack-protector-strong"]
    optional_response = work / "optional-entrypoints.rsp"
    optional_response.write_text("")
    link_flags = flags + ["-Wl,@" + str(optional_response)]
    cross = work / "ios18.cross"
    cross.write_text(
        "[binaries]\n"
        + "".join(f"{name} = {find(tool)!r}\n" for name, tool in (
            ("c", "clang"), ("cpp", "clang++"), ("objc", "clang"),
            ("ar", "ar"), ("strip", "strip")))
        + "pkg-config = '/usr/bin/false'\n"
        + "[host_machine]\nsystem = 'darwin'\ncpu_family = 'aarch64'\ncpu = 'arm64'\nendian = 'little'\n"
        + "[properties]\nneeds_exe_wrapper = true\n[built-in options]\n"
        + "".join(f"{key} = {flags!r}\n" for key in ("c_args", "cpp_args", "objc_args"))
        + "".join(f"{key} = {link_flags!r}\n" for key in (
            "c_link_args", "cpp_link_args", "objc_link_args"))
    )
    source_id = hashlib.sha256(json.dumps(identity, sort_keys=True).encode()).hexdigest()
    options = [
        "-Dgallium-drivers=", "-Dvulkan-drivers=freedreno", "-Dfreedreno-kmds=msm",
        "-Dplatforms=", "-Dglx=disabled", "-Degl=disabled", "-Dgbm=disabled",
        "-Dopengl=false", "-Dgles1=disabled", "-Dgles2=disabled", "-Dllvm=disabled",
        "-Dshared-glapi=disabled", "-Dxmlconfig=disabled", "-Dshader-cache=enabled",
        "-Dtools=", "-Dbuild-tests=false", "-Dvideo-codecs=", "-Dvulkan-layers=",
        "-Dlibunwind=disabled", "-Dlmsensors=disabled", "-Dvalgrind=disabled",
        "-Dexpat=disabled", "-Dzstd=disabled", "-Dbuildtype=release", "-Db_ndebug=true",
        "-Dtu-build-id=" + source_id[:40],
    ]
    env = {key: value for key, value in os.environ.items()
           if not key.startswith(("IR3_", "FD_MESA_", "NIR_", "MESA_SHADER_", "TU_"))}
    env.update(CC=find("clang"), CXX=find("clang++"), CFLAGS="", CXXFLAGS="", CPPFLAGS="", LDFLAGS="")
    out = work / "build"
    with (artifact / "configure.log").open("w") as log:
        run(["meson", "setup", out, mesa, "--wrap-mode=nodownload", "--cross-file", cross,
             *options], env=env, stdout=log, stderr=subprocess.STDOUT)
    with (artifact / "build.log").open("w") as log:
        target = "src/freedreno/vulkan/libvulkan_freedreno.dylib"
        inputs = [path for path in read(["ninja", "-C", out, "-t", "inputs", target]).splitlines()
                  if path.endswith((".o", ".a"))]
        assert inputs, "missing Turnip link inputs"
        run(["ninja", "-C", out, "-j6", *inputs],
            env=env, stdout=log, stderr=subprocess.STDOUT)
        weak, strong, defined, generated = set(), set(), set(), set()
        references = []
        for path in inputs:
            symbols = read(["nm", "-m", out / path])
            references.append(path + "\n" + symbols + "\n")
            for line in symbols.splitlines():
                undefined = re.search(r"\(undefined\) (.*?)external (\S+)$", line)
                if undefined:
                    attributes, symbol = undefined.groups()
                    if "weak" in attributes:
                        weak.add(symbol)
                        if "entrypoints" in Path(path).name:
                            generated.add(symbol)
                    else:
                        strong.add(symbol)
                elif re.match(r"^[0-9a-fA-F]+ ", line):
                    definition = re.search(r"\bexternal (\S+)$", line)
                    if definition:
                        defined.add(definition.group(1))
        optional = sorted(generated - strong - defined)
        assert optional, "missing the generated optional Mach-O references"
        optional_response.write_text("".join("-U\n" + name + "\n" for name in optional))
        shutil.copyfile(optional_response, artifact / optional_response.name)
        (artifact / "entrypoint-references.txt").write_text("\n".join(references))
        (artifact / "optional-entrypoints.json").write_text(json.dumps(dict(
            symbols=optional, generated_weak=len(generated),
            all_weak=len(weak), required_references=len(strong),
            definitions=len(defined), link_inputs=inputs), indent=2) + "\n")
        run(["ninja", "-C", out, "-j6", target],
            env=env, stdout=log, stderr=subprocess.STDOUT)
    library = out / "src/freedreno/vulkan/libvulkan_freedreno.dylib"
    exports = read(["nm", "-gU", library])
    for name in ("vk_icdGetInstanceProcAddr", "annibale_drm_begin_surface_import",
                 "annibale_drm_end_surface_import"):
        assert " T _" + name in exports, "missing the paired frontend interface: " + name
    (artifact / "turnip-symbols.txt").write_text(read(["nm", "-m", library]) + "\n")
    target = artifact / library.name
    shutil.copyfile(library, target)
    build_record = {
        "inputs": identity,
        "source_id": source_id,
        "options": options,
        "compiler": read([find("clang++"), "--version"]),
        "sdk_version": read(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"]),
        "meson": read(["meson", "--version"]),
        "ninja": read(["ninja", "--version"]),
        "sha256": digest(target),
        "bytes": target.stat().st_size,
        "uuid": read(["xcrun", "dwarfdump", "--uuid", target]),
        "load_commands": read(["otool", "-l", target]),
        "runtime_qualified": False,
    }
    (artifact / "turnip-build.json").write_text(json.dumps(build_record, indent=2) + "\n")
    print(json.dumps({key: build_record[key] for key in ("source_id", "sha256", "bytes", "runtime_qualified")}))


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    artifact = args.out.resolve()
    artifact.mkdir(parents=True, exist_ok=True)
    work = artifact / "work"
    work.mkdir()
    mesa, identity = prepare(work)
    shutil.copyfile(work / "inputs.json", artifact / "inputs.json")
    if not args.prepare_only:
        build(mesa, work, artifact, identity)
    return 0


if __name__ == "__main__":
    sys.exit(main())
