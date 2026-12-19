#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/usr/lib/llvm-18/bin:$PATH"
pin=89072c191cee1c3472084d6248ee64d522401175
git init -q upstream
git -C upstream fetch -q --depth=1 https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110.git "$pin"
git -C upstream checkout -q --detach "$pin"
darwin=98f528dd3c367c22de8635254494b52a0d67e343
git init -q darwin
git -C darwin fetch -q --depth=1 https://github.com/UniXNU/DarwinBoot.git "$darwin"
git -C darwin checkout -q --detach "$darwin"
mkdir -p out/licenses
cp darwin/LICENSE out/licenses/DarwinBoot.txt
echo "$darwin" > out/darwinboot.txt
dir=$(python3 -B upstream/tools/ace6/mac/local/k90_loader_candidate.py)
cp "$dir"/{loader-candidate.efi,candidate.json,build.log,slot_choice.h} out/
cp upstream/LICENSE out/licenses/PLQ110.txt
cp upstream/hackios-xnu-kernel/LICENSE out/licenses/kernel.txt
cp README.md out/
echo "$pin" > out/upstream.txt
python3 -B slot-source.py "$dir" "$dir"
aarch64-linux-gnu-gcc -Os -static -s -Wall -Wextra -I "$dir" slots.c -o out/ace6-slots
python3 -B stage.py "$dir"
clang --target=aarch64-unknown-windows -ffreestanding -fno-builtin -fno-stack-protector \
    -fshort-wchar -mgeneral-regs-only -ffunction-sections -fdata-sections -O1 \
    -Wall -Wextra -Wno-unused-parameter -DDIRECT_PHONE_PLAT -DLOADER_VERSION='"plq110-slot"' \
    -I "$dir" -c handoff.c -o "$dir/handoff.obj"
lld-link /subsystem:efi_application /entry:efi_main /nodefaultlib /opt:ref /timestamp:0 \
    /out:out/return-a.efi "$dir/handoff.obj"
cp out/return-a.efi ../diagnostic/ace6Pkg/Diagnostic/
bash ../diagnostic/build.sh ../resident/stage-exit.py
cp ../diagnostic/Build/ace6Pkg/DEBUG_CLANGPDB/AARCH64/{DxeCore,Ace6Diagnostic}.efi out/
cp ../diagnostic/out/ace6-12g-display.fd out/ace6-12g-xnu.fd
cp ../diagnostic/out/licenses/* out/licenses/
cp ../diagnostic/out/FVMAIN.Fv.txt out/
# Leave the Mach-O in the ABL Kernel range and pass its PA in the final FD page.
sed '/^_Entry:$/a\  add x8, x5, #0x300, lsl #12\n  add x9, x1, #0x300, lsl #12\n  stur x9, [x8, #-48]\n  dsb sy\n  ic iallu\n  dsb sy\n  isb' \
    ../diagnostic/deps/mu/BootShim/BootShim.S > "$dir/handoff-shim.S"
clang --target=aarch64-linux-gnu -c "$dir/handoff-shim.S" -o "$dir/shim.o" \
    -DREQUIRES_KERNEL_HEADER=1 -DFD_BASE=0xA7100000 -DFD_SIZE=0x300000
llvm-objcopy -O binary "$dir/shim.o" out/BootShim.bin
python3 - <<'PY'
import struct
from pathlib import Path
shim = Path("out/BootShim.bin").read_bytes()
assert len(shim) % 16 == 0 and shim[56:60] == b"ARM\x64"
assert struct.unpack_from("<QQ", shim, 8) == (0xA7100000, len(shim) + 0x300000)
fd = Path("out/ace6-12g-xnu.fd")
data = fd.read_bytes()
assert data[-64:] == b"\xff" * 64
fd.write_bytes(data[:-64] + b"AC6XNU06" + data[-56:])
PY
cd out
llvm-readobj --file-headers loader-candidate.efi > pe.txt
grep 'Machine: IMAGE_FILE_MACHINE_ARM64' pe.txt
grep 'Subsystem: IMAGE_SUBSYSTEM_EFI_APPLICATION' pe.txt
llvm-readobj --file-headers return-a.efi > return-a-pe.txt
grep 'Subsystem: IMAGE_SUBSYSTEM_EFI_APPLICATION' return-a-pe.txt
sha256sum loader-candidate.efi candidate.json slot_choice.h ace6-slots return-a.efi DxeCore.efi Ace6Diagnostic.efi \
    ace6-12g-xnu.fd BootShim.bin > SHA256SUMS
