/* SPDX-License-Identifier: BSD-2-Clause */
/* SM8750 6+2 compilation profile. Physical identities come from the PLQ110 DT. */
#ifndef MAPLE_PLQ110_SMP_H
#define MAPLE_PLQ110_SMP_H

#define PLQ110_SMP 1
#define NO_MONITOR 1
#define ARM_ARCH_TIMER 1
#if defined(__arm64e__)
#define HAS_APPLE_PAC 1
#endif
#define MAX_CPUS 8
#define MAX_CPU_CLUSTERS 2
/* Use Clutch/Edge across the two actual shared-L2 clusters; no Apple PIO registers. */
#define __ARM_AMP__ 1
#define MAX_L2_CLINE 6
#define CPMU_PMC_COUNT 10
#define CORE_NCTRS 10
#define __ARM_ARCH__ 8
#define __ARM_VMSA__ 8
#define __ARM_VFP__ 4
#define __ARM_COHERENT_CACHE__ 1
#define __ARM_PAN_AVAILABLE__ 1
#define __ARM_DEBUG__ 7
/* Full 512-entry L1 for a 39-bit VA with 4 KiB translation granules. */

#endif
