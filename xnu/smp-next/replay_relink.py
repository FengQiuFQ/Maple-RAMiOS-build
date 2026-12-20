#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Replay the one native link command; retain its original flags and inputs."""
import argparse
import json
from pathlib import Path
import subprocess

parser = argparse.ArgumentParser(description=__doc__)
parser.add_argument("--toolchain", type=Path, required=True, help="matching Apple toolchain usr directory")
parser.add_argument("--sdk", type=Path, required=True, help="matching iPhoneOS SDK")
parser.add_argument("--output", type=Path, required=True)
args = parser.parse_args()
bundle = Path(__file__).resolve().parent
record = json.loads((bundle / "link.json").read_text())
mapping = {"${ROOT}": str(bundle / "root"), "${TOOLCHAIN}": str(args.toolchain.resolve()), "${SDKROOT}": str(args.sdk.resolve())}
command = []
for value in record["arguments"]:
    for token, path in mapping.items():
        value = value.replace(token, path)
    command.append(value)
command[command.index("-o")+1] = str(args.output.resolve())
subprocess.run(command, cwd=bundle / "root" / record["cwd"], check=True)
