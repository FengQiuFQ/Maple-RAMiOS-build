#!/usr/bin/env python3
# SPDX-License-Identifier: BSD-2-Clause-Patent
"""Stage the SM8750 CPU topology/PSCI overlay; leave its input trees untouched."""
import argparse
import difflib
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys

sys.dont_write_bytecode = True
HERE = Path(__file__).resolve().parent


def replace(text, before, after):
    assert text.count(before) == 1, before
    return text.replace(before, after)


def topology(text):
    before = ('#define MPIDR_CPU_ID(mpidr_el1_val)             (((mpidr_el1_val) & MPIDR_AFF0_MASK) >> MPIDR_AFF0_SHIFT)\n'
              '#define MPIDR_CLUSTER_ID(mpidr_el1_val)         (((mpidr_el1_val) & MPIDR_AFF1_MASK) >> MPIDR_AFF1_SHIFT)')
    text = replace(text, before,
                   '#if defined(PLQ110_SMP)\n'
                   '/* SM8750: Aff2 identifies the shared-L2 cluster; Aff1 identifies its core. */\n'
                   '#define MPIDR_CPU_ID(mpidr)     (((mpidr) & MPIDR_AFF1_MASK) >> MPIDR_AFF1_SHIFT)\n'
                   '#define MPIDR_CLUSTER_ID(mpidr) (((mpidr) & MPIDR_AFF2_MASK) >> MPIDR_AFF2_SHIFT)\n'
                   '#else\n' + before + '\n#endif')
    start, end = text.index('ml_parse_cpu_topology(void)'), text.index('\nint\nml_get_cpu_number(')
    part = text[start:end]
    assert part.count('#if HAS_CLUSTER\n') == 3
    text = text[:start] + part.replace('#if HAS_CLUSTER\n', '#if HAS_CLUSTER || defined(PLQ110_SMP)\n') + text[end:]
    return replace(text, '\tphys_id &= MPIDR_AFF1_MASK | MPIDR_AFF0_MASK;',
                   '#if defined(PLQ110_SMP)\n'
                   '\tphys_id &= MPIDR_AFF2_MASK | MPIDR_AFF1_MASK | MPIDR_AFF0_MASK;\n'
                   '#else\n\tphys_id &= MPIDR_AFF1_MASK | MPIDR_AFF0_MASK;\n#endif')


def reset(text):
    return replace(text, '#if HAS_CLUSTER\n\tand\t\tx0, x15, #0xFFFF',
                   '#if defined(PLQ110_SMP)\n\tand\t\tx0, x15, #0xFFFFFF\t\t\t\t// Preserve SM8750 Aff2/Aff1/Aff0\n'
                   '#elif HAS_CLUSTER\n\tand\t\tx0, x15, #0xFFFF')


def pmap_probe(text):
    before = '\tlck_grp_init(&pmap_lck_grp, "pmap", LCK_GRP_ATTR_NULL);\n'
    return replace(text, before, before +
                   '\n#if defined(PLQ110_SMP)\n\tarm64_icache_check_cpu_ctr();\n'
                   '\t{\n\t\tuint64_t ctr = __builtin_arm_rsr64("CTR_EL0");\n'
                   '\t\tkprintf("pmap_bootstrap: CTR_EL0=0x%llx L1Ip=%llu IminLine=%u icache_pipt_state=%d\\n",\n'
                   '\t\t    ctr, (ctr & CTR_EL0_L1Ip_MASK) >> CTR_EL0_L1Ip_OFFSET,\n'
                   '\t\t    4u << (ctr & 0xFu), arm64_icache_pipt_state);\n\t}\n#endif\n')


def cpu_sleep(text):
    return replace(text, '#else\n\tPE_cpu_machine_quiesce(cpu_data_ptr->cpu_id);\n#endif\n\t/*NOTREACHED*/',
                   '#else\n#if defined(PLQ110_SMP)\n'
                   '\t/* Publish the existing XNU sleep handshake before PSCI removes this CPU. */\n'
                   '\tcpu_data_ptr->cpu_sleep_token = ARM_CPU_ON_SLEEP_PATH;\n'
                   '\t__builtin_arm_dsb(DSB_ISH);\n\tCleanPoU_Dcache();\n#endif\n'
                   '\tPE_cpu_machine_quiesce(cpu_data_ptr->cpu_id);\n#endif\n\t/*NOTREACHED*/')


