#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
export CLANG_BIN=/usr/lib/llvm-18/bin/
export PATH="$CLANG_BIN:$PATH"
fetch() {
    git init -q "$1"
    git -C "$1" fetch -q --depth=1 "https://github.com/$2.git" "$3"
    git -C "$1" checkout -q --detach FETCH_HEAD
}
mkdir -p deps out/licenses
fetch deps/mu int57214152/uefi-ktm 2732b26ad6a17b191db89287cfce763777cc9a9b
fetch deps/edk microsoft/mu_basecore 42d6d889f7c1f27e3226b44074b8a0ffe21cd988
fetch deps/plus microsoft/mu_plus 566cf5c8c2c8adf8e1a337ced1d147bc6246856f
fetch deps/oem microsoft/mu_oem_sample 9292f9254adb94c5e5bb09a370b9662fcd66a953
git -C deps/edk submodule update --init --depth 1 --jobs 3 \
    BaseTools/Source/C/BrotliCompress/brotli MdeModulePkg/Library/BrotliCustomDecompressLib/brotli \
    MdePkg/Library/BaseFdtLib/libfdt MdePkg/Library/MipiSysTLib/mipisyst
python3 stage.py
if (( $# )); then python3 "$1"; fi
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
cp Build/ace6Pkg/DEBUG_CLANGPDB/FV/SILICIUM_UEFI.fd out/ace6-12g-display.fd
cp Build/ace6Pkg/DEBUG_CLANGPDB/FV/FVMAIN.Fv.txt out/
cp licenses/* out/licenses/
cp deps/edk/License.txt out/licenses/mu-basecore.txt
cp deps/plus/LICENSE.txt out/licenses/mu-plus.txt
cp deps/oem/LICENSE.txt out/licenses/mu-oem.txt
cp SOURCES.md out/
(cd out && sha256sum ace6-12g-display.fd | tee SHA256SUMS)
test "$(stat -c %s out/ace6-12g-display.fd)" = 3145728
