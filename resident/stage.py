#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage the PLQ110 slot-only launcher in the public 12 GB Mu package."""
from pathlib import Path
import shutil
import sys

src = Path(sys.argv[1])
ufs = src / "ace6/loader-k90-ufs-uefi.h"
code = ufs.read_text()
# Stop at UFS controller bring-up. The launcher discovers its own LUNs and
# never publishes an XNU mailbox or requires the Darwin partitions.
ufs.write_text(code[:code.index("struct plq110_k90_ufs_offer offer =")] + "return 1;\n}\n#endif\n")

pkg = Path("../diagnostic/ace6Pkg")
shutil.copyfile("Start.c", pkg / "Diagnostic/Diagnostic.c")
inf = pkg / "Diagnostic/Diagnostic.inf"
inf.write_text(inf.read_text().replace("  PrintLib", "  DxeServicesLib\n  PrintLib")
               .replace("  MdePkg/MdePkg.dec", "  MdePkg/MdePkg.dec\n  MdeModulePkg/MdeModulePkg.dec"))
mem = pkg / "Library/MemoryMapLib/MemoryMapLib.c"
mem.write_text(mem.read_text().replace("  // Register Regions",
    '  {"UFS", 0x01D84000, 0x3000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},'))
fdf = pkg / "ace6.fdf"
fdf.write_text(fdf.read_text().replace("0x00000000|$(FD_SIZE)", "0x00000000|0x002FF000")
    .replace("FV = FVMAIN_COMPACT", """FV = FVMAIN_COMPACT
0x002FF000|0x00001000
DATA = { 0x41, 0x43, 0x36, 0x53, 0x4C, 0x4F, 0x54, 0x31 }""")
    .replace("[FV.FVMAIN_COMPACT]", """FILE FREEFORM = 6761479B-9B11-4A3C-BC80-AFC55FC2E632 {
  SECTION RAW = ace6Pkg/Diagnostic/return-a.efi
}
[FV.FVMAIN_COMPACT]"""))