def cpu_common(text):
    text = replace(text, '#include <kern/machine.h>\n',
                   '#include <kern/machine.h>\n#include <kern/processor.h>\n')
    text = replace(text, 'void\ncpu_exit_wait(int cpu_id)',
                   '#if defined(PLQ110_SMP)\n'
                   'extern int32_t armcpu_psci_affinity_info(uint32_t);\n'
                   'extern void armcpu_wait_for_first_boot(processor_t);\n\n'
                   'void\narmcpu_wait_for_first_boot(processor_t processor)\n{\n'
                   '\tprocessor_wait_for_start(processor, PROCESSOR_FIRST_BOOT);\n}\n'
                   '#endif\n\n'
                   'void\ncpu_exit_wait(int cpu_id)')
    before = ('\t\t\t\tpanic("CPU %d failed to reach ARM_CPU_ON_SLEEP_PATH: %d", cpu_id, cpu_data_ptr->cpu_sleep_token);\n'
              '\t\t\t}\n\t\t}\n\t}\n}')
    text = replace(text, before, before.removesuffix('\n\t}\n}') + '\n' +
                   '#if defined(PLQ110_SMP)\n'
                   '\t\t/* AFFINITY_INFO is the firmware acknowledgement, not just the software token. */\n'
                   '\t\tint32_t state;\n'
                   '\t\twhile ((state = armcpu_psci_affinity_info(cpu_data_ptr->cpu_phys_id)) != 1) {\n'
                   '\t\t\tif (state < 0 || mach_absolute_time() > start + interval) {\n'
                   '\t\t\t\tpanic("CPU %d PSCI AFFINITY_INFO after CPU_OFF: %d", cpu_id, state);\n'
                   '\t\t\t}\n\t\t}\n'
                   '\t\tkprintf("PLQ110 SMP off cpu=%d firmware_state=%d\\n", cpu_id, state);\n'
                   '#endif\n\t}\n}')
    return replace(text, 'ml_cpu_can_exit(__unused int cpu_id)\n{',
                   'ml_cpu_can_exit(__unused int cpu_id)\n{\n#if defined(PLQ110_SMP)\n'
                   '\treturn cpu_id != master_cpu;\n#endif')


