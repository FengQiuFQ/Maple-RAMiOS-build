#!/usr/bin/env bash
# SPDX-License-Identifier: GPL-2.0-only
# Extract the official installer in public CI; do not execute its installer.
set -euo pipefail
cd "$(dirname "$0")"
mkdir qemu-source qemu-portable
python3 - <<'PY'
import hashlib,json,urllib.request
from pathlib import Path
p=json.loads(Path('pins.json').read_text())['qemu-windows']
f=Path('qemu-source/setup.exe')
urllib.request.urlretrieve(p['url'],f)
assert f.stat().st_size==p['bytes']
assert hashlib.sha512(f.read_bytes()).hexdigest()==p['sha512']
PY
7z x qemu-source/setup.exe -oqemu-source/extracted -y
python3 - <<'PY'
import hashlib,json,shutil
from pathlib import Path
tree=Path('qemu-source/extracted')
systems=list(tree.rglob('qemu-system-x86_64.exe'))
assert len(systems)==1
src=systems[0].parent
out=Path('qemu-portable')
for name in ('qemu-system-x86_64.exe','qemu-img.exe'):
    shutil.copy2(src/name,out/name)
for f in src.glob('*.dll'): shutil.copy2(f,out/f.name)
for name in ('share','lib'):
    if (src/name).is_dir(): shutil.copytree(src/name,out/name)
for name in ('COPYING','COPYING.LIB','LICENSE','README.txt'):
    if (src/name).is_file(): shutil.copy2(src/name,out/name)
assert list(out.rglob('bios-256k.bin'))
manifest={f.relative_to(out).as_posix():hashlib.sha256(f.read_bytes()).hexdigest() for f in out.rglob('*') if f.is_file()}
(out/'portable-info.json').write_text(json.dumps({'origin':json.loads(Path('pins.json').read_text())['qemu-windows'],'sha256':manifest,'installer_executed':False},indent=2)+'\n')
shutil.make_archive('qemu-windows-portable','zip',out)
z=Path('qemu-windows-portable.zip')
print(f'{z}: {z.stat().st_size} bytes; SHA256 {hashlib.sha256(z.read_bytes()).hexdigest()}')
assert z.stat().st_size < 100*1024**2,'Report size before allocating a larger host artifact'
PY
