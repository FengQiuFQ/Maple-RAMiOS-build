#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build only ether_inet_pr_module.o from fixed public GitHub inputs."""
import argparse
import base64
import difflib
import hashlib
import io
import json
import os
from pathlib import Path, PurePosixPath
import re
import struct
import subprocess
import tarfile
import urllib.request
import zipfile

REPOSITORY = "FengQiuFQ/Maple-RAMiOS-build"
BASE_COMMIT = "4f772e9ffdbde5494a97d06037ccb3448954194e"
BASE_RUN = 50711006438
ARTIFACT_ID = 17400816231
ARTIFACT_SHA256 = "6343d469cce85364691685f6004f04e2caab5efdd6bdd6af6f91c8f2105d7016"
XNU_COMMIT = "43a90889846e00bfb5cf1d255cdc0a701a1e05a4"
SOURCE_GIT_BLOB = "1a9cb377a69e25036fc560725998f8aa5add1094"
RECIPE_MEMBER = "root/build/obj/RELEASE_ARM64_PLQ110_SMP/bsd/RELEASE/ether_inet_pr_module.o.json"
SOURCE_RELATIVE = "deps/xnu/bsd/net/ether_inet_pr_module.c"
ABI = ["-mkernel", "-mgeneral-regs-only", "-fptrauth-abi-version=0", "-fptrauth-kernel-abi-version"]


def digest(data):
    return hashlib.sha256(data).hexdigest()


def git_blob(data):
    return hashlib.sha1(b"blob " + str(len(data)).encode() + b"\0" + data).hexdigest()


def record(path):
    path = Path(path).resolve()
    data = path.read_bytes()
    return dict(path=str(path), bytes=len(data), sha256=digest(data))


def save(path, value):
    path.write_text(json.dumps(value, indent=2) + "\n", encoding="utf-8")


def public_api(endpoint):
    url = "https://api.github.com/" + endpoint
    request = urllib.request.Request(url, headers={"User-Agent": "Maple-RAMiOS-public-L387", "Accept": "application/vnd.github+json"})
    with urllib.request.urlopen(request, timeout=60) as response:
        return json.load(response), url


def run(command, out, label, cwd=None):
    save(out / (label + ".command.json"), list(map(str, command)))
    result = subprocess.run(command, cwd=cwd, capture_output=True)
    (out / (label + ".stdout.txt")).write_bytes(result.stdout)
    (out / (label + ".stderr.txt")).write_bytes(result.stderr)
    save(out / (label + ".result.json"), dict(exit_code=result.returncode))
    result.check_returncode()
    return result.stdout.decode()


def public_receipt(work, out):
    metadata, url = public_api(f"repos/{REPOSITORY}/actions/artifacts/{ARTIFACT_ID}")
    assert metadata["id"] == ARTIFACT_ID
    assert metadata["expired"] is False
    assert metadata["digest"] == "sha256:" + ARTIFACT_SHA256
    assert metadata["workflow_run"]["id"] == BASE_RUN
    assert metadata["workflow_run"]["head_sha"] == BASE_COMMIT
    save(out / "original-public-artifact.json", metadata)
    archive = work / "original-public-artifact.zip"
    command = ["gh", "api", "--method", "GET", f"repos/{REPOSITORY}/actions/artifacts/{ARTIFACT_ID}/zip"]
    save(out / "artifact-download.command.json", command)
    with archive.open("wb") as stream:
        result = subprocess.run(command, stdout=stream, stderr=subprocess.PIPE)
    (out / "artifact-download.stderr.txt").write_bytes(result.stderr)
    save(out / "artifact-download.result.json", dict(exit_code=result.returncode))
    result.check_returncode()
    assert digest(archive.read_bytes()) == ARTIFACT_SHA256
    with zipfile.ZipFile(archive) as outer:
        candidates = [name for name in outer.namelist() if name.endswith("smp-native-relink.tar.gz")]
        member, = candidates
        receipt_data = outer.read(member)
    selected = []
    with tarfile.open(fileobj=io.BytesIO(receipt_data), mode="r:gz") as receipt:
        manifest = json.load(receipt.extractfile("manifest.json"))
        assert manifest["run_id"] == str(BASE_RUN)
        assert manifest["build_revision"] == BASE_COMMIT
        assert manifest["sources"]["xnu"] == ["apple-oss-distributions/xnu", XNU_COMMIT]
        save(out / "original-public-manifest.json", manifest)
        for entry in receipt.getmembers():
            path = PurePosixPath(entry.name)
            header = path.parts[0] == "root" and path.suffix in (".h", ".inc", ".defs")
            include = header or entry.name in (RECIPE_MEMBER, "root/out/sources.json", "root/out/make-arguments.json")
            if not include:
                continue
            assert entry.isfile() and not path.is_absolute() and ".." not in path.parts
            data = receipt.extractfile(entry).read()
            expected = manifest["files"][entry.name]
            assert len(data) == expected["bytes"] and digest(data) == expected["sha256"]
            destination = work / "receipt" / Path(*path.parts)
            destination.parent.mkdir(parents=True, exist_ok=True)
            destination.write_bytes(data)
            selected.append(dict(member=entry.name, bytes=len(data), sha256=digest(data)))
    assert not list((work / "receipt").rglob("*.o"))
    save(out / "extracted-public-headers.json", selected)
    return work / "receipt/root", dict(metadata_url=url, id=ARTIFACT_ID, archive_sha256=ARTIFACT_SHA256, tar_member=member, tar_sha256=digest(receipt_data), extracted_members=len(selected), extracted_kernel_objects=0)


