#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Public inputs only. This script never mounts a disk or loads a module.
set -euo pipefail
cd "$(dirname "$0")"
export CC=gcc-13 HOSTCC=gcc-13
export KBUILD_BUILD_USER=builder KBUILD_BUILD_HOST=seedvm KBUILD_BUILD_VERSION=1
export KBUILD_BUILD_TIMESTAMP='Thu Jan 1 00:00:00 UTC 1970' SOURCE_DATE_EPOCH=0
mkdir build out
python3 - <<'PY'
import hashlib,json,urllib.request
from pathlib import Path
for key, row in json.loads(Path('pins.json').read_text()).items():
    if key == 'qemu-windows':
        continue
    path=Path('build')/(key+'.tar')
    urllib.request.urlretrieve(row['url'],path)
    assert hashlib.sha256(path.read_bytes()).hexdigest()==row['sha256'],key
PY
for name in linux busybox apfsprogs linux-apfs-rw; do
    mkdir "build/$name"
    tar -xf "build/$name.tar" --strip-components=1 -C "build/$name"
done
make -C build/linux ARCH=x86_64 KCONFIG_ALLCONFIG="$PWD/kernel.config" allnoconfig
for key in BINFMT_ELF BINFMT_SCRIPT MODULES VIRTIO_BLK SERIAL_8250_CONSOLE FW_CFG_SYSFS FW_CFG_SYSFS_CMDLINE LIBCRC32C ZLIB_INFLATE BUFFER_HEAD NLS; do
    grep -qx "CONFIG_$key=y" build/linux/.config
done
make -C build/linux ARCH=x86_64 -j"$(nproc)" bzImage modules
make -C build/linux HOSTCC=gcc-13 usr/gen_init_cpio
make -C build/linux-apfs-rw KERNEL_DIR="$PWD/build/linux" -j"$(nproc)"
make -C build/busybox KCONFIG_ALLCONFIG="$PWD/busybox.config" allnoconfig
make -C build/busybox CC=gcc-13 -j"$(nproc)"
make -C build/busybox CONFIG_PREFIX="$PWD/build/root" install
for tool in mkapfs apfsck; do
    make -C "build/apfsprogs/$tool" CC=gcc-13 CFLAGS=-O2 LDFLAGS=-static GIT_COMMIT=b9c4cb4 -j"$(nproc)"
done
root="$PWD/build/root"
mkdir -p "$root"/{dev,proc,sys,tmp,mnt/data,lib/modules,sbin}
cp init "$root/init"
chmod 755 "$root/init"
cp build/linux-apfs-rw/apfs.ko "$root/lib/modules/"
cp build/apfsprogs/mkapfs/mkapfs build/apfsprogs/apfsck/apfsck "$root/sbin/"
python3 - <<'PY'
from pathlib import Path
import os
root=Path('build/root').resolve()
lines=[]
for path in sorted(root.rglob('*'),key=lambda p:(len(p.parts),p.as_posix())):
    name='/'+path.relative_to(root).as_posix()
    assert ' ' not in str(path)
    mode=path.lstat().st_mode&0o7777
    if path.is_symlink(): lines.append(f'slink {name} {os.readlink(path)} 0777 0 0')
    elif path.is_dir(): lines.append(f'dir {name} {mode:04o} 0 0')
    else: lines.append(f'file {name} {path} {mode:04o} 0 0')
lines.append('nod /dev/console 0600 0 0 c 5 1')
Path('build/initramfs.list').write_text('\n'.join(lines)+'\n')
PY
build/linux/usr/gen_init_cpio -t 0 build/initramfs.list | gzip -n -9 > out/initramfs.cpio.gz
cp build/linux/arch/x86/boot/bzImage out/kernel
cp build/linux/.config out/kernel.config
cp build/busybox/.config out/busybox.config
cp pins.json out/
mkdir out/licenses
cp build/linux/COPYING out/licenses/Linux-COPYING
cp build/linux/LICENSES/preferred/GPL-2.0 out/licenses/GPL-2.0
cp build/busybox/LICENSE out/licenses/BusyBox-LICENSE
cp build/apfsprogs/LICENSE out/licenses/apfsprogs-LICENSE
cp build/linux-apfs-rw/LICENSE out/licenses/linux-apfs-rw-LICENSE
gcc-13 --version > out/compiler.txt
python3 - <<'PY'
import hashlib,json
from pathlib import Path
p=Path('out')
files={f.name:hashlib.sha256(f.read_bytes()).hexdigest() for f in p.iterdir() if f.is_file()}
Path('out/build-info.json').write_text(json.dumps({'arch':'x86_64','pins':json.loads(Path('pins.json').read_text()),'sha256':files,'contains_template':False,'guest_executed':False},indent=2)+'\n')
PY
(cd out && sha256sum kernel initramfs.cpio.gz kernel.config busybox.config pins.json build-info.json compiler.txt > SHA256SUMS)
echo 'Public guest toolchain built; no template, APFS image or device access occurred.'
