#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Share the pinned PLQ110 slot parser between the Android reader and firmware."""
from pathlib import Path
import sys

source, out = map(Path, sys.argv[1:])
slot = (source / "ace6/loader-k90-ufs-slot.h").read_text()
header = slot[slot.index("#define PLQ110_GPT_MAX_ENTRY_BLOCKS"):slot.index("struct plq110_k90_gpt_device")]
parser = slot[slot.index("static inline bool\nplq110_gpt_header_any_ok"):slot.index(
    "static inline bool\nplq110_write_hc_lun_block_raw")]
out.mkdir(parents=True, exist_ok=True)
(out / "slot-parser.h").write_text(
    '#include "ace6/xnu26/plq110-ufs-gpt.h"\n' + header + parser)
swap = (source / "loader_slots.inc").read_text()
(out / "slot-preview.h").write_text(swap[:swap.index("static int\ngpt_write_slot_entries")])