def source(root, out):
    payload, url = public_api("repos/apple-oss-distributions/xnu/contents/bsd/net/ether_inet_pr_module.c?ref=" + XNU_COMMIT)
    original = base64.b64decode(payload["content"])
    assert payload["sha"] == SOURCE_GIT_BLOB == git_blob(original)
    assert hashlib.md5(original).hexdigest() == "694cd75f36f590303a9790f4687d8999"
    first = "\tbool is_cache_valid = false;\n"
    second = ("\t\t\t    memcmp(eh->ether_shost, cached_shost, ETHER_ADDR_LEN) != 0))) {\n"
              "\t\t\t\tmemcpy(eh->ether_shost, cached_shost, ETHER_ADDR_LEN);\n")
    replacement = ("\t\t\t    cached_ifp != mifp || memcmp(eh->ether_shost, cached_shost, ETHER_ADDR_LEN) != 0))) {\n"
                   "\n\n\n"
                   "\t\t\t\tmemcpy(cached_shost, eh->ether_shost, ETHER_ADDR_LEN);\n"
                   "\t\t\t\tcached_ifp = mifp;\n")
    text = original.decode()
    assert text.count(first) == 1 and text.count(second) == 1
    patched = text.replace(first, first + "\tstruct ifnet *cached_ifp = NULL;\n").replace(second, replacement).encode()
    destination = root / SOURCE_RELATIVE
    destination.parent.mkdir(parents=True, exist_ok=True)
    destination.write_bytes(patched)
    (out / "public-patched-ether_inet_pr_module.c").write_bytes(patched)
    diff = "".join(difflib.unified_diff(original.decode().splitlines(keepends=True), patched.decode().splitlines(keepends=True), fromfile="a/bsd/net/ether_inet_pr_module.c", tofile="b/bsd/net/ether_inet_pr_module.c"))
    (out / "source-only.diff").write_text(diff)
    return dict(api_url=url, repository="apple-oss-distributions/xnu", commit=XNU_COMMIT, original_git_blob=SOURCE_GIT_BLOB, original_sha256=digest(original), original_md5="694cd75f36f590303a9790f4687d8999", patched_git_blob=git_blob(patched), patched=record(destination))


def object_metadata(path):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count = struct.unpack_from("<5I", data)
    assert (magic, cpu, subtype, kind) == (0xfeedfacf, 0x100000c, 0xc0000002, 1)
    sections, offset = [], 32
    for _ in range(count):
        command, length = struct.unpack_from("<II", data, offset)
        if command == 25:
            for index in range(struct.unpack_from("<I", data, offset + 64)[0]):
                name, segment = struct.unpack_from("<16s16s", data, offset + 72 + index * 80)
                sections.append(dict(name=name.rstrip(b"\0").decode(), segment=segment.rstrip(b"\0").decode()))
        offset += length
    mod_init = sum(section["name"] == "__mod_init_func" for section in sections)
    assert mod_init == 0
    return dict(cpusubtype=hex(subtype), kernel_abi=0, mod_init_func=mod_init, sections=sections)


