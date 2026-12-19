# SPDX-License-Identifier: MIT
"""Reuse pinned Silicium library defaults without its component list."""
from pathlib import Path
import re

root = Path(__file__).resolve().parent
mu = root / 'deps/mu'
common = (mu / 'Silicon/Silicium/SiliciumPkg/SiliciumPkg.dsc.inc').read_text()
marker = re.search(r'^\[Components\]', common, re.M)
defaults = common[:marker.start()]
defaults = re.sub(r'(?ms)^\[PcdsDynamicExDefault\].*?(?=^\[|\Z)', '', defaults)
target = root / 'ace6Pkg/Include'
target.mkdir(exist_ok=True)
(target / 'Silicium-stage1.dsc.inc').write_text(
    '# Generated from uefi-ktm@2732b26; original notices retained.\n' + defaults)
