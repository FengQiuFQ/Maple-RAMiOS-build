#!/usr/bin/env bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
export PATH="/usr/lib/llvm-18/bin:$PATH"
pin=89072c191cee1c3472084d6248ee64d522401175
git init -q upstream
git -C upstream fetch -q --depth=1 https://github.com/SUlTlUS/hackios-oneplus-ace6-plq110.git "$pin"
git -C upstream checkout -q --detach "$pin"
mkdir -p out/licenses
dir=$(python3 -B upstream/tools/ace6/mac/local/k90_loader_candidate.py)
cp "$dir"/{loader-candidate.efi,candidate.json,build.log,slot_choice.h} out/
cp upstream/LICENSE out/licenses/PLQ110.txt
cp upstream/hackios-xnu-kernel/LICENSE out/licenses/kernel.txt
cp README.md out/
echo "$pin" > out/upstream.txt
cd out
llvm-readobj --file-headers loader-candidate.efi > pe.txt
grep 'Machine: IMAGE_FILE_MACHINE_ARM64' pe.txt
grep 'Subsystem: IMAGE_SUBSYSTEM_EFI_APPLICATION' pe.txt
sha256sum loader-candidate.efi candidate.json slot_choice.h > SHA256SUMS
