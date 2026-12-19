#!/bin/bash
# SPDX-License-Identifier: MIT
set -euo pipefail
cd "$(dirname "$0")"
revision="$(git rev-parse HEAD)"
native_arch="$(uname -m)"
mkdir -p out/ios-arm64 out/ios-simulator out/macos

build() {
    local sdk="$1" target="$2" metal_target="$3" directory="$4" standard="$5"
    local sdkroot
    sdkroot="$(xcrun --sdk "$sdk" --show-sdk-path)"
    xcrun --sdk "$sdk" metal -target "$metal_target" -std="$standard" -c probe.metal -o "$directory/probe.air"
    xcrun --sdk "$sdk" metallib "$directory/probe.air" -o "$directory/probe.metallib"
    xcrun --sdk "$sdk" clang++ -target "$target" -isysroot "$sdkroot" -O2 -std=c++17 \
        -fobjc-arc -fblocks -Wall -Wextra -Werror -DPROBE_REVISION="\"$revision\"" \
        metal-probe.mm -framework Foundation -framework Metal -o "$directory/metal-probe"
    rm "$directory/probe.air"
    xcrun vtool -show-build "$directory/metal-probe" > "$directory/build-version.txt"
    file "$directory/metal-probe" > "$directory/file.txt"
}

build iphoneos arm64-apple-ios18.0 air64-apple-ios18.0 out/ios-arm64 ios-metal2.3
build iphonesimulator "$native_arch-apple-ios18.0-simulator" air64-apple-ios18.0-simulator out/ios-simulator ios-metal2.3
build macosx "$native_arch-apple-macos12.0" air64-apple-macos12.0 out/macos macos-metal2.3
{
    echo "source_revision=$revision"
    xcodebuild -version
    xcrun clang++ --version
    xcrun --sdk iphoneos --show-sdk-version
    xcrun --sdk iphonesimulator --show-sdk-version
    xcrun --sdk macosx --show-sdk-version
    shasum -a 256 metal-probe.mm probe.metal build.sh ci-validate.py
} > out/toolchain.txt
cp README.md out/README.md
