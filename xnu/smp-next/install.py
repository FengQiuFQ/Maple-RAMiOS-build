#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Apply the staged SMP overlay inside a new, prepared public CI build checkout."""
import argparse
from pathlib import Path
import shutil
import subprocess

from overlay import stage, PROFILE, TRANSFORMS, UI, PERF


def revision(path):
    return subprocess.check_output(['git', '-C', str(path), 'rev-parse', 'HEAD'], text=True).strip()


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xnu', type=Path, required=True)
    parser.add_argument('--armcpu', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    assert revision(args.xnu) == '43a90889846e00bfb5cf1d255cdc0a701a1e05a4'
    assert revision(args.armcpu.parent) == '5f3702697ed80fd2e98594de1af7e32b4b77b08b'
    source = stage(args.xnu.resolve(), args.armcpu.resolve(), args.out.resolve())
    for path in (*PROFILE, *TRANSFORMS, *UI, *PERF):
        shutil.copy2(source / 'xnu' / path, args.xnu / path)
    shutil.copy2(source / 'ArmCpu/ArmCpu.cpp', args.armcpu)


if __name__ == '__main__':
    main()
