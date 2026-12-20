#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Build the one complete SMP/UI+GPU WI TU with its original Apple make recipe."""
import argparse
import json
from pathlib import Path
import shutil
import struct
import subprocess
import sys

from merge import HEADER_SHA256, INC_SHA256, PROFILE_SHA256, digest

SOURCE_SHA256 = "137ce0bd128c35158eef18371977a9be143b773782f29c862cebbe0656477106"
GPU_EXPORTS = {"_ace6_gpu_interval_observe", "_ace6_gpu_work_interval_stats",
               "_annibale_perfctl_gpu_interactive_active"}
CPU_EXPORTS = {"_kern_port_name_to_work_interval", "_kern_work_interval_create", "_kern_work_interval_destroy",
               "_kern_work_interval_explicit_join", "_kern_work_interval_get_flags_from_port",
               "_kern_work_interval_get_policy", "_kern_work_interval_get_thread_group", "_kern_work_interval_join",
               "_kern_work_interval_notify", "_kern_work_interval_release", "_kern_work_interval_set_name",
               "_kern_work_interval_set_workload_id", "_work_interval_get_priority", "_work_interval_get_recount_tracks",
               "_work_interval_port_type_render_server", "_work_interval_thread_terminate"}


def record(path):
    data = path.read_bytes()
    return dict(path=str(path), bytes=len(data), sha256=digest(data))


def object_record(path):
    data = path.read_bytes()
    assert struct.unpack_from("<4I", data) == (0xfeedfacf, 0x100000c, 0xc0000002, 1)
    sections, at = [], 32
    for _ in range(struct.unpack_from("<I", data, 16)[0]):
        command, size = struct.unpack_from("<2I", data, at)
        if command == 0x19:
            for index in range(struct.unpack_from("<I", data, at + 64)[0]):
                row = at + 72 + 80 * index
                name, segment, va, length, offset, align, reloc, count = struct.unpack_from("<16s16sQQ4I", data, row)
                sections.append(dict(name=name.rstrip(b"\0").decode(), va=va, length=length,
                                     offset=offset, reloc=reloc, count=count))
        elif command == 2:
            symoff, nsyms, stroff, _ = struct.unpack_from("<4I", data, at + 8)
        at += size
    symbols = []
    for index in range(nsyms):
        string, kind, section, desc, value = struct.unpack_from("<IBBHQ", data, symoff + 16 * index)
        name = data[stroff + string:data.index(0, stroff + string)].decode()
        symbols.append((name, kind, section, desc, value))
    exports = {name for name, kind, _, desc, _ in symbols if not kind & 0xe0 and kind & 1 and kind & 14 and not desc & 0x80}
    imports = {name for name, kind, _, _, _ in symbols if not kind & 0xe0 and kind & 1 and not kind & 14}

    def function(name):
        _, _, section, _, start = next(s for s in symbols if s[0] == name and s[1] & 14 == 14)
        text = sections[section - 1]
        end = min((s[4] for s in symbols if s[2] == section and s[1] & 14 == 14 and s[4] > start),
                  default=text["va"] + text["length"])
        calls = []
        for index in range(text["count"]):
            site, flags = struct.unpack_from("<2I", data, text["reloc"] + 8 * index)
            if flags >> 28 == 2 and flags >> 27 & 1 and start <= text["va"] + site < end:
                calls.append(dict(offset=text["va"] + site - start, target=symbols[flags & 0xffffff][0]))
        offset = text["offset"] + start - text["va"]
        body = data[offset:offset + end - start]
        casp = [at for at in range(0, len(body), 4)
                if struct.unpack_from("<I", body, at)[0] & 0xffe0fc00 == 0x48207c00]
        return dict(calls=sorted(calls, key=lambda row: row["offset"]), casp_offsets=casp)

    notify = function("_kern_work_interval_notify")
    observer = function("_ace6_gpu_interval_observe")
    names = [row["target"] for row in notify["calls"]]
    assert names.count("_ace6_gpu_interval_observe") == names.count("_machine_work_interval_notify") == 1
    assert names.index("_thread_get_urgency") < names.index("_ace6_gpu_interval_observe") < names.index("_machine_work_interval_notify")
    assert len(observer["casp_offsets"]) == 2
    assert exports == CPU_EXPORTS | GPU_EXPORTS and not GPU_EXPORTS & imports
    assert not any("atomic" in name for name in imports)
    typed, = [s["length"] for s in sections if s["name"] == "__kalloc_type"]
    assert typed == 128
    return dict(**record(path), kernel_abi0=True, exports=sorted(exports), imports=sorted(imports),
                typed_allocation_bytes=typed, notify=notify, observer=observer)


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--xnu", required=True, type=Path)
    parser.add_argument("--kernel", required=True, type=Path)
    parser.add_argument("--out", required=True, type=Path)
    parser.add_argument("--make-args", required=True, help="original osfmk component arguments as JSON")
    args = parser.parse_args()
    xnu, kernel, out = (p.resolve() for p in (args.xnu, args.kernel, args.out))
    source = xnu / "osfmk/kern/work_interval.c"
    inputs = {source: SOURCE_SHA256, source.with_name("Ace6GpuWorkInterval.inc"): INC_SHA256,
              source.with_name("Ace6GpuWorkInterval.h"): HEADER_SHA256,
              xnu / "pexpert/pexpert/arm64/PLQ110_SMP.h": PROFILE_SHA256}
    for path, expected in inputs.items():
        assert digest(path.read_bytes()) == expected, path
    out.mkdir(parents=True, exist_ok=True)
    directory = kernel / "osfmk/RELEASE"
    make_args = json.loads(args.make_args)
    commands = [["make", "build_all_recurse_into_mach", *make_args],
                ["make", "-W", str(source), "work_interval.o", *make_args]]
    for label, command in zip(("mach-mig", "work-interval"), commands):
        (out / (label + ".command.json")).write_text(json.dumps(command, indent=2) + "\n")
        result = subprocess.run(command, cwd=directory, stdout=subprocess.PIPE, stderr=subprocess.STDOUT)
        (out / (label + ".log")).write_bytes(result.stdout)
        if result.returncode:
            sys.stdout.buffer.write(result.stdout)
            raise SystemExit(result.returncode)
    for path in inputs:
        shutil.copyfile(path, out / path.name)
    for name in ("work_interval.o", "work_interval.o.json"):
        shutil.copyfile(directory / name, out / name)
    recipe = json.loads((out / "work_interval.o.json").read_text().strip().rstrip(","))
    assert "ARM64_BOARD_CONFIG_PLQ110_SMP" in recipe["arguments"]
    assert (Path(recipe["directory"]) / recipe["file"]).resolve() == source
    report = dict(whole_translation_unit=True, standalone_observer_object=False,
                  source_inputs={str(p.relative_to(xnu)): record(p) for p in inputs},
                  recipe=record(out / "work_interval.o.json"), object=object_record(out / "work_interval.o"),
                  kernel_linked=False, image_packed=False, device_executed=False)
    (out / "report.json").write_text(json.dumps(report, indent=2) + "\n")
    print(json.dumps(report, indent=2))


if __name__ == "__main__":
    main()
