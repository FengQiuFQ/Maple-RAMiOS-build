/* SPDX-License-Identifier: APSL-2.0 */
#pragma once
#include <stdbool.h>
#include <kern/work_interval.h>

struct ace6_gpu_work_interval_stats {
	uint64_t notifications;
	uint64_t overruns;
	uint64_t overrun_until;
};

extern struct ace6_gpu_work_interval_stats ace6_gpu_work_interval_stats;

/* Called only after kern_work_interval_notify's ID and creator checks.
 * create_flags comes from the adopted kernel object, not the notify payload. */
void ace6_gpu_interval_observe(const struct kern_work_interval_args *wi,
    uint32_t create_flags);

bool annibale_perfctl_gpu_interactive_active(uint64_t now);
