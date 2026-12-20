#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Install after the existing SMP/UI source overlay, before the first header pass."""
import argparse
from pathlib import Path
import shutil

from merge import stage


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    xnu, out = args.xnu.resolve(), args.out.resolve()
    report = stage(xnu / "osfmk/kern/work_interval.c", xnu / "pexpert/pexpert/arm64/PLQ110_SMP.h", out)
    for path in report["source"]:
        shutil.copyfile(out / "source" / path, xnu / path)


if __name__ == "__main__":
    main()