def armcpu(text):
    text = replace(text, 'extern "C" kern_return_t processor_start (processor_t);',
                   'extern "C" void armcpu_wait_for_first_boot (processor_t);')
    text = replace(text, '// Secondary-CPU bring-up evidence (smp=1). Step values: 1 nub started, 2 registered, 3 start thread running,\n'
                   '// 4 PSCI CPU_ON issued, 5 entered initCPU on the new core, 6 GIC redistributor ready, 7 running.',
                   '// Secondary CPU steps: 1 nub started, 2 registration entered, 4 PSCI CPU_ON issued,\n'
                   '// 5 initCPU on the target, 6 its redistributor ready, 7 running. Registration/wait completions are separate.')
    text = replace(text, '// 1 once the scheduler was told that every core is registered and started (ml_cpu_init_completed, boot-arg armcpu-edge=1). Until then',
                   '// 1 after every native processor_wait_for_start returns and ml_cpu_init_completed is called once. Until then')
    text = replace(text, '    // Back from platform sleep the self-IPI is sent whatever armcpu-self-ipi says: processor_cpu_reinit waits for it.',
                   '    // The first-boot and resume paths both require this self-IPI before normal cross-calls can run.')
    text = replace(text, 'static bool gSelfIpi = false;               // boot-arg armcpu-self-ipi=1: every core sends itself SGI 0 from initCPU\n', '')
    text = replace(text, 'static bool gSmpWanted = false;\n', '')
    text = replace(text, 'static bool gRemoteGic = false;', 'static bool gSmpHvc = false;\nstatic bool gRemoteGic = false;')
    text = replace(text, '    armcpu_boot_mpidr = static_cast<uint32_t> (bootMpidr);',
                   '    armcpu_boot_mpidr = static_cast<uint32_t> (bootMpidr);\n'
                   '    if (!psciConduit (&gSmpHvc)) { panic ("ArmCpu: no PSCI conduit in the SMP device tree"); }\n'
                   '    armcpu_smp_conduit = gSmpHvc ? 2 : 1;')
    text = replace(text, '    unsigned smp = 0;\n    PE_parse_boot_argn ("smp", &smp, sizeof (smp));\n'
                   '    if (smp == 0 || ml_get_cpu_number (id) < 0 || ml_get_cpu_number (id) >= ARMCPU_SMP_SLOTS) {\n'
                   '      return nullptr; // Secondary startup is opt-in (smp=1).',
                   '    if (ml_get_cpu_number (id) < 0 || ml_get_cpu_number (id) >= ARMCPU_SMP_SLOTS) {\n'
                   '      return nullptr;')
    text = replace(text, '  unsigned selfIpi = 0;\n  PE_parse_boot_argn ("armcpu-self-ipi", &selfIpi, sizeof (selfIpi));\n  gSelfIpi = selfIpi == 1;\n', '')
    text = replace(text, '  unsigned smp = 0;\n  PE_parse_boot_argn ("smp", &smp, sizeof (smp));\n  gSmpWanted = smp != 0;\n', '')
    text = replace(text, '  armcpu_smp_requested = gSmpWanted ? 1 : 0;', '  armcpu_smp_requested = 1;')
    text = replace(text, 'volatile int32_t armcpu_smp_psci_rc[8];',
                   'volatile int32_t armcpu_smp_psci_rc[8], armcpu_smp_thread_rc[8], armcpu_smp_off_rc[8];\n'
                   'volatile uint64_t armcpu_smp_sp[8], armcpu_smp_tpidr[8], armcpu_smp_ctr[8];\n'
                   'volatile uint32_t armcpu_smp_off_entered[8], armcpu_smp_registered[8], armcpu_smp_wait_entered[8], armcpu_smp_start_waited[8];')
    text = replace(text, 'void ArmCpu::initCPU (bool boot)\n{',
                   'void ArmCpu::initCPU (bool boot)\n{\n'
                   '  uint64_t ctr;\n  __asm__ volatile ("mrs %0, ctr_el0" : "=r" (ctr));\n'
                   '  armcpu_smp_ctr[logicalId] = ctr;')
    begin = text.index('  armcpu_smp_step[self->logicalId] = 3;')
    end = text.index('  // Once every secondary core has started', begin)
    text = text[:begin] + ('  armcpu_smp_wait_entered[self->logicalId] = 1;\n'
                           '  /* XNU 11417 starts this CPU in ml_processor_register; the kext start KPI is retired. */\n'
                           '  armcpu_wait_for_first_boot (self->machProcessor);\n'
                           '  armcpu_smp_start_waited[self->logicalId] = 1;\n'
                           '  const uint32_t id = self->logicalId;\n'
                           '  IOLog ("PLQ110 SMP online cpu=%u affinity=%#x seen=%#x stage=%u psci=%d sp=%#llx tpidr=%#llx ctr=%#llx ipi=%u timer=%u\\n",\n'
                           '         id, armcpu_smp_mpidr[id], armcpu_smp_seen_mpidr[id], armcpu_smp_step[id], armcpu_smp_psci_rc[id],\n'
                           '         armcpu_smp_sp[id], armcpu_smp_tpidr[id], armcpu_smp_ctr[id], armcpu_core_sgi[id], armcpu_core_timer[id]);\n') + text[end:]
    begin = text.index('  // armcpu-edge=0 leaves the Edge matrix')
    end = text.index('    ml_cpu_init_completed ();', begin)
    text = text[:begin] + ('  if (__atomic_add_fetch (&started, 1U, __ATOMIC_ACQ_REL) + 1 == ml_get_topology_info ()->num_cpus) {\n') + text[end:]
    text = replace(text, '  if (kernel_thread_start (&ArmCpu::startThread, this, &thread) != KERN_SUCCESS) {\n'
                   '    armcpu_smp_psci_rc[logicalId] = -1000;\n    return;\n  }',
                   '  const kern_return_t status = kernel_thread_start (&ArmCpu::startThread, this, &thread);\n'
                   '  armcpu_smp_thread_rc[logicalId] = status;\n'
                   '  if (status != KERN_SUCCESS) { panic ("ArmCpu: CPU %u start thread failed: %d", logicalId, status); }')
    text = replace(text, '  if (status != KERN_SUCCESS) { armcpu_smp_fail[logicalId] = 4; return false; }',
                   '  if (status != KERN_SUCCESS) { panic ("ArmCpu: CPU %u registration failed: %d", logicalId, status); }')
    begin, end = text.index('bool ArmCpu::finishSecondary (void)'), text.index('// PSCI conduit comes from')
    part = text[begin:end]
    part = replace(part, '  perfmon_interrupt_handler_func pmi = nullptr;',
                   '  setCPUNumber (info.log_id);\n  setCPUState (kIOCPUStateUninitalized);\n'
                   '  armcpu_smp_step[logicalId] = 2;\n  perfmon_interrupt_handler_func pmi = nullptr;')
    part = replace(part, '  setCPUNumber (info.log_id);\n  armcpu_smp_step[logicalId] = 2;\n'
                   '  setCPUState (kIOCPUStateUninitalized);',
                   '  armcpu_smp_registered[logicalId] = 1;')
    text = text[:begin] + part + text[end:]
    text = replace(text, '    if ((mpidr & 0xffff) != (affinity & 0xffff))',
                   '    if ((mpidr & 0xffffff) != (affinity & 0xffffff))')
    text = replace(text, '    armcpu_smp_seen_mpidr[logicalId] = static_cast<uint32_t> (mpidr);',
                   '    armcpu_smp_seen_mpidr[logicalId] = static_cast<uint32_t> (mpidr);\n'
                   '    uint64_t sp, tpidr;\n'
                   '    __asm__ volatile ("mov %0, sp\\n\\tmrs %1, tpidr_el1" : "=r" (sp), "=r" (tpidr));\n'
                   '    armcpu_smp_sp[logicalId] = sp; armcpu_smp_tpidr[logicalId] = tpidr;')
    text = replace(text, '    if (boot) { armcpu_smp_running = armcpu_smp_running + 1; }',
                   '    if (boot) { __atomic_fetch_add (&armcpu_smp_running, 1U, __ATOMIC_RELAXED); }')
    text = replace(text, '    if (gSelfIpi || !boot) { signalCPU (this); }', '    signalCPU (this);')
    text = replace(text, '  if (gSelfIpi) { signalCPU (this); }', '  signalCPU (this);')
    text = replace(text, '      armcpu_core_timer[logicalId & 7] = armcpu_core_timer[logicalId & 7] + 1;',
                   '      armcpu_core_timer[logicalId & 7] = armcpu_core_timer[logicalId & 7] + 1;\n'
                   '      if (armcpu_core_timer[logicalId & 7] == 1) {\n'
                   '        kprintf ("PLQ110 SMP timer cpu=%u count=1 counter=%llu\\n", logicalId, counter ());\n'
                   '      }')
    text = replace(text, '  __asm__ volatile ("msr icc_igrpen1_el1, %0\\n\\tdsb sy\\n\\tisb" :: "r" (value) : "memory");\n}',
                   '  __asm__ volatile ("msr icc_igrpen1_el1, %0\\n\\tdsb sy\\n\\tisb" :: "r" (value) : "memory");\n'
                   '  if (secondary) {\n'
                   '    armcpu_smp_off_entered[logicalId] = 1;\n'
                   '    const int64_t status = psciCall (gSmpHvc, 0x84000002ULL, 0, 0, 0);\n'
                   '    armcpu_smp_off_rc[logicalId] = static_cast<int32_t> (status);\n'
                   '    panic ("ArmCpu: CPU %u PSCI CPU_OFF returned: %lld", logicalId, status);\n'
                   '  }\n}')
    text += ('\nextern "C" int32_t armcpu_psci_affinity_info (uint32_t physical)\n{\n'
             '  return static_cast<int32_t> (psciCall (gSmpHvc, 0xc4000004ULL, physical, 0, 0));\n}\n')
    text = replace(text, '  bool hvc = false;\n  if (!psciConduit (&hvc)) { armcpu_smp_psci_rc[logicalId] = -1001; return KERN_NOT_SUPPORTED; }',
                   '  const bool hvc = gSmpHvc;')
    return text


