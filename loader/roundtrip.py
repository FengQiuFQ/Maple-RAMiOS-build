# SPDX-License-Identifier: MIT
"""Exercise only the Stage1 RAM download/upload protocol using AOSP fastboot."""
import argparse
import hashlib
from pathlib import Path
import re
import struct
import subprocess
import zlib


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--fastboot', default='fastboot')
    parser.add_argument('--output', type=Path, default=Path('usb-roundtrip'))
    args = parser.parse_args()
    args.output.mkdir(parents=True, exist_ok=True)
    source = args.output / 'probe-16m.bin'
    returned = args.output / 'probe-returned.bin'
    with source.open('wb') as stream:
        for block in range(4096):
            stream.write(struct.pack('<I', block) + hashlib.sha256(struct.pack('<I', block)).digest() * 127 + bytes(28))
    payload = source.read_bytes()
    expected_crc = zlib.crc32(payload)
    expected_sha = hashlib.sha256(payload).hexdigest()

    def run(*command):
        result = subprocess.run([args.fastboot, '-s', 'ACE6RAM01', *command],
                                capture_output=True, text=True, timeout=60)
        text = result.stdout + result.stderr
        print(text, end='')
        result.check_returncode()
        return text

    run('getvar', 'product')
    run('getvar', 'max-download-size')
    run('stage', str(source))
    length = run('getvar', 'ram-bytes')
    crc = run('getvar', 'ram-crc32')
    if not re.search(r'ram-bytes:\s*1000000\b', length):
        raise RuntimeError('Stage1 did not report the complete 16 MiB transfer')
    if not re.search(r'ram-crc32:\s*' + f'{expected_crc:08x}' + r'\b', crc, re.I):
        raise RuntimeError('Device RAM CRC32 differs')
    run('get_staged', str(returned))
    actual_sha = hashlib.sha256(returned.read_bytes()).hexdigest()
    if returned.stat().st_size != len(payload) or actual_sha != expected_sha:
        raise RuntimeError('Uploaded data differs from the generated probe')
    report = f'RAM ROUNDTRIP PASS bytes={len(payload)} crc32={expected_crc:08x} sha256={expected_sha}\n'
    (args.output / 'result.txt').write_text(report)
    print(report, end='')


if __name__ == '__main__':
    main()
