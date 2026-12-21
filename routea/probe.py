#!/usr/bin/env python3
"""Compile a standalone normal-Metal IOSurface/SharedEvent check; never install or run it."""
import argparse
import hashlib
import json
from pathlib import Path
import subprocess
import zipfile


HERE = Path(__file__).resolve().parent


def digest(path):
    with path.open("rb") as stream:
        return hashlib.file_digest(stream, "sha256").hexdigest()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    source = HERE / "iosurface-event-probe.mm"
    executable = output / "routea-iosurface-event-probe"
    sdk = subprocess.check_output(
        ["xcrun", "--sdk", "iphoneos", "--show-sdk-path"], text=True).strip()
    command = ["xcrun", "--sdk", "iphoneos", "clang++", "-target", "arm64e-apple-ios18.0",
               "-isysroot", sdk, "-std=c++17", "-fobjc-arc", "-O2", "-Wall", "-Wextra",
               "-framework", "Foundation", "-framework", "Metal", "-framework", "IOSurface",
               str(source), "-o", str(executable)]
    with (output / "build.log").open("w") as log:
        subprocess.run(command, check=True, stdout=log, stderr=subprocess.STDOUT)
    inspect = lambda *argv: subprocess.check_output(argv, text=True).strip()
    record = dict(format="Ace6IOSurfaceSharedEventProbeBuild/v1",
                  target="arm64e-apple-ios18.0", source_sha256=digest(source),
                  source_revision=inspect("git", "-C", str(HERE), "rev-parse", "HEAD"),
                  command=command, sha256=digest(executable), bytes=executable.stat().st_size,
                  uuid=inspect("xcrun", "dwarfdump", "--uuid", str(executable)),
                  load_commands=inspect("otool", "-l", str(executable)),
                  dependencies=inspect("otool", "-L", str(executable)),
                  installed=False, executed=False, target_policy_acceptance_observed=False)
    manifest = output / "probe-build.json"
    manifest.write_text(json.dumps(record, indent=2) + "\n")
    with zipfile.ZipFile(output / "a830-iosurface-event-probe.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        archive.write(executable, executable.name)
        archive.write(manifest, manifest.name)
        archive.write(source, source.name)
    print(json.dumps({key: record[key] for key in ("target", "sha256", "bytes", "executed")}))


if __name__ == "__main__":
    main()
