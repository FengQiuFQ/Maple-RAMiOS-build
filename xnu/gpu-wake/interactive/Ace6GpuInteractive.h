/* SPDX-License-Identifier: APSL-2.0 */
#pragma once
#include <stdbool.h>
#include <stdint.h>
#ifdef KERNEL_PRIVATE
#include <machine/machine_routines.h>
#endif

#ifdef __cplusplus
extern "C" {
#endif

/* A decoded physical down, raw-coordinate move, or up; not a report/IRQ tick. */
void ace6_gpu_touch_event(void);
uint64_t annibale_cpufreq_touched(void);

/* The framebuffer's accepted 0/1 display-power request, as in DirectPlatform. */
void ace6_gpu_interactive_display_power(bool on);
uint64_t ace6_gpu_touch_last(void);

/* The real perfcontrol owner calls these at its successful governor start/stop.
 * This observer neither registers callbacks nor starts a CPU governor. */
void ace6_gpu_interactive_owner_started(void);
void ace6_gpu_interactive_owner_stopped(void);
#ifdef KERNEL_PRIVATE
void ace6_gpu_interactive_work_interval_notify(perfcontrol_state_t,
    perfcontrol_work_interval_t);
void ace6_gpu_interactive_work_interval_ctl(perfcontrol_state_t,
    perfcontrol_work_interval_instance_t);
#endif
void annibale_perfctl_work_interval(uint32_t op, uint32_t wi_type,
    uint64_t start, uint64_t finish, uint64_t deadline);
bool annibale_perfctl_gpu_interactive_active(uint64_t now);

#ifdef __cplusplus
}
#endif