def main(out):
    out = out.resolve()
    out.mkdir(parents=True)
    work = out.parent / "l387-public-inputs"
    work.mkdir()
    temporary = work / "tmp"
    temporary.mkdir()
    os.environ["TMPDIR"] = str(temporary)
    receipt = dict(format="ace6-l387-compile-v1", device_operations=0, compiled=False, matched_original_toolchain=False, run_id=os.environ.get("GITHUB_RUN_ID"), public_build_repository=REPOSITORY, public_build_commit=os.environ.get("GITHUB_SHA"), source_build_commit=BASE_COMMIT, source_build_run=BASE_RUN, runner_script=record(Path(__file__)))
    try:
        xcode = run(["xcodebuild", "-version"], out, "xcode-version")
        assert xcode.strip().splitlines() == ["Xcode 16.4", "Build version 16F6"]
        sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], out, "sdk-version")
        assert sdk.strip() == "18.5"
        compiler = Path(run(["xcrun", "--find", "clang"], out, "compiler-path").strip()).resolve()
        version = run([str(compiler), "--version"], out, "compiler-version")
        assert version.splitlines()[0] == "Apple clang version 17.0.0 (clang-1700.0.13.5)"
        assert str(compiler).startswith("/Applications/Xcode_16.4.app/")
        sdkroot = Path(run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], out, "sdk-path").strip()).resolve()
        receipt.update(compiler=record(compiler), compiler_version=version, xcode_version=xcode, sdk_version=sdk.strip(), sdkroot=str(sdkroot), matched_original_toolchain=True)
        root, artifact = public_receipt(work, out)
        receipt["public_input_artifact"] = artifact
        receipt["source"] = source(root, out)
        recipe_path = work / "receipt" / RECIPE_MEMBER
        recipe = json.loads(recipe_path.read_text().strip().rstrip(","))
        (out / "original-recipe.json").write_bytes(recipe_path.read_bytes())
        assert recipe["file"] == "${ROOT}/" + SOURCE_RELATIVE
        mappings = {"${ROOT}": str(root), "${TOOLCHAIN}": str(compiler.parent.parent), "${SDKROOT}": str(sdkroot)}
        command = []
        path_changes = []
        for original in recipe["arguments"]:
            mapped = original
            for token, physical in mappings.items():
                mapped = mapped.replace(token, physical)
            command.append(mapped)
            if mapped != original:
                path_changes.append(dict(original=original, replacement=mapped))
        assert Path(command[0]).resolve() == compiler
        target = out / "ether_inet_pr_module.o"
        output_index = command.index("-o") + 1
        original_output = command[output_index]
        command[output_index] = str(target)
        added_abi = [flag for flag in ABI if flag not in command]
        evidence_flags = ["-save-temps=obj", "-MD", "-MF", str(out / "ether_inet_pr_module.d")]
        command += added_abi + evidence_flags
        assert len([arg for arg in command if arg.endswith(".c")]) == 1
        assert "-c" in command and all(flag in command for flag in ABI)
        cwd = Path(recipe["directory"].replace("${ROOT}", str(root))).resolve()
        receipt["original_recipe"] = record(recipe_path)
        receipt["original_recipe_delta"] = dict(path_mappings=path_changes, output_path=dict(original=original_output, replacement=str(target)), added_user_required_flags=added_abi, added_evidence_flags=evidence_flags, removed_flags=[])
        receipt["actual_command"] = command
        receipt["actual_cwd"] = str(cwd)
        save(out / "actual-compile.command.json", command)
        result = subprocess.run(command, cwd=cwd, capture_output=True)
        (out / "compile.stdout.txt").write_bytes(result.stdout)
        (out / "compile.stderr.txt").write_bytes(result.stderr)
        receipt["compile_returncode"] = result.returncode
        result.check_returncode()
        assembly = out / "ether_inet_pr_module.s"
        text = assembly.read_text()
        assert re.search(r"\.ptrauth_kernel_abi_version\s+0\b", text)
        metadata = object_metadata(target)
        disassembly = run(["xcrun", "otool", "-tvV", str(target)], out, "object-disassembly")
        fp_lines = [line for line in disassembly.splitlines() if re.search(r"(?<![\w.])(?:[qdsbh](?:[0-9]|[12][0-9]|3[01])|v(?:[0-9]|[12][0-9]|3[01])(?:\.[0-9]+[bhsd])?)(?!\w)", line)]
        assert not fp_lines
        run(["xcrun", "nm", "-m", str(target)], out, "object-symbols")
        objects = list(out.rglob("*.o"))
        assert objects == [target]
        for suffix in (".i", ".bc"):
            temporary_source = out / ("ether_inet_pr_module" + suffix)
            if temporary_source.is_file():
                temporary_source.unlink()
        receipt.update(compiled=True, object=record(target), source_artifact=record(out / "public-patched-ether_inet_pr_module.c"), dependencies=record(out / "ether_inet_pr_module.d"), assembly=record(assembly), explicit_ptrauth_abi_version_flag=0, assembly_ptrauth_kernel_abi_version=0, object_metadata=dict(**metadata, fp_simd=len(fp_lines)), produced_kernel_object_count=len(objects), actual_compilation_count=1, packaged=False, hardware_executed=False)
    finally:
        save(out / "compile-result.json", receipt)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    main(parser.parse_args().out)
