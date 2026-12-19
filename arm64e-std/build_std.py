#!/usr/bin/env python3
"""Build and export official Rust 1.94 arm64e iOS std; the input crate is empty."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shutil
import struct
import subprocess
import tomllib

HERE = Path(__file__).resolve().parent
TOOLCHAIN = "1.94.0-x86_64-pc-windows-msvc"
RUSTC_COMMIT = "4a4ef493e3a1488c6e321570238084b38948f6db"
TARGET = "arm64e-apple-ios"
SRC_SHA256 = "9412e2f7ad3aac30ad895006d5ef4ce05d044fed48141a41472936d1e1f63cb7"


def sha256(path):
    return hashlib.sha256(path.read_bytes()).hexdigest()


def run(args, log, env=None):
    args = [str(arg) for arg in args]
    result = subprocess.run(args, cwd=HERE, env=env, capture_output=True, text=True)
    log.append({"argv": args, "returncode": result.returncode,
                "stdout": result.stdout, "stderr": result.stderr})
    print("+ " + " ".join(args), flush=True)
    print(result.stdout + result.stderr, end="", flush=True)
    result.check_returncode()
    return result.stdout.strip()


def inspect_rlib(path):
    data = path.read_bytes()
    if data[:8] != b"!<arch>\n":
        raise ValueError("expected Rust archive: " + path.name)
    offset, count, metadata = 8, 0, []
    while offset < len(data):
        header = data[offset:offset + 60]
        size = int(header[48:58])
        member = data[offset + 60:offset + 60 + size]
        name = header[:16].decode().strip()
        if name.startswith("#1/"):
            name_bytes = int(name[3:])
            name = member[:name_bytes].rstrip(b"\0").decode()
            member = member[name_bytes:]
        if member[:4] == b"\xcf\xfa\xed\xfe":
            _, cpu, subtype, kind, commands, _, _, _ = struct.unpack_from("<8I", member)
            cursor, sections, symbols = 32, [], None
            for _ in range(commands):
                command, length = struct.unpack_from("<II", member, cursor)
                if command == 0x19:
                    section_count = struct.unpack_from("<I", member, cursor + 64)[0]
                    for i in range(section_count):
                        s = struct.unpack_from("<16s16s2Q8I", member, cursor + 72 + i * 80)
                        sections.append((s[0].rstrip(b"\0"), s[1].rstrip(b"\0"), s[8], s[7],
                                         member[s[4]:s[4] + s[3]]))
                if command == 0x2:
                    symbols = struct.unpack_from("<I", member, cursor + 12)[0]
                if command == 0x32:
                    platform, minimum = struct.unpack_from("<II", member, cursor + 8)
                    if (platform, minimum) != (2, 0x120600):
                        raise ValueError(f"iOS deployment target mismatch in {path.name}")
                cursor += length
            metadata_only = (name == "lib.rmeta" and (cpu, subtype, kind) == (0x100000c, 2, 1)
                and symbols == 0 and len(sections) == 1
                and sections[0][:4] == (b".rmeta", b"__DWARF", 0x02000000, 0)
                and sections[0][4].startswith(b"rust\x00\x00\x00\n"))
            if metadata_only:
                metadata.append({"member": name, "cpu_subtype": "0x2", "section": "__DWARF,.rmeta",
                                 "symbols": 0, "relocations": 0, "bytes": len(member)})
            else:
                if (cpu, subtype, kind) != (0x100000c, 0x80000002, 1):
                    raise ValueError(f"target ABI mismatch in {path.name}/{name}: {cpu:#x}/{subtype:#x}/{kind}")
                count += 1
        offset += 60 + size + (size & 1)
    return {"native_arm64e_objects": count, "rust_metadata_members": metadata}


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, default=HERE / "out")
    args = parser.parse_args()
    out = args.out.resolve()
    out.mkdir(parents=True, exist_ok=True)
    log = []
    report = {"status": "running", "toolchain": TOOLCHAIN, "target": TARGET,
              "deployment_target": "18.6", "input_crate": "empty", "project_code": False,
              "apple_sdk": False, "host": "x86_64-pc-windows-msvc"}
    try:
        run(["rustup", "toolchain", "install", TOOLCHAIN, "--profile", "minimal", "--component", "rust-src"], log)
        verbose = run(["rustup", "run", TOOLCHAIN, "rustc", "--version", "--verbose"], log)
        if f"commit-hash: {RUSTC_COMMIT}" not in verbose or "host: x86_64-pc-windows-msvc" not in verbose:
            raise ValueError("CI rustc differs from the pinned local compiler")
        report["rustc"] = verbose
        report["cargo"] = run(["rustup", "run", TOOLCHAIN, "cargo", "--version"], log)
        sysroot = Path(run(["rustup", "run", TOOLCHAIN, "rustc", "--print", "sysroot"], log))
        manifest = tomllib.loads((sysroot / "lib/rustlib/multirust-channel-manifest.toml").read_text())
        source = manifest["pkg"]["rust-src"]["target"]["*"]
        if source["xz_hash"] != SRC_SHA256:
            raise ValueError("official rust-src differs from the pinned compiler source")
        report["rust_src"] = {"url": source["xz_url"], "sha256": source["xz_hash"]}
        source_lock = sysroot / "lib/rustlib/src/rust/library/Cargo.lock"
        report["std_source_lock_sha256"] = sha256(source_lock)
        report["input_sha256"] = {name: sha256(HERE / name) for name in ("Cargo.toml", "src/lib.rs")}
        env = dict(os.environ, RUSTC_BOOTSTRAP="1", IPHONEOS_DEPLOYMENT_TARGET="18.6", CARGO_INCREMENTAL="0")
        for name in ("SDKROOT", "DEVELOPER_DIR", "RUSTFLAGS", "CARGO_ENCODED_RUSTFLAGS"):
            env.pop(name, None)
        run(["rustup", "run", TOOLCHAIN, "cargo", "build", "-Zbuild-std=std,panic_unwind",
             "--target", TARGET, "--release", "--manifest-path", HERE / "Cargo.toml",
             "--target-dir", out / "cargo-target"], log, env)
        deps = out / "cargo-target" / TARGET / "release/deps"
        destination = out / "sysroot/lib/rustlib" / TARGET / "lib"
        destination.mkdir(parents=True, exist_ok=True)
        files = {}
        for path in sorted(deps.iterdir()):
            if path.suffix not in (".rlib", ".rmeta") or path.name.startswith("libarm64e_std_fixture"):
                continue
            record = {"bytes": path.stat().st_size, "sha256": sha256(path)}
            if path.suffix == ".rlib":
                record.update(inspect_rlib(path))
            shutil.copy2(path, destination / path.name)
            files[path.name] = record
        for prefix in ("libstd-", "libcore-", "liballoc-", "libpanic_unwind-", "libunwind-", "libcompiler_builtins-"):
            if not any(name.startswith(prefix) and name.endswith(".rlib") for name in files):
                raise ValueError("missing target standard-library crate: " + prefix)
        report.update(status="passed", files=files, sysroot="sysroot", rustc_commit=RUSTC_COMMIT,
                      cpu_subtype="0x80000002", platform=2, minimum="18.6.0")
    except Exception:
        report["status"] = "failed"
        raise
    finally:
        report["commands"] = log
        (out / "report.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
        (out / "build.log").write_text("\n".join(x["stdout"] + x["stderr"] for x in log), encoding="utf-8")


if __name__ == "__main__":
    main()
