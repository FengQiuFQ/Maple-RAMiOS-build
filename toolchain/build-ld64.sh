#!/usr/bin/env bash
# Run on an Ubuntu 22.04 x86_64 CI host, or inside ubuntu:22.04.
# This builds Linux host tools from public sources. No Apple SDK is an input.
set -euo pipefail

test "$(uname -m)" = x86_64
test "$(getconf GNU_LIBC_VERSION)" = 'glibc 2.35'
base="$(cd "$(dirname "$0")" && pwd)"
work="$base/build-ld64"
prefix="$base/ld64-linux-x86_64"
jobs="$(nproc)"
cctools=0fe50cedee82d016acf572be976ec19e6878eb5e
dispatch=024805abec6daa9cdda569fd736b9c7686dfd735

sudo=()
if (( EUID != 0 )); then sudo=(sudo); fi
"${sudo[@]}" apt-get update
"${sudo[@]}" apt-get install -y --no-install-recommends \
  ca-certificates git build-essential clang-14 make ninja-build \
  autoconf automake libtool libtool-bin pkg-config flex bison \
  python3 python3-venv binutils file libbsd-dev uuid-dev zlib1g-dev

mkdir -p "$work" "$prefix"
python3 -m venv "$work/cmake"
"$work/cmake/bin/python" -m pip install --disable-pip-version-check cmake==3.31.6

fetch() {
  git init -q "$work/$1"
  git -C "$work/$1" fetch -q --depth=1 "$2" "$3"
  git -C "$work/$1" checkout -q --detach FETCH_HEAD
  test "$(git -C "$work/$1" rev-parse HEAD)" = "$3"
}
fetch libdispatch https://github.com/swiftlang/swift-corelibs-libdispatch.git "$dispatch"
fetch cctools-port https://github.com/tpoechtrager/cctools-port.git "$cctools"

export CC=/usr/bin/clang-14 CXX=/usr/bin/clang++-14
"$work/cmake/bin/cmake" -G Ninja -S "$work/libdispatch" -B "$work/libdispatch-build" \
  -DCMAKE_BUILD_TYPE=Release -DCMAKE_INSTALL_PREFIX="$prefix" \
  -DCMAKE_INSTALL_LIBDIR=lib -DCMAKE_C_COMPILER="$CC" -DCMAKE_CXX_COMPILER="$CXX" \
  -DBUILD_SHARED_LIBS=ON -DBUILD_TESTING=OFF -DENABLE_SWIFT=OFF
"$work/cmake/bin/cmake" --build "$work/libdispatch-build" --parallel "$jobs"
"$work/cmake/bin/cmake" --install "$work/libdispatch-build"

cd "$work/cctools-port/cctools"
./configure --prefix="$prefix" --target=arm64-apple-darwin --program-prefix= \
  --disable-lto-support --disable-tapi-support --disable-xar-support \
  --with-libdispatch="$prefix" --with-libblocksruntime="$prefix"
make -j"$jobs" PROGRAM_PREFIX=
make install PROGRAM_PREFIX=

mkdir -p "$prefix/share/ld64-build" "$prefix/share/licenses"
cp config.log "$prefix/share/ld64-build/"
cp "$base/build-ld64.sh" "$prefix/share/ld64-build/"
for repo in cctools-port libdispatch; do
  mkdir -p "$prefix/share/licenses/$repo"
  (
    cd "$work/$repo"
    find . -maxdepth 2 -type f \( -iname '*license*' -o -iname '*copying*' \) \
      -exec cp --parents '{}' "$prefix/share/licenses/$repo/" \;
  )
done

