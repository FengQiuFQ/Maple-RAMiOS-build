#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Export only the successful native RELEASE/ARM64/PLQ110_SMP link inputs."""
import argparse
import hashlib
import io
import json
import os
from pathlib import Path
import tarfile


def digest(data):
    return hashlib.sha256(data).hexdigest()


def export(root, sdk, out):
    root, sdk, out = root.resolve(), sdk.resolve(), out.resolve()
    obj = root / "build/obj/RELEASE_ARM64_PLQ110_SMP"
    report = json.loads((root / "out/report.json").read_text())
    assert report["make_returncode"] == 0 and report["kernel_config"] == "RELEASE"
    assert report["triple"] == "arm64e-apple-ios18.0"
    assert report["smp_next"]["max_cpus"] == 8 and report["smp_next"]["max_clusters"] == 2
    cwd = Path((obj / "kernel-link.cwd").read_text().strip()).resolve()
    assert cwd == obj
    argv = (obj / "kernel-link.argv").read_text().splitlines()
    toolchain = Path(argv[0]).parent.parent
    mappings = ((str(root), "${ROOT}"), (str(sdk), "${SDKROOT}"), (str(toolchain), "${TOOLCHAIN}"))

    def relocate(text):
        for before, after in sorted(mappings, key=lambda item: -len(item[0])):
            text = text.replace(before, after)
        return text.replace("/dev/null", "${ROOT}/native-relink/empty")

    paths = set()
    filelist = []
    for line in (obj / "link.filelist").read_text().splitlines():
        source = (cwd / line).resolve()
        source.relative_to(root)
        assert source.is_file(), source
        paths.add(source)
        filelist.append(os.path.relpath(source, cwd).replace(os.sep, "/"))
    for argument in argv[1:]:
        for value in argument.split(","):
            source = Path(value[2:] if value.startswith("-L") else value)
            if source.is_absolute() and source.is_relative_to(root):
                if source.is_file():
                    paths.add(source.resolve())
                elif value.startswith("-L"):
                    paths.update(p.resolve() for p in source.glob("*.a"))
            elif value.endswith((".o", ".a", ".exp", ".plist", ".bin")) and not value.startswith("-"):
                source = (cwd / source).resolve()
                assert source.is_file(), source
                source.relative_to(root)
                paths.add(source)

    # Headers and recipes belong to this build, not a CPU0 SDK or prior object set.
    for directory in (obj, root / "build/obj/EXPORT_HDRS"):
        paths.update(p for p in directory.rglob("*") if p.is_file() and p.suffix in (".h", ".inc", ".defs", ".json"))
    for directory in (root / "build/kernel-sdk", root / "deps/xnu"):
        paths.update(p for p in directory.rglob("*") if p.is_file() and p.suffix in (".h", ".inc", ".defs"))
    paths.add(obj / "osfmk/RELEASE/assym.s")
    paths.add(root / "deps/xnu/osfmk/kern/work_interval.c")
    for name in report["smp_next"]["files"]:
        paths.add(root / "deps" / name)
    for directory in (root / "deps/ArmCpu", root / "deps/ArmDTPlatform"):
        paths.update(p for p in directory.rglob("*") if p.is_file() and p.suffix in (".h", ".inc"))
    paths.update(p for p in (root / "out/licenses").rglob("*") if p.is_file())
    for name in ("sources.json", "PLQ110_SMP.h", "make-arguments.json", "smp-next-source.json", "smp-ui-overlay.patch"):
        paths.add(root / "out" / name)
    paths.discard(obj / "link.filelist")
    wi_source = root / "deps/xnu/osfmk/kern/work_interval.c"
    wi_object = obj / "osfmk/RELEASE/work_interval.o"
    wi_recipe = obj / "osfmk/RELEASE/work_interval.o.json"
    assert wi_object in paths and wi_recipe in paths
    row = json.loads(wi_recipe.read_text().strip().rstrip(","))
    assert (Path(row["directory"]) / row["file"]).resolve() == wi_source
    assert "ARM64_BOARD_CONFIG_PLQ110_SMP" in row["arguments"]
    manifest = dict(format=1, configuration="RELEASE_ARM64_PLQ110_SMP", architecture="arm64e",
                    source_version=report["source_version"], build_revision=report["build_revision"],
                    run_id=report["run_id"], sources=report["sources"],
                    kernel_candidates=report["kernel_candidates"], files={},
                    work_interval=dict(source=wi_source.relative_to(root).as_posix(),
                                       source_sha256=digest(wi_source.read_bytes()),
                                       object=wi_object.relative_to(root).as_posix(),
                                       object_sha256=digest(wi_object.read_bytes()),
                                       recipe=wi_recipe.relative_to(root).as_posix()),
                    tool_versions={name: relocate((root / "out" / name).read_text())
                                   for name in ("clang-version.txt", "sdk-version.txt", "xcode-version.txt")},
                    external_roots=dict(TOOLCHAIN="matching Apple toolchain usr directory", SDKROOT="matching iPhoneOS SDK"),
                    native_only=True, image_packaged=False, hardware_executed=False)

    with tarfile.open(out, "w:gz", compresslevel=1) as archive:
        def add(name, data):
            info = tarfile.TarInfo(name)
            info.size = len(data)
            archive.addfile(info, io.BytesIO(data))
            manifest["files"][name] = dict(bytes=len(data), sha256=digest(data))

        for source in sorted(paths):
            source.resolve().relative_to(root)
            relative = source.relative_to(root).as_posix()
            data = source.read_bytes()
            if source.suffix == ".json":
                data = relocate(data.decode()).encode()
            add("root/" + relative, data)
        add("root/" + (obj / "link.filelist").relative_to(root).as_posix(), ("\n".join(filelist)+"\n").encode())
        add("root/native-relink/empty", b"")
        link = dict(cwd=cwd.relative_to(root).as_posix(), arguments=[relocate(value) for value in argv])
        add("link.json", (json.dumps(link, indent=2)+"\n").encode())
        add("relink.py", Path(__file__).with_name("replay_relink.py").read_bytes())
        add("manifest.json", (json.dumps(manifest, indent=2)+"\n").encode())
    with out.open("rb") as stream:
        archive_sha256 = hashlib.file_digest(stream, "sha256").hexdigest()
    receipt = dict(path=out.name, bytes=out.stat().st_size, sha256=archive_sha256,
                   configuration=manifest["configuration"], build_revision=manifest["build_revision"],
                   file_count=len(manifest["files"]), work_interval=manifest["work_interval"],
                   native_only=True)
    out.with_suffix("").with_suffix(".json").write_text(json.dumps(receipt, indent=2)+"\n")
    print(json.dumps(receipt, indent=2))


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", type=Path, required=True)
    parser.add_argument("--sdk", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    export(args.root, args.sdk, args.out)