PROFILE = ('pexpert/pexpert/arm64/PLQ110_SMP.h',)
TRANSFORMS = {'osfmk/arm64/machine_routines.c': topology,
              'osfmk/arm64/start.s': reset, 'osfmk/arm64/cpu.c': cpu_sleep,
              'osfmk/arm/cpu_common.c': cpu_common, 'osfmk/arm/pmap/pmap.c': pmap_probe}
UI = ('osfmk/kern/sched_clutch.c', 'osfmk/kern/thread_group.c',
      'osfmk/kern/thread_group.h', 'osfmk/kern/work_interval.c')
PERF = ('osfmk/arm/arm_init.c', 'osfmk/arm/caches.c', 'osfmk/arm/caches_internal.h',
        'osfmk/arm64/caches_asm.s')


def stage(xnu, armcpu_source, out):
    source = out / 'source'
    originals, report = {}, {}
    for path in (*PROFILE, *TRANSFORMS, *UI, *PERF):
        before = (xnu / path).read_text(encoding='utf-8')
        target = source / 'xnu' / path
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(TRANSFORMS[path](before) if path in TRANSFORMS else before, encoding='utf-8', newline='\n')
        originals['xnu/' + path] = before
    target = source / 'ArmCpu/ArmCpu.cpp'
    target.parent.mkdir(parents=True, exist_ok=True)
    before = armcpu_source.read_text(encoding='utf-8')
    target.write_text(armcpu(before), encoding='utf-8', newline='\n')
    originals['ArmCpu/ArmCpu.cpp'] = before
    shutil.copy2(armcpu_source.with_name('ArmCpuSleep.h'), target.with_name('ArmCpuSleep.h'))
    patch_root = subprocess.check_output(['git', '-C', str(xnu), 'rev-parse', '--show-toplevel'], text=True).strip()
    for patch in ('ui-critical-11417.patch', 'cache-pipt-11417.patch', 'pmap-batch-11417.patch'):
        subprocess.run(['git', 'apply', '--unsafe-paths', '--directory=' + str(source / 'xnu'),
                        str(HERE / patch)], cwd=patch_root, check=True)
    patch = []
    for path, before in originals.items():
        data = (source / path).read_bytes()
        report[path] = dict(bytes=len(data), sha256=hashlib.sha256(data).hexdigest(),
                            input_sha256=hashlib.sha256(before.encode()).hexdigest())
        patch += difflib.unified_diff(before.splitlines(True), data.decode().splitlines(True),
                                     fromfile='a/' + path, tofile='b/' + path)
    (out / 'smp-ui-overlay.patch').write_text(''.join(patch), encoding='utf-8', newline='\n')
    (out / 'source.json').write_text(json.dumps(dict(files=report, source=str(source),
        max_cpus=8, max_clusters=2, full_kernel_rebuild_required=True,
        kernel_linked=False, image_packaged=False, hardware_executed=False), indent=2)+'\n')
    return source


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument('--xnu', type=Path, required=True, help='Prepared public XNU 43a90889 tree')
    parser.add_argument('--armcpu', type=Path, required=True, help='Fixed ArmCpu 5f370269 ArmCpu.cpp')
    parser.add_argument('--out', type=Path, required=True)
    args = parser.parse_args()
    print(stage(args.xnu.resolve(), args.armcpu.resolve(), args.out.resolve()))


if __name__ == '__main__':
    main()
