#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Build the shared two-frame reference with the Apple iOS Simulator SDK; no A830 binary input."""
import argparse
import hashlib
import json
from pathlib import Path
import platform
import subprocess

HERE = Path(__file__).resolve().parent


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--shader", type=Path, default=HERE.parent / "graphics-texture/ui-texture.metal")
    args = parser.parse_args()
    out = args.out.resolve(); out.mkdir(parents=True, exist_ok=True)
    shader = args.shader.resolve()
    assert hashlib.sha256(shader.read_bytes()).hexdigest() == "e989881e7272d0da387e515dd5659fdb05aa18a0319c4acc55a53de3ea4025f1"
    sources = [HERE / "reference.mm", HERE / "load-case.h", HERE.parent / "graphics-load/encode-load.h",
               HERE.parent / "graphics-load/encode-load.mm", shader]
    report = {"commands": [], "sources_sha256": {str(p): hashlib.sha256(p.read_bytes()).hexdigest() for p in sources},
              "runtime": "not-run", "uses_a830_binary": False}

    def run(command):
        command = list(map(str, command))
        result = subprocess.run(command, capture_output=True, text=True)
        report["commands"].append({"argv": command, "returncode": result.returncode,
                                   "stdout": result.stdout, "stderr": result.stderr})
        print(result.stdout + result.stderr, end="", flush=True); result.check_returncode()
        return result.stdout.strip()

    try:
        sdk = run(["xcrun", "--sdk", "iphonesimulator", "--show-sdk-path"])
        run(["xcrun", "--sdk", "iphonesimulator", "metal", "-target", "air64-apple-ios18.0-simulator",
             "-std=ios-metal2.3", "-c", shader, "-o", out / "ui-load.air"])
        run(["xcrun", "--sdk", "iphonesimulator", "metallib", out / "ui-load.air", "-o", out / "ui-load.metallib"])
        run(["xcrun", "--sdk", "iphonesimulator", "clang++", "-target", platform.machine() + "-apple-ios18.0-simulator",
             "-isysroot", sdk, "-std=c++20", "-O2", "-fobjc-arc", "-fblocks", "-Wall", "-Wextra",
             HERE / "reference.mm", HERE.parent / "graphics-load/encode-load.mm",
             "-framework", "Foundation", "-framework", "Metal", "-o", out / "reference"])
        report["result"] = "passed"
    except Exception:
        report["result"] = "failed"
        raise
    finally:
        (out / "reference-build.json").write_text(json.dumps(report, indent=2) + "\n")


if __name__ == "__main__": main()