# Bundle non-glibc ELF dependencies, including libuuid absent from the local
# bookworm runtime. The WSL invocation uses that existing runtime's loader/libc.
ldd "$prefix/bin/ld" > "$prefix/share/ld64-build/ldd.txt"
while read -r name arrow path rest; do
  [[ "$arrow" == '=>' && "$path" == /* ]] || continue
  case "$name" in libc.so.6|libm.so.6|libpthread.so.0|libdl.so.2|librt.so.1) continue ;; esac
  if [[ "$(readlink -f "$path")" != "$(readlink -f "$prefix/lib/$name")" ]]; then
    cp -L "$path" "$prefix/lib/$name"
  fi
done < "$prefix/share/ld64-build/ldd.txt"

# Query the built linker with a real arm64e cross-segment pointer, not just -v.
cat > "$work/entry.s" <<'ASM'
.text
.p2align 2
.globl _start
_start:
ret
.data
.p2align 3
.quad _start
ASM
"$CC" --target=arm64e-apple-ios18.0 -c "$work/entry.s" -o "$work/entry.o"
"$prefix/bin/ld" -arch arm64e -static -pie -kernel -add_split_seg_info \
  -platform_version ios 18.0 18.0 -e _start -pagezero_size 0 \
  -image_base 0xfffffff007004000 \
  -rename_section __TEXT __text __TEXT_EXEC __text \
  -segment_order __TEXT:__DATA:__LINKEDIT:__TEXT_EXEC \
  -o "$prefix/share/ld64-build/kernel-query.macho" "$work/entry.o"

readelf --version-info "$prefix/bin/ld" "$prefix"/lib/*.so* \
  > "$prefix/share/ld64-build/elf-versions.txt"
python3 - "$prefix" <<'PY'
import json, re, struct, sys
from pathlib import Path
p = Path(sys.argv[1]) / 'share/ld64-build'
b = (p / 'kernel-query.macho').read_bytes()
magic, cpu, subtype, kind, count = struct.unpack_from('<5I', b)
assert (magic, cpu, subtype & 0xff, kind) == (0xfeedfacf, 0x100000c, 2, 2)
commands, formats, offset = {}, set(), 32
for _ in range(count):
    cmd, size = struct.unpack_from('<II', b, offset)
    commands[cmd] = offset
    offset += size
assert {0x5, 0x1e, 0x80000034} <= commands.keys() and 0xe not in commands
assert struct.unpack_from('<II', b, commands[0x5] + 8) == (6, 68)
assert struct.unpack_from('<I', b, commands[0xb] + 28)[0] == 0
fixups = struct.unpack_from('<I', b, commands[0x80000034] + 8)[0]
starts = fixups + struct.unpack_from('<I', b, fixups + 4)[0]
for i in range(struct.unpack_from('<I', b, starts)[0]):
    segment = struct.unpack_from('<I', b, starts + 4 + 4 * i)[0]
    if segment:
        formats.add(struct.unpack_from('<H', b, starts + segment + 6)[0])
assert formats == {7}, formats
split, split_size = struct.unpack_from('<II', b, commands[0x1e] + 8)
assert split_size > 1 and b[split] == 0x7f
versions = {tuple(map(int, v.split('.'))) for v in re.findall(r'\bGLIBC_(\d+(?:\.\d+)+)', (p / 'elf-versions.txt').read_text())}
assert max(versions) <= (2, 36), max(versions)
(p / 'capabilities.json').write_text(json.dumps({'architecture': 'arm64e', 'type': 'MH_EXECUTE',
    'LC_UNIXTHREAD': True, 'LC_LOAD_DYLINKER': False, 'split_info_v2_bytes': split_size,
    'chained_pointer_formats': sorted(formats), 'max_GLIBC_required': '.'.join(map(str, max(versions)))}, indent=2) + '\n')
PY

{
  printf 'cctools-port %s\nlibdispatch %s\ncmake 3.31.6\n' "$cctools" "$dispatch"
  "$prefix/bin/ld" -v 2>&1
  file "$prefix/bin/ld"
  "$CC" --version
  getconf GNU_LIBC_VERSION
  dpkg-query -W clang-14 libc6 libstdc++6 libbsd0 libmd0 libuuid1 zlib1g
} > "$prefix/share/ld64-build/manifest.txt"
cd "$prefix"
find bin lib share -type f ! -name SHA256SUMS -print0 | sort -z | xargs -0 sha256sum > SHA256SUMS
tar -C "$base" -czf "$base/ld64-linux-x86_64.tar.gz" ld64-linux-x86_64
printf 'Built %s\n' "$base/ld64-linux-x86_64.tar.gz"
