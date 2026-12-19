#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Run the exact probe on an iOS simulator and the macOS runner; preserve JSONL."""
import json
from pathlib import Path
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
OUT = ROOT / "out"


def command(args, timeout=120):
    return subprocess.run(args, text=True, capture_output=True, timeout=timeout)


def validate(name, args):
    stdout_path = OUT / f"{name}.jsonl"
    stderr_path = OUT / f"{name}.stderr.txt"
    with stdout_path.open("w") as stdout, stderr_path.open("w") as stderr:
        try:
            result = subprocess.run(args, stdout=stdout, stderr=stderr, timeout=120)
        except subprocess.TimeoutExpired:
            return {"status": "timed_out", "timeout_seconds": 120}
    records = [json.loads(line) for line in stdout_path.read_text().splitlines() if line.strip()]
    errors = [row for row in records if row.get("event") == "error"]
    if result.returncode == 2 and errors and errors[-1].get("stage") == "device":
        return {"status": "no_metal_device", "exit_code": result.returncode}
    if result.returncode:
        return {"status": "failed", "exit_code": result.returncode, "errors": errors}
    assert records[-1] == {"event": "result", "exit_code": 0, "passed": True}
    pixels = [row for row in records if row.get("event") == "pixel_readback"]
    assert len(pixels) == 2 and all(row["correct"] for row in pixels), pixels
    frames = [row for row in records if row.get("event") == "frame" and row["phase"] == "measured"]
    assert len(frames) == 120 and all(row["completion_handler_called"] for row in frames)
    summaries = [row for row in records if row.get("event") == "timing_summary" and row["phase"] == "measured"]
    assert len(summaries) == 1 and summaries[0]["readback_commands_in_samples"] == 0
    device = next(row["name"] for row in records if row.get("event") == "device")
    return {"status": "passed", "exit_code": 0, "device": device, "timing": summaries[0]}


def main():
    report = {}
    creation = command(["xcrun", "simctl", "create", "MetalProbe-CI",
                        "com.apple.CoreSimulator.SimDeviceType.iPhone-16",
                        "com.apple.CoreSimulator.SimRuntime.iOS-18-5"])
    (OUT / "simulator-create.txt").write_text(creation.stdout + creation.stderr)
    assert creation.returncode == 0, creation.stderr
    simulator = creation.stdout.strip()
    try:
        boot = command(["xcrun", "simctl", "boot", simulator])
        assert boot.returncode == 0, boot.stderr
        ready = command(["xcrun", "simctl", "bootstatus", simulator, "-b"], timeout=240)
        (OUT / "simulator-boot.txt").write_text(ready.stdout + ready.stderr)
        assert ready.returncode == 0, ready.stderr
        report["ios_simulator"] = validate("ios-simulator", ["xcrun", "simctl", "spawn", simulator,
            str(OUT / "ios-simulator/metal-probe"), str(OUT / "ios-simulator/probe.metallib")])
        report["macos"] = validate("macos", [str(OUT / "macos/metal-probe"), str(OUT / "macos/probe.metallib")])
    finally:
        command(["xcrun", "simctl", "shutdown", simulator])
        command(["xcrun", "simctl", "delete", simulator])
        (OUT / "validation.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))
    return int(any(row["status"] not in ("passed", "no_metal_device") for row in report.values()))


if __name__ == "__main__":
    sys.exit(main())
