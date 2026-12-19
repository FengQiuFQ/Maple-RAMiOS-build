#!/usr/bin/env bash
set -euo pipefail
cd "$(dirname "$0")"
export CLANG_BIN=/usr/lib/llvm-18/bin/
export PATH="$CLANG_BIN:$PATH"

fetch() {
    git init -q "$1"
    git -C "$1" fetch -q --depth=1 "https://github.com/$2.git" "$3"
    git -C "$1" checkout -q --detach FETCH_HEAD
}

fetch mu int57214152/uefi-ktm 2732b26ad6a17b191db89287cfce763777cc9a9b
fetch sun IssacL04/UniXNU-sm8750-common 669bceeaadc298e085f33d393c941eaca9e2c08c
fetch main UniXNU/UniXNU 137740473de6ce9026484f69eb3c5d1703cf77ee
fetch loader UniXNU/DarwinBoot 98f528dd3c367c22de8635254494b52a0d67e343
fetch edk microsoft/mu_basecore 42d6d889f7c1f27e3226b44074b8a0ffe21cd988
git -C edk submodule update --init --depth 1 --jobs 3 \
    BaseTools/Source/C/BrotliCompress/brotli MdePkg/Library/BaseFdtLib/libfdt MdePkg/Library/MipiSysTLib/mipisyst

mkdir -p out/licenses stage/EFI/BOOT stage/EFI/UniXNU/Payloads
dtc -I dts -O dtb -i sun/dts -o out/ktm-12g.dtb ktm-12g.dts
PYTHONPATH=main/scripts python3 - <<'PY'
import tomllib
from pathlib import Path
from unixnu.bootimg import compile_shim
mu = Path('mu')
config = tomllib.loads((mu / 'Resources/Configs/ktm.toml').read_text())
fd = config['uefi_fd']
shim = compile_shim(mu, fd['base'], fd['size'], config['boot_shim']['requires_kernel_header'], Path('.'))
Path('out/BootShim.bin').write_bytes(shim)
PY

export WORKSPACE="$PWD"
export EDK_TOOLS_PATH="$PWD/edk/BaseTools" CONF_PATH="$PWD/Conf"
export PACKAGES_PATH="$PWD/main/package:$PWD/loader:$PWD/edk"
export PYTHON_COMMAND=python3
export PATH="$EDK_TOOLS_PATH/BinWrappers/PosixLike:$EDK_TOOLS_PATH/Source/C/bin:$PATH"
make -s -C "$EDK_TOOLS_PATH/Source/C" -j4
mkdir -p Conf
for f in target tools_def build_rule; do cp "$EDK_TOOLS_PATH/Conf/$f.template" "Conf/$f.txt"; done
build -a AARCH64 -t CLANGPDB -b RELEASE -n 4 -p UniXNUPkg/UniXNUPkg.dsc -m UniXNUPkg/Application/UniXNU/UniXNU.inf
build -a AARCH64 -t CLANGPDB -b RELEASE -n 4 -p DarwinBootPkg/DarwinBoot.dsc -m DarwinBootPkg/Driver/DarwinBoot.inf
cp Build/UniXNU/RELEASE_CLANGPDB/AARCH64/UniXNU.efi stage/EFI/BOOT/BOOTAA64.EFI
cp build/DarwinBoot/RELEASE_CLANGPDB/AARCH64/DarwinBoot.efi stage/EFI/UniXNU/Payloads/
cp unixnu.toml stage/EFI/UniXNU/
mformat -C -T 16384 -v UNIXNUKTM -N 6113 -i menu.fat ::
mcopy -i menu.fat -s stage/EFI ::/
mdir -i menu.fat -/ ::/EFI

# KtmRamDiskDxe expects a 64-byte envelope with separate FAT and header CRCs.
python3 - <<'PY'
from pathlib import Path
import struct, zlib
fat = Path('menu.fat').read_bytes()
header = bytearray(struct.pack('<16sIIQI28x', b'UNIXNU-KTM-RD01', 1, 64, len(fat), zlib.crc32(fat)))
struct.pack_into('<I', header, 36, zlib.crc32(header))
Path('out/ktm-menu.ramdisk').write_bytes(header + fat)
PY
for repo in mu sun main loader; do cp "$repo/LICENSE" "out/licenses/$repo.txt"; done
cp edk/License.txt out/licenses/edk.txt
(cd out && sha256sum BootShim.bin ktm-12g.dtb ktm-menu.ramdisk | tee SHA256SUMS)
