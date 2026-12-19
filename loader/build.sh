#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
export CLANG_BIN=/usr/lib/llvm-18/bin/
export PATH="$CLANG_BIN:$PATH"
fetch() {
    git init -q "$1"
    git -c http.version=HTTP/1.1 -c credential.helper= -c 'credential.helper=!gh auth git-credential' -C "$1" fetch -q --depth=1 "https://github.com/$2.git" "$3"
    git -C "$1" checkout -q --detach FETCH_HEAD
}
mkdir -p deps out/licenses
fetch deps/haki iidamie/hakios-device-ace6 31c961e43d9cef6e04c7d0930211f7b999531fd8
fetch deps/mu int57214152/uefi-ktm 2732b26ad6a17b191db89287cfce763777cc9a9b
fetch deps/edk microsoft/mu_basecore 42d6d889f7c1f27e3226b44074b8a0ffe21cd988
fetch deps/plus microsoft/mu_plus 566cf5c8c2c8adf8e1a337ced1d147bc6246856f
fetch deps/oem microsoft/mu_oem_sample 9292f9254adb94c5e5bb09a370b9662fcd66a953
git -c http.version=HTTP/1.1 -c credential.helper= -c 'credential.helper=!gh auth git-credential' -C deps/edk submodule update --init --depth 1 --jobs 3 \
    BaseTools/Source/C/BrotliCompress/brotli MdeModulePkg/Library/BrotliCustomDecompressLib/brotli \
    MdePkg/Library/BaseFdtLib/libfdt MdePkg/Library/MipiSysTLib/mipisyst
python3 stage.py
export WORKSPACE="$PWD"
export EDK_TOOLS_PATH="$PWD/deps/edk/BaseTools" CONF_PATH="$PWD/Conf"
export PACKAGES_PATH="$PWD:$PWD/deps/edk:$PWD/deps/plus:$PWD/deps/oem:$PWD/deps/mu/Silicon/Silicium"
export PYTHON_COMMAND=python3
export PATH="$EDK_TOOLS_PATH/BinWrappers/PosixLike:$EDK_TOOLS_PATH/Source/C/bin:$PATH"
make -s -C "$EDK_TOOLS_PATH/Source/C" -j4
mkdir -p Conf
for f in target tools_def build_rule; do cp "$EDK_TOOLS_PATH/Conf/$f.template" "Conf/$f.txt"; done
build -a AARCH64 -t CLANGPDB -b DEBUG -n 4 -p ace6Pkg/ace6.dsc \
    -D ENABLE_SECUREBOOT=0 -D FD_BASE=0xA7100000 -D FD_SIZE=0x300000 -D FD_BLOCKS=0x300
cp Build/ace6UsbPkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd out/ace6-12g-menu.fd
cp Build/ace6UsbPkg/DEBUG_CLANGPDB/FV/FVMAIN.Fv.txt out/
cp ../diagnostic/licenses/* out/licenses/
cp deps/haki/usb/dwc3/LICENSE* out/licenses/
cp deps/edk/License.txt out/licenses/mu-basecore.txt
cp deps/plus/LICENSE.txt out/licenses/mu-plus.txt
cp deps/oem/LICENSE.txt out/licenses/mu-oem.txt
cp ../menu/licenses/* out/licenses/
cp deps/mu/Silicon/Silicium/SiliciumPkg/Library/FrameBufferSerialPortLib/Font.h out/licenses/ktm-framebuffer-font.h
cp SOURCES.md out/USB-SOURCES.md
cp USAGE.md out/USB-USAGE.md
cp ../menu/SOURCES.md ../menu/USAGE.md roundtrip.py out/
cp Build/ace6UsbPkg/DEBUG_CLANGPDB/FV/Guid.xref out/
clang --target=aarch64-linux-gnu -c deps/mu/BootShim/BootShim.S -o out/BootShim.elf -DREQUIRES_KERNEL_HEADER=1 -DFD_BASE=0xA7100000 -DFD_SIZE=0x300000
llvm-objcopy -O binary out/BootShim.elf out/BootShim.bin
python3 -c "from pathlib import Path; import gzip; p=Path('out'); (p/'ace6-12g-menu.Image.gz').write_bytes(gzip.compress((p/'BootShim.bin').read_bytes()+(p/'ace6-12g-menu.fd').read_bytes(),mtime=0))"
(cd out && sha256sum ace6-12g-menu.fd BootShim.bin ace6-12g-menu.Image.gz | tee SHA256SUMS)
test "$(stat -c %s out/ace6-12g-menu.fd)" = 3145728
