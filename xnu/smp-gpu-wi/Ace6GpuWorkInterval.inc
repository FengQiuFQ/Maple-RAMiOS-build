/* SPDX-License-Identifier: APSL-2.0 */
/* Notify-only state from hackios-xnu-kernel@5f0a777 annibale_cpufreq.c.
 * XNU 11417 supplies completed notifications, not START/UPDATE instances.
 * This observer owns no scheduler callback, governor, or frequency vote.
 */
#include <kern/clock.h>
#include <kern/startup.h>
#include <os/atomic_private.h>
#include <sys/work_interval.h>

struct ace6_gpu_work_interval_stats ace6_gpu_work_interval_stats;
static uint64_t wake_gap_abs, run_gap_abs, overrun_abs;
/* before/last belong to one sample. Normal WI notifications run concurrently
 * on SMP; publish the two complete 64-bit timestamps in one lock-free update. */
typedef unsigned __int128 interval_stamp_t;
static interval_stamp_t frame_at[4] __attribute__((aligned(16)));
_Static_assert(__alignof__(frame_at) >= 16, "WI timestamp-pair alignment");
_Static_assert(__atomic_always_lock_free(sizeof(interval_stamp_t), 0),
    "WI timestamp pair requires inline 16-byte atomics");

static void __startup_func
interval_timebase_init(void)
{
	nanoseconds_to_absolutetime(8ULL * NSEC_PER_MSEC, &wake_gap_abs);
	nanoseconds_to_absolutetime(50ULL * NSEC_PER_MSEC, &run_gap_abs);
	nanoseconds_to_absolutetime(32ULL * NSEC_PER_MSEC, &overrun_abs);
}
STARTUP(EARLY_BOOT, STARTUP_RANK_MIDDLE, interval_timebase_init);

static int
interactive_kind(uint32_t type)
{
	return type == WORK_INTERVAL_TYPE_CA_RENDER_SERVER ? 0 :
	       type == WORK_INTERVAL_TYPE_CA_CLIENT ? 1 :
	       type == WORK_INTERVAL_TYPE_HID_DELIVERY ? 2 :
	       type == WORK_INTERVAL_TYPE_FRAME_COMPOSITOR ? 3 : -1;
}

static bool
interval_frame(int kind, uint64_t now)
{
	interval_stamp_t observed = __atomic_load_n(&frame_at[kind], __ATOMIC_RELAXED);
	for (;;) {
		uint64_t before = (uint64_t)observed;
		uint64_t last = (uint64_t)(observed >> 64);
		/* A delayed notifier must not replace a newer sample; equal stamps
		 * retain the original <8ms coalescing and two-sample running rule. */
		if (last != 0 && (now <= last || now - last < wake_gap_abs)) {
			return before != 0 && last - before <= run_gap_abs;
		}
		interval_stamp_t next = ((interval_stamp_t)now << 64) | last;
		if (__atomic_compare_exchange_n(&frame_at[kind], &observed, next, false,
		    __ATOMIC_RELAXED, __ATOMIC_RELAXED)) {
			return last != 0 && now - last <= run_gap_abs;
		}
	}
}

void
ace6_gpu_interval_observe(const struct kern_work_interval_args *wi,
    uint32_t create_flags)
{
	os_atomic_inc(&ace6_gpu_work_interval_stats.notifications, relaxed);
	uint32_t type = create_flags & WORK_INTERVAL_TYPE_MASK;
	uint64_t now = mach_absolute_time();
	int kind = interactive_kind(type);
	bool running = kind >= 0 && interval_frame(kind, now);
	if (!running && type != WORK_INTERVAL_TYPE_COREAUDIO) {
		return;
	}
	uint64_t elapsed = wi->finish > wi->start ? wi->finish - wi->start : 0;
	uint64_t budget = wi->deadline > wi->start ? wi->deadline - wi->start : 0;
	if ((wi->deadline != 0 && wi->finish > wi->deadline) ||
	    (budget > 0 && elapsed * 4 >= budget * 3)) {
		uint64_t until = now + overrun_abs;
		uint64_t current = os_atomic_load(&ace6_gpu_work_interval_stats.overrun_until, relaxed);
		while (current < until && !os_atomic_cmpxchg(
		    &ace6_gpu_work_interval_stats.overrun_until, current, until, relaxed)) {
			current = os_atomic_load(&ace6_gpu_work_interval_stats.overrun_until, relaxed);
		}
		os_atomic_inc(&ace6_gpu_work_interval_stats.overruns, relaxed);
	}
}

bool
annibale_perfctl_gpu_interactive_active(uint64_t now)
{
	return now < os_atomic_load(&ace6_gpu_work_interval_stats.overrun_until, relaxed);
}
