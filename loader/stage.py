# SPDX-License-Identifier: MIT
"""Stage the pinned open transport, physical keys and GOP menu on the PLQ110 map."""
from pathlib import Path
import re
import shutil
import struct
import sys

menu = sys.argv[1] == 'menu'
root = Path(__file__).resolve().parent
ref = root / 'deps/haki'
mu = root / 'deps/mu'
board = root / 'ace6Pkg'
usb = root / 'ace6UsbPkg'
shutil.copytree(root.parent / 'diagnostic/ace6Pkg', board, dirs_exist_ok=True)
shutil.copytree(ref / 'uefi/files/ace6UsbPkg', usb, dirs_exist_ok=True)
for subdir in ('Usbfn', 'Include/Library', 'Include/Device'):
    (usb / subdir).mkdir(parents=True, exist_ok=True)
for name in ('Dwc3Core.c', 'Dwc3Endpoint.c', 'UsbfnDwc3Dxe.c', 'UsbfnDwc3Dxe.h'):
    shutil.copyfile(ref / 'usb/dwc3' / name, usb / 'Usbfn' / name)
shutil.copyfile(ref / 'usb/dwc3/Dwc3.h', usb / 'Include/Device/Dwc3.h')
shutil.copyfile(ref / 'usb/dwc3/PlatformUsbfnLib.h', usb / 'Include/Library/PlatformUsbfnLib.h')
shutil.copyfile(root / 'ace6.dec', usb / 'ace6.dec')
shutil.copyfile(root / 'templates/UsbfnDwc3Dxe.inf', usb / 'Usbfn/UsbfnDwc3Dxe.inf')
for name in ('UsbRam.c', 'MemorySummary.inc'):
    shutil.copyfile(root / name, usb / 'UsbRam' / name)
if menu:
    unit = usb / 'UsbRam/UsbRam.c'
    unit.write_text('#define ACE6_MENU\n' + unit.read_text())
    shutil.copyfile(root.parent / 'menu/Menu.inc', usb / 'UsbRam/Menu.inc')
    buttons = (ref / 'input/Ace6Buttons.h').read_text().replace('#include <stdint.h>', '')
    (usb / 'UsbRam/Ace6Buttons.h').write_text(buttons)
    shutil.copyfile(mu / 'Silicon/Silicium/SiliciumPkg/Library/FrameBufferSerialPortLib/Font.h', usb / 'UsbRam/MenuFont.h')
    inf = usb / 'UsbRam/UsbRam.inf'
    inf.write_text(inf.read_text().replace('  TimerLib', '  ResetSystemLib\n  TimerLib')
                   .replace('  MdePkg/MdePkg.dec', '  MdePkg/MdePkg.dec\n  MdeModulePkg/MdeModulePkg.dec'))
shutil.copyfile(root / 'UsbRamContract.h', usb / 'Include/UsbRamContract.h')

# Microsoft OS 1.0 extended properties: use the public AOSP fastboot WinUSB GUID.
name = 'DeviceInterfaceGUIDs\0'.encode('utf-16le')
data = '{F72FE0D4-CBCB-407D-8814-9ED673D0DD6B}\0\0'.encode('utf-16le')
prop = struct.pack('<IIH', 14 + len(name) + len(data), 7, len(name)) + name
prop += struct.pack('<I', len(data)) + data
props = struct.pack('<IHHH', 10 + len(prop), 0x100, 5, 1) + prop
(usb / 'Include/WindowsUsbProperties.h').write_text(
    '// SPDX-License-Identifier: MIT\nSTATIC CONST UINT8 MsProperties[] = {' +
    ','.join(str(b) for b in props) + '};\n')

common = (mu / 'Silicon/Silicium/SiliciumPkg/SiliciumPkg.dsc.inc').read_text()
marker = re.search(r'^\[Components\]', common, re.M)
defaults = re.sub(r'(?ms)^\[PcdsDynamicExDefault\].*?(?=^\[|\Z)', '', common[:marker.start()])
(board / 'Include').mkdir(exist_ok=True)
(board / 'Include/Silicium-stage1.dsc.inc').write_text(defaults)
modules = ('EmbeddedPkg/MetronomeDxe/MetronomeDxe.inf',
           'ace6UsbPkg/Usbfn/UsbfnDwc3Dxe.inf',
           'ace6UsbPkg/UsbRam/UsbRam.inf')
dsc = (board / 'ace6.dsc').read_text().replace('Build/ace6Pkg', 'Build/ace6UsbPkg')
dsc = dsc.replace('Maple Ace 6 GOP diagnostic', 'Maple Ace 6 RAM menu' if menu else 'Maple Ace 6 USB RAM Stage1')
dsc = dsc.replace('  ace6Pkg/Diagnostic/Diagnostic.inf', '')
dsc += '\n'.join('  ' + path for path in modules) + '\n'
dsc += '\n[LibraryClasses]\n  PlatformUsbfnLib|ace6UsbPkg/Library/PlatformUsbfnLib/PlatformUsbfnLib.inf\n'
(board / 'ace6.dsc').write_text(dsc)
fdf = (board / 'ace6.fdf').read_text().replace('INF ace6Pkg/Diagnostic/Diagnostic.inf',
    '\n'.join('INF ' + path for path in modules))
(board / 'ace6.fdf').write_text(fdf)

# These read-only clock/reset status addresses are explicit public UsbGate facts.
mapfile = board / 'Library/MemoryMapLib/MemoryMapLib.c'
memory = mapfile.read_text().replace('  // Register Regions',
    '  {"USB_Clock_Status", 0x00100000, 0x00080000, AddDev, MMAP_IO, UNCACHEABLE, MmIO, NS_DEVICE},\n\n  // Register Regions')
mapfile.write_text(memory)
