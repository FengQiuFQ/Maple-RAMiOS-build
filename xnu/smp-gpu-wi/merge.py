#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Merge the existing GPU observer into the successful full SMP/UI WI TU."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path

HERE = Path(__file__).resolve().parent
UI_SHA256 = "a2b2533ed607f5c3541b1fc3980c76152caac0fe85fc053320e1373705a6e1ef"
PROFILE_SHA256 = "8425045539f58ba0fec8619dda1865770b3cbb8eba57db966a24316f563736f1"
OBSERVER_SHA256 = "f88ed0db38955a2f550ffac137a9a1747fb73ce2b30392da6e36ce90fde1a976"
INC_SHA256 = "0c29dd18c8f89a8d5fc19f0d035d38b0665f439d6903640595af99168ea8e2c0"
HEADER_SHA256 = "9ccd97e2e6979c1eee61f18b414216b01c811072ea46f3fa65d947cab24a0208"
HEADER = '#include <kern/work_interval.h>\n'
DECL = '#include "Ace6GpuWorkInterval.h"\n'
INCLUDE = '\n#include "Ace6GpuWorkInterval.inc"\n'
CALL = '\tace6_gpu_interval_observe(kwi_args, work_interval->wi_create_flags);\n'
NATIVE = '\tmachine_work_interval_notify(thread, kwi_args);\n'


def digest(data):
    return hashlib.sha256(data).hexdigest()


def function(text, name):
    start = text.index("\n" + name + "(") + 1
    body = text.index("\n{\n", start)
    end = text.index("\n}\n", body) + 3
    return text[start:end]


def merge(data):
    assert digest(data) == UI_SHA256
    original = data.decode()
    assert original.count(HEADER) == original.count(NATIVE) == 1
    text = original.replace(HEADER, HEADER + DECL, 1).replace(NATIVE, CALL + NATIVE, 1) + INCLUDE
    assert text.replace(DECL, "", 1).replace(CALL, "", 1).removesuffix(INCLUDE) == original
    for name in ("kern_work_interval_create", "kern_work_interval_set_workload_id"):
        assert function(text, name) == function(original, name)
    notify = function(text, "kern_work_interval_notify")
    assert notify.count(CALL) == notify.count(NATIVE) == 1
    assert notify.index("get_task_uniqueid") < notify.index("get_task_version") < notify.index("thread_get_urgency") < notify.index(CALL) < notify.index(NATIVE)
    assert notify.replace(CALL, "", 1) == function(original, "kern_work_interval_notify")
    return text


def stage(ui_source, profile, out):
    data, profile_data = ui_source.read_bytes(), profile.read_bytes()
    assert digest(profile_data) == PROFILE_SHA256
    assert "#define MAX_CPUS 8" in profile_data.decode() and "#define MAX_CPU_CLUSTERS 2" in profile_data.decode()
    merged = merge(data)
    header = (HERE / "Ace6GpuWorkInterval.h").read_bytes()
    implementation = (HERE / "Ace6GpuWorkInterval.inc").read_bytes()
    assert digest(header) == HEADER_SHA256 and digest(implementation) == INC_SHA256
    source = out / "source/osfmk/kern"
    source.mkdir(parents=True, exist_ok=True)
    records = {}
    for name, body in (("work_interval.c", merged.encode()),
                       ("Ace6GpuWorkInterval.h", header),
                       ("Ace6GpuWorkInterval.inc", implementation)):
        (source / name).write_bytes(body)
        records["osfmk/kern/" + name] = {"bytes": len(body), "sha256": digest(body)}
    patch = "".join(difflib.unified_diff(data.decode().splitlines(True), merged.splitlines(True),
        fromfile="a/osfmk/kern/work_interval.c", tofile="b/osfmk/kern/work_interval.c"))
    (out / "gpu-wi-after-smp-ui.patch").write_text(patch, encoding="utf-8", newline="\n")
    notify = function(merged, "kern_work_interval_notify")
    record = {"xnu": "43a90889846e00bfb5cf1d255cdc0a701a1e05a4 / 11417.140.69",
              "smp_revision": "90d736964eadf415911d35a1bf32342920e4e595",
              "smp_successful_run": "50576183429", "ui_source_sha256": UI_SHA256,
              "profile_sha256": PROFILE_SHA256, "observer_original_sha256": OBSERVER_SHA256,
              "source": records, "whole_translation_unit": True,
              "observer_implementation": "SMP atomic timestamp-pair observer included in native work_interval.c",
              "standalone_observer_object": False, "ui_create_and_workload_functions_unchanged": True,
              "notify": {"gpu_observe_calls": notify.count(CALL), "native_notify_calls": notify.count(NATIVE),
                         "original_id_creator_urgency_checks_preserved": True,
                         "type": "adopted kernel work_interval->wi_create_flags"},
              "actual_source_call_sites": [
                  {"function": "kern_work_interval_notify", "target": target,
                   "line": merged[:merged.index(call)].count("\n") + 1}
                  for target, call in (("ace6_gpu_interval_observe", CALL),
                                       ("machine_work_interval_notify", NATIVE))],
              "definitions_in_work_interval_o": ["_ace6_gpu_interval_observe", "_ace6_gpu_work_interval_stats",
                                                "_annibale_perfctl_gpu_interactive_active"],
              "exclude": ["old CPU0 work_interval.o", "standalone Ace6GpuWorkInterval.o", "old Ace6GpuInteractive.o"],
              "compiled": False, "kernel_executed": False, "device_executed": False}
    (out / "merge.json").write_text(json.dumps(record, indent=2) + "\n")
    return record


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--ui-source", type=Path, required=True)
    parser.add_argument("--profile", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    args = parser.parse_args()
    print(json.dumps(stage(args.ui_source, args.profile, args.out), indent=2))


if __name__ == "__main__":
    main()
