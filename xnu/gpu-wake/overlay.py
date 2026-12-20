#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""PLQ110 event-driven wake overlay; the original HFI owns every vote."""
import hashlib

HFI_SHA256 = "e7ac61bcf20f6275215b4e1d6309c63d75cc8ab84fbd5347b192b4fd615a23ad"
WI_SHA256 = "25f66b323e82170d3d599c763c4688ecee3868b3e5440f8c7511b40d5c6c4a03"


def replace(text, old, new):
    assert text.count(old) == 1, old
    return text.replace(old, new)


def hfi(data):
    assert hashlib.sha256(data).hexdigest() == HFI_SHA256
    text = data.decode()
    text = replace(text,
        " * acting at most every 100 ms, on the GPU time of the submissions retired since (TS_RETIRE):",
        " * sampling load every 100 ms from retired GPU time (TS_RETIRE). A real submission wakes\n"
        " * to the existing step floor immediately; real touch can raise any lower step immediately:")
    text = replace(text,
        "void\nadreno8_speed_tick(void)\n{",
        "static void\nadreno8_speed_update(bool submitting)\n{")
    floor = ("\tfloor = adreno8_speed_floor < 1 ? 1 : adreno8_speed_floor > adreno8_speed_asked ? adreno8_speed_asked : adreno8_speed_floor;\n"
             "\tstep_floor = MIN(MAX(floor, 3u), adreno8_speed_asked);\n")
    text = replace(text, floor, "")
    text = replace(text, "\ttouched = annibale_cpufreq_touched();\n", floor + "\ttouched = annibale_cpufreq_touched();\n")
    text = replace(text, "\tstep_floor = MIN(MAX(floor, 3u), adreno8_speed_asked);\n",
        "\tstep_floor = adreno8_speed_asked < 3u ? adreno8_speed_asked : floor < 3u ? 3u : floor;\n")
    text = replace(text,
        "\t\tif (!interactive_boost || adreno8_speed_now > 1 || adreno8_speed_limit == 1) {\n",
        "\t\tuint32_t wake_want = touch_boost ? adreno8_speed_asked : step_floor;\n"
        "\t\tif ((!submitting && !interactive_boost) || wake_want <= adreno8_speed_now ||\n"
        "\t\t    adreno8_speed_limit <= adreno8_speed_now) {\n")
    text = replace(text,
        "\tif (permille >= SPEED_UP_PERMILLE || interactive_boost) {\n",
        "\tif (permille >= SPEED_UP_PERMILLE || submitting || interactive_boost) {\n")
    text = replace(text, "\t\tload_want = MIN(adreno8_speed_now, step_floor);\n",
        "\t\tload_want = adreno8_speed_now < step_floor ? adreno8_speed_now : step_floor;\n")
    text = replace(text, "\twant = MIN(MAX(want, floor), MIN(adreno8_speed_limit, batt_limit));\n",
        "\twant = want < floor ? floor : want;\n"
        "\twant = want > adreno8_speed_limit ? adreno8_speed_limit : want;\n"
        "\twant = want > batt_limit ? batt_limit : want;\n")
    text = replace(text,
        "/* Only submissions call adreno8_speed_tick(); the processor governor's tick lowers an idle GPU's vote. */",
        "/* The external call is the actual submit path, already under AnnibaleGPU's lock. */\n"
        "void\nadreno8_speed_tick(void)\n{\n\tadreno8_speed_update(true);\n}\n\n"
        "/* The existing idle owner does not manufacture a pending submission. */")
    text = replace(text, "\t\tadreno8_speed_tick();\n", "\t\tadreno8_speed_update(false);\n")
    return text


def work_interval(data):
    assert hashlib.sha256(data).hexdigest() == WI_SHA256
    text = replace(data.decode(), '#include <kern/work_interval.h>\n',
        '#include <kern/work_interval.h>\n#include "Ace6GpuWorkInterval.h"\n')
    return replace(text,
        "\t/* called without interrupts disabled */\n"
        "\tmachine_work_interval_notify(thread, kwi_args);\n",
        "\t/* called without interrupts disabled; the adopted kernel WI owns the type. */\n"
        "\tace6_gpu_interval_observe(kwi_args, work_interval->wi_create_flags);\n"
        "\tmachine_work_interval_notify(thread, kwi_args);\n")
