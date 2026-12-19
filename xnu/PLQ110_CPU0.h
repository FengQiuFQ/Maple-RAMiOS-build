/* SPDX-License-Identifier: BSD-2-Clause */
/* CPU0 object compilation profile. Runtime board parameters come from the DT. */
#ifndef MAPLE_PLQ110_CPU0_H
#define MAPLE_PLQ110_CPU0_H

#define PLQ110_CPU0 1
/* Apple reset-vector monitor ABI is absent; ArmCpu uses PSCI. */
#define NO_MONITOR 1
#define ARM_ARCH_TIMER 1
#if defined(__arm64e__)
/* Select XNU's signed machine state ABI for the fileset link. */
#define HAS_APPLE_PAC 1
#endif
#define MAX_CPUS 1
#define MAX_CPU_CLUSTERS 1
#define MAX_L2_CLINE 6
/* XNU counter-state layout; Apple hardware counters are not selected. */
#define CPMU_PMC_COUNT 10
#define CORE_NCTRS 10
#define __ARM_ARCH__ 8
#define __ARM_VMSA__ 8
#define __ARM_VFP__ 4
#define __ARM_COHERENT_CACHE__ 1
#define __ARM_DEBUG__ 7
#define __ARM64_PMAP_SUBPAGE_L1__ 1

#endif
