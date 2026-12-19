#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage the PLQ110 OS DXE core in the board package, leaving Mu unchanged."""
from pathlib import Path
import shutil
import sys

upstream = Path(__file__).resolve().parent / "upstream"
sys.path.insert(0, str(upstream / "tools/ace6/mac/local"))
import os_stage1

pkg = Path("ace6Pkg")
core = Path("deps/edk/MdeModulePkg/Core")
dest = pkg / "OsDxe"
shutil.copytree(core / "Dxe", dest)
shutil.copyfile(core / "PrivateInclude/MemoryBin.h", dest / "MemoryBin.h")
main = dest / os_stage1.MAIN
main.write_bytes(os_stage1.patch_main(main.read_bytes()))
shutil.copyfile(os_stage1.TIMER, main.with_name("Plq110OsEbs.h"))
for path in (pkg / "ace6.dsc", pkg / "ace6.fdf"):
    path.write_text(os_stage1.one(path.read_text(), "MdeModulePkg/Core/Dxe/DxeMain.inf",
                                 os_stage1.MODULE))
