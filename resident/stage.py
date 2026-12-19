#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Stage the PLQ110 resident launcher and the upstream high-memory claim."""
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
mu = Path("upstream/tools/ace6/mac/local/k90_mu_package.py").read_text()
claim = mu[mu.index("STATIC EFI_STATUS OsHighWindow (VOID)"):mu.index("STATIC EFI_STATUS OsMapUfs (VOID)")]
(pkg / "Diagnostic/HighWindow.inc").write_text(claim)
driver = Path("darwin/DarwinBootPkg/Driver")
for name in ("BootArgs.h", "BootVideo.h", "WindowSize.h", "PackedRamdisk.h"):
    shutil.copyfile(driver / name, pkg / "Diagnostic" / name)
entry = (driver / "Entry.S").read_text()
(pkg / "Diagnostic/Entry.S").write_text(entry + "\n.globl DarwinEnterEnd\nDarwinEnterEnd:\n")
db = (driver / "DarwinBoot.c").read_text()
def section(start, end):
    first = db.index(start)
    return db[first:db.index(end, first)]

(pkg / "Diagnostic/Darwin.inc").write_text(
    "// SPDX-License-Identifier: BSD-2-Clause-Patent\n"
    + section("#define WINDOW_SIZE", "STATIC EFI_HANDLE  mImage")
    + section("STATIC UINT32 U32", "STATIC\nEFI_STATUS\nReadBootVideo")
    + section("STATIC\nEFI_STATUS\nParseKernelHeader", "STATIC\nEFI_STATUS\nGetMap")
    + section("STATIC\nVOID\nPlaceImage", "// The table for free memory"))
inf = pkg / "Diagnostic/Diagnostic.inf"
inf.write_text(inf.read_text().replace("  PrintLib", "  DxeServicesLib\n  DxeServicesTableLib\n  PrintLib")
    .replace("  Diagnostic.c", "  Diagnostic.c\n  Entry.S")
    .replace("  SerialPortLib", "  SerialPortLib\n  TimerLib")
               .replace("  BaseLib", "  BaseLib\n  BaseMemoryLib")
               .replace("  MdePkg/MdePkg.dec", "  MdePkg/MdePkg.dec\n  MdeModulePkg/MdeModulePkg.dec"))
mem = pkg / "Library/MemoryMapLib/MemoryMapLib.c"
reference = Path("upstream/devices/ace6/mu/Library/MemoryMapLib/MemoryMapLib.c").read_text()
high, = [line for line in reference.splitlines() if '"HighRam_MapOnly"' in line]
mem.write_text(mem.read_text().replace("  // Register Regions",
    high + '\n  {"UFS", 0x01D84000, 0x3000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},'))
fdf = pkg / "ace6.fdf"
fdf.write_text(fdf.read_text().replace("0x00000000|$(FD_SIZE)", "0x00000000|0x002FB000")
    .replace("FV = FVMAIN_COMPACT", """FV = FVMAIN_COMPACT
0x002FB000|0x00004000
DATA = { 0x41, 0x43, 0x36, 0x54, 0x52, 0x45, 0x45, 0x31 }
0x002FF000|0x00001000
DATA = { 0x41, 0x43, 0x36, 0x53, 0x4C, 0x4F, 0x54, 0x31 }""")
    .replace("[FV.FVMAIN_COMPACT]", """FILE FREEFORM = 6761479B-9B11-4A3C-BC80-AFC55FC2E632 {
  SECTION RAW = ace6Pkg/Diagnostic/return-a.efi
}
[FV.FVMAIN_COMPACT]"""))
