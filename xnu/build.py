#!/usr/bin/env python3
"""Build the isolated PLQ110 SMP XNU target from pinned public sources on macOS."""
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import struct
import subprocess
import sys

ROOT = Path(__file__).resolve().parent
DEPS, BUILD, OUT = (ROOT / name for name in ("deps", "build", "out"))
for directory in (DEPS, BUILD, OUT):
    directory.mkdir(exist_ok=True)
SOURCES = json.loads((ROOT / "sources.json").read_text())
ARCH = os.environ.get("XNU_ARCH", "arm64e")
assert ARCH in ("arm64", "arm64e"), ARCH
CONFIG = "RELEASE" if ARCH == "arm64e" else "DEVELOPMENT"
REPORT = {
    "target": "PLQ110 / SM8750 / CPU0 / D74AP iOS 18.6.2 22G100",
    "kernel_config": CONFIG,
    "source_version": "11417.140.69", "triple": ARCH + "-apple-ios18.0",
    "build_revision": os.environ.get("GITHUB_SHA"), "run_id": os.environ.get("GITHUB_RUN_ID"),
    "sources": SOURCES, "objects": {}, "archives": {},
    "full_kernel": "not linked; this build contains component and entry objects",
    "hardware": "not tested",
}


def run(command, cwd=ROOT, log=None, required=True, env=None):
    command = list(map(str, command))
    print("+ " + shlex.join(command), flush=True)
    result = subprocess.run(command, cwd=cwd, env=env, stdout=subprocess.PIPE,
                            stderr=subprocess.STDOUT, text=True)
    if log:
        (OUT / log).write_text("$ " + shlex.join(command) + "\n" + result.stdout)
    if result.returncode and required:
        print(result.stdout[-7000:], flush=True)
        raise subprocess.CalledProcessError(result.returncode, command)
    return result


def replace(path, old, new):
    text = path.read_text()
    assert text.count(old) == 1, (path, old)
    path.write_text(text.replace(old, new))


def fileset_provider(xnu):
    # Keep Nuwa's original kmod lookup and shared once-only start. The local
    # fileset supplies the only provider; this build has no source crypto library.
    patch = DEPS / "UniXNUNuwa/patches/xnu-11417/source-corecrypto14-bootstrap.patch"
    run(["git", "apply", patch], cwd=xnu, log="provider.log")
    random = xnu / "osfmk/prng/prng_random.c"
    src, tail = random.read_text().split("static void\nsource_corecrypto14_bootstrap(void)")
    assert "STARTUP(SYSCTL, STARTUP_RANK_LAST, source_corecrypto14_bootstrap);" in tail
    src = src.replace("#if defined(XNU_SOURCE_CORECRYPTO14)", "#include <libkern/crypto/crypto_internal.h>")
    src = src.replace("extern struct mach_header_64 _mh_execute_header;\n", "")
    src = src.replace("extern kern_return_t corecrypto_kext_start(kmod_info_t *, void *);\n", "")
    random.write_text(src + """void source_corecrypto14_bootstrap(void);

void
source_corecrypto14_bootstrap(void)
{
	kmod_info_t *module = source_corecrypto14_original();
	if (module == NULL) {
		panic("PLQ110: missing com.apple.kec.corecrypto in boot collection");
	}
	kern_return_t result = source_corecrypto14_start_once(module, NULL);
	if (result != KERN_SUCCESS || !g_crypto_funcs || !prng_ready) {
		panic("PLQ110: corecrypto startup %d, KPI %d, PRNG %d",
		    result, g_crypto_funcs != NULL, prng_ready);
	}
	kprintf("PLQ110 CPU0: corecrypto KPI and PRNG active before IOKit\\n");
}
""")
    # Run after all SYSCTL callbacks, not alongside other LAST-rank callbacks.
    startup = xnu / "osfmk/kern/startup.c"
    replace(startup, '\tkernel_bootstrap_log("PE_init_iokit");',
            '\textern void source_corecrypto14_bootstrap(void);\n'
            '\tsource_corecrypto14_bootstrap();\n\tkernel_bootstrap_log("PE_init_iokit");')
    kext = xnu / "libkern/c++/OSKext.cpp"
    # Run the original security extension's registration after its constructors
    # and start routine. Both OSKext and the early bootstrap share the provider.
    run(["git", "apply", patch.with_name("native-security-init.patch")],
        cwd=xnu, log="security-init.log")
    text = kext.read_text()
    guard = "#if defined(XNU_SOURCE_CORECRYPTO14)"
    assert text.count(guard) == 2
    kext.write_text(text.replace(guard, "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)"))
    # D74AP's void initializer ends in an unlock, not a kern_return_t.
    # Preserve the MAC framework's actual registration result and require the
    # original interface, static policy and handle before reporting success.
    mac = xnu / "security/mac_base.c"
    signature = ("int\nmac_policy_register(struct mac_policy_conf *mpc, mac_policy_handle_t *handlep,\n"
                 "    void *xd)\n{")
    replace(mac, signature, """#include <libkern/amfi/amfi.h>

SECURITY_READ_ONLY_LATE(static int) plq110_amfi_result = ENOENT;
int plq110_amfi_registration_status(void);

int
plq110_amfi_registration_status(void)
{
	if (plq110_amfi_result == 0 && amfi == NULL) {
		return ENXIO;
	}
	return plq110_amfi_result;
}

static int
mac_policy_register_impl(struct mac_policy_conf *mpc, mac_policy_handle_t *handlep, void *xd);

""" + signature + """
	int error = mac_policy_register_impl(mpc, handlep, xd);
	if (!mac_late && strcmp(mpc->mpc_name, "AMFI") == 0) {
		plq110_amfi_result = error;
		if (!error && (mac_get_mpc(*handlep) != mpc ||
		    !(mpc->mpc_runtime_flags & MPC_RUNTIME_FLAG_REGISTERED))) {
			panic("AMFI policy registration did not publish its handle");
		}
	}
	return error;
}

static int
mac_policy_register_impl(struct mac_policy_conf *mpc, mac_policy_handle_t *handlep, void *xd)
{""")
    replace(kext, 'extern "C" int mac_late;',
            'extern "C" int mac_late;\nextern "C" int plq110_amfi_registration_status(void);')
    replace(kext, '\t\tresult = (int)x0;',
            '\t\tresult = strcmp(getIdentifierCString(), "com.apple.driver.AppleMobileFileIntegrity") == 0\n'
            '\t\t    ? plq110_amfi_registration_status() : (int)x0;')


def cpu0_pac(xnu):
    # Cold CPU0 gets independent architectural keys from FEAT_RNG before
    # enabling PAC. A warm resume must restore the original kernel keys.
    with (xnu / "osfmk/prng/prng_random.c").open("a") as out:
        out.write("\nSECURITY_READ_ONLY_LATE(uint64_t) plq110_kernel_keys[10];\n")
    start = xnu / "osfmk/arm64/start.s"
    hook = "PAC_INIT_KEY_STATE tmp=x0, tmp2=x1"
    keys = ["APIA", "APIB", "APDA", "APDB", "APGA"]
    code = """.arch_extension pauth
	adrp    x0, EXT(plq110_kernel_keys)@page
	add     x0, x0, EXT(plq110_kernel_keys)@pageoff
	cbnz    x21, Lplq110_restore_keys
	mov     x2, #0
Lplq110_next_word:
	mrs     x1, S3_3_C2_C4_0  // RNDR
	b.eq    Lplq110_next_word
	str     x1, [x0, x2, lsl #3]
	add     x2, x2, #1
	cmp     x2, #10
	b.lo    Lplq110_next_word
	dsb     sy
Lplq110_restore_keys:
"""
    for i, key in enumerate(keys):
        code += (f"\tldp     x1, x2, [x0, #{16 * i}]\n"
                 f"\tmsr     {key}KeyLo_EL1, x1\n\tmsr     {key}KeyHi_EL1, x2\n")
    replace(start, hook, code + "\tmov     x1, xzr\n\tmov     x2, xzr\n\tisb     sy")


def fileset_memory(xnu):
    # Nuwa's XnuPrelink overflow layout emits separate RX mappings for XNU.
    vm = xnu / "osfmk/arm64/arm_vm_init.c"
    src = vm.read_text()
    first = src.index("\t\tassert(segKCTEXTEXECB <= segLASTB);")
    last = src.index("\n\n", first)
    contained = "\n".join("\t" + line for line in src[first:last].splitlines())
    replace(vm, src[first:last], """		unsigned long rx_size, kld_size;
		vm_offset_t rx = (vm_offset_t)getsegdatafromheader(kc_mh, "__KERN_TEXT_EXEC", &rx_size);
		vm_offset_t kld = (vm_offset_t)getsegdatafromheader(kc_mh, "__KERN_KLD", &kld_size);
		if (rx || kld) {
			if (rx != segTEXTEXECB || rx_size != segSizeTEXTEXEC ||
			    kld != segKLDB || kld_size != segSizeKLD ||
			    rx < segKCTEXTEXECB + segSizeKCTEXTEXEC ||
			    rx + rx_size != kld || kld + kld_size != segLASTB || segSizeLAST) {
				panic("PLQ110: split kernel text does not match its collection");
			}
			/* The full original RX span now belongs to the retained modules. */
			segPLKTEXTEXECB = vm_kernel_builtinkmod_text = segKCTEXTEXECB;
			segSizePLKTEXTEXEC = segSizeKCTEXTEXEC;
			vm_kernel_builtinkmod_text_end = segKCTEXTEXECB + segSizeKCTEXTEXEC;
		} else {
""" + contained + "\n\t\t}")
    replace(vm, "\t\tvm_kernel_slid_top = vm_slinkedit;",
            "\t\tvm_kernel_slid_top = MAX(vm_slinkedit, MAX(vm_kernel_etext, edata));")


def board_exports(xnu):
    # The SM8750 uses an Arm SMMU, not the Apple DART/SART/UAT drivers.
    exports = xnu / "config/Private.arm64.exports"
    apple_dma = ("_pmap_iommu_", "_nvme_ppl_get_desc", "_sart_get_desc", "_uat_get_desc",
                 "_t8020dart_", "_t6000dart_", "_t8110dart_",
                 "__ZN26IOUnifiedAddressTranslator", "__ZTV26IOUnifiedAddressTranslator")
    lines = exports.read_text().splitlines(keepends=True)
    native = [line for line in lines if not line.startswith(apple_dma)]
    assert len(lines) - len(native) == 35
    exports.write_text("".join(native))
    shutil.copy2(exports, OUT)
    # Use the same component selection for the Tightbeam provider and its exports.
    tightbeam = "TIGHTBEAM_EXPORTS := $(SRCROOT)/config/libTightbeam.exports"
    replace(xnu / "makedefs/MakeInc.def", tightbeam,
            "ifeq ($(EXCLAVES_ENABLED),1)\n" + tightbeam + "\nendif")
    # Both pmap implementations can use the public configuration queries.
    sptm = (xnu / "osfmk/arm64/sptm/pmap/pmap.c").read_text()
    with (xnu / "osfmk/arm/pmap/pmap.c").open("a") as output:
        for signature in ("int\npmap_cs_configuration(void)", "bool\npmap_has_iofilter_protected_write(void)"):
            start = sptm.index(signature)
            output.write("\n" + sptm[start:sptm.index("\n}", start) + 2] + "\n")


def audit(path):
    data = path.read_bytes()
    magic, cpu, subtype, kind, count = struct.unpack_from("<5I", data)
    assert (magic, cpu, subtype & 0xFF, kind) == (0xFEEDFACF, 0x100000C, 2 if ARCH == "arm64e" else 0, 1), path
    offset, deployment = 32, None
    for _ in range(count):
        command, size = struct.unpack_from("<II", data, offset)
        if command == 0x32:
            platform, minimum, sdk = struct.unpack_from("<III", data, offset + 8)
            deployment = {"platform": platform, "minimum": minimum, "sdk": sdk}
            assert platform == 2 and minimum == 18 << 16, (path, deployment)
        offset += size
    assert deployment, path
    run(["xcrun", "nm", "-u", path], log=path.name + ".undefined.txt")
    run(["xcrun", "otool", "-l", path], log=path.name + ".load-commands.txt")
    return {"bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "kind": "MH_OBJECT", "architecture": ARCH, "deployment": deployment}


def build():
    for name, (repository, revision) in SOURCES.items():
        directory = DEPS / name
        run(["git", "init", "-q", directory])
        run(["git", "fetch", "-q", "--depth=1", "https://github.com/" + repository + ".git", revision], cwd=directory)
        run(["git", "checkout", "-q", "--detach", "FETCH_HEAD"], cwd=directory)
        assert run(["git", "rev-parse", "HEAD"], cwd=directory).stdout.strip() == revision
    shutil.copy2(ROOT / "sources.json", OUT)
    for name in SOURCES:
        licenses = OUT / "licenses" / name
        licenses.mkdir(parents=True, exist_ok=True)
        for path in (DEPS / name).glob("*LICENSE*"):
            if path.is_file():
                shutil.copy2(path, licenses)

    XNU, OBJ, SDK = DEPS / "xnu", BUILD / "obj", BUILD / "kernel-sdk"
    shutil.copytree(DEPS / "TrustCacheHeaders/EXTERNAL_HEADERS/TrustCache",
                    XNU / "EXTERNAL_HEADERS/TrustCache", dirs_exist_ok=True)
    SDK.mkdir(exist_ok=True)
    run(["xcodebuild", "-version"], log="xcode-version.txt")
    run(["xcrun", "clang", "--version"], log="clang-version.txt")
    run(["xcrun", "--sdk", "iphoneos", "--show-sdk-version"], log="sdk-version.txt")
    for name in ("ImageOS", "ImageVersion", "RUNNER_ARCH"):
        REPORT[name] = os.environ.get(name)

    # Select a CPU0 compilation profile without importing another board's machine configuration.
    shutil.copy2(ROOT / "smp-next/PLQ110_SMP.h", XNU / "pexpert" / "pexpert" / "arm64")
    shutil.copy2(ROOT / "smp-next/PLQ110_SMP.h", OUT)
    replace(XNU / "pexpert/pexpert/arm64/board_config.h", "#ifdef ARM64_BOARD_CONFIG_VMAPPLE",
            '#ifdef ARM64_BOARD_CONFIG_PLQ110_SMP\n#include <pexpert/arm64/PLQ110_SMP.h>\n#endif\n\n#ifdef ARM64_BOARD_CONFIG_VMAPPLE')
    replace(XNU / "osfmk/arm64/proc_reg.h", "#elif defined (VMAPPLE)\n",
            "#elif defined (PLQ110_SMP)\n#define MMU_I_CLINE 6\n#define MMU_CLINE 6\n\n#elif defined (VMAPPLE)\n")
    machine_config = XNU / "config/MASTER.arm64.plq110_smp"
    machine_config.write_text("# ARM_EXTRAS_BASE = [ nos_arm_asm nos_arm_pmap ]\n" + (XNU / "config/MASTER.arm64").read_text())
    replace(machine_config,
            "#if SOC_IS_VIRTUALIZED\n#  CPU_COUNTERS_BASE = [ ]\n#else /*!SOC_IS_VIRTUALIZED*/\n"
            "#  CPU_COUNTERS_BASE = [ config_cpu_counters config_pervasive_cpi config_pervasive_energy ]\n"
            "#endif /*SOC_IS_VIRTUALIZED*/",
            "#  CPU_COUNTERS_BASE = [ ]")
    replace(machine_config, "#  VM_DEV =         [ VM_BASE dynamic_codesigning pgzalloc]",
            "#  VM_DEV =         [ VM_BASE dynamic_codesigning pgzalloc config_ubsan_minimal ]")
    # Keep the RELEASE IOKit vtables and secure kernel options, with boot diagnostics.
    replace(machine_config, "[ BSD_BASE no_printf_str no_kprintf_str secure_kernel ]",
            "[ BSD_BASE secure_kernel ]")
    # The R55 SystemOS strategy union-mounts SystemOS over the OS root. The
    # upstream RELEASE filesystem preset omits union mounts (DEVELOPMENT/DEBUG
    # include it); enable the same original VFS feature for this port without
    # pulling in any other development option.
    replace(machine_config, "#  FILESYS_RELEASE= [ FILESYS_BASE ]",
            "#  FILESYS_RELEASE= [ FILESYS_BASE config_union_mounts ]")
    if sys.argv[1:] in (["tc-second-static"], ["bindfs-tc-r2"], ["r73-foundation-r2"], ["r73-complete-r3"]):
        replace(machine_config,
                "#  SECURITY_BASE =    [ config_macf kernel_integrity config_secure_bsd_root ]",
                "#  SECURITY_BASE =    [ config_macf kernel_integrity config_secure_bsd_root second_static_trust_cache ]")
    with machine_config.open("a") as output:
        output.write("\noptions CONFIG_UBSAN_MINIMAL # <config_ubsan_minimal>\n")
    shutil.copy2(machine_config, OUT)
    for name in ("apple-only-cpu-tunables", "public-entitlements-header",
                 "public-entitlements-v2-header", "apple-only-core-type",
                 "non-apple-cache-monitor", "source-machine-layer",
                 "native-4k-bootstrap-capacity", "zzx-pmap-sync-64bit-pa",
                 "native-at-par-sync"):
        patch = DEPS / "UniXNUNuwa/patches/xnu-11417" / (name + ".patch")
        run(["git", "apply", patch], cwd=XNU, log=name + ".log")
    early_console = BUILD / "smp-next-early-console.patch"
    early_console.write_text((ROOT / "early-console.patch").read_text().replace("PLQ110_CPU0", "PLQ110_SMP"))
    run(["git", "apply", early_console], cwd=XNU, log="early-console.log")
    shutil.copy2(early_console, OUT / "early-console.patch")
    if ARCH == "arm64e":
        fileset_provider(XNU)
        cpu0_pac(XNU)
        fileset_memory(XNU)
    board_exports(XNU)
    # Compile Apple DMA bootstrap only when the selected board declares that hardware.
    pmap = XNU / "osfmk/arm/pmap/pmap.c"
    replace(pmap, "#include <arm64/ppl/sart.h>\n#include <arm64/ppl/uat.h>",
            "#if XNU_MONITOR_ANS2_SART\n#include <arm64/ppl/sart.h>\n#endif\n"
            "#if XNU_MONITOR_UAT_PPL\n#include <arm64/ppl/uat.h>\n#endif")
    for name, hardware in (("sart", "XNU_MONITOR_ANS2_SART"), ("uat", "XNU_MONITOR_UAT_PPL")):
        replace(pmap, "\t" + name + "_bootstrap();",
                "#if " + hardware + "\n\t" + name + "_bootstrap();\n#endif")
    replace(pmap, "static bool alloc_asid(pmap_t pmap);",
            "MARK_AS_PMAP_TEXT static void pmap_phys_write_disable(vm_address_t va);\n"
            "static bool alloc_asid(pmap_t pmap);")
    # Keep the panic and its condition; print the public PTE representation.
    replace(pmap,
            'panic("pmap_page_protect: attempt to compress ppnum 0x%x owned by iommu %p, pve_p=%p",\n'
            '\t\t\t\t    ppnum, ptep_get_iommu(pte_p), pve_p);',
            'panic("pmap_page_protect: attempt to compress ppnum 0x%x owned by IOMMU PTE %p, pve_p=%p",\n'
            '\t\t\t\t    ppnum, pte_p, pve_p);')
    # Match these private helpers to the conditions of all their callers.
    replace(pmap, "MARK_AS_PMAP_TEXT static inline void\npmap_cs_lockdown_pages",
            "#if PMAP_CS_PPL_MONITOR || PMAP_CS_INCLUDE_CODE_SIGNING\n"
            "MARK_AS_PMAP_TEXT static inline void\npmap_cs_lockdown_pages")
    replace(pmap, "/**\n * Perform basic validation checks on the destination only",
            "#endif /* PMAP_CS_PPL_MONITOR || PMAP_CS_INCLUDE_CODE_SIGNING */\n\n"
            "/**\n * Perform basic validation checks on the destination only")
    with pmap.open("a") as output:
        output.write("\n#if SCHED_HYGIENE_DEBUG && (DEBUG || DEVELOPMENT)\n"
                     "bool\npmap_pending_preemption(void)\n{\n"
                     "\treturn _pmap_pending_preemption_real();\n}\n"
                     "#endif /* SCHED_HYGIENE_DEBUG && (DEBUG || DEVELOPMENT) */\n")
    cpu = XNU / "osfmk/arm64/cpu.c"
    replace(cpu, "extern void arm64_force_wfi_clock_gate(void);",
            "void (*arm64_platform_sleep_hook)(boolean_t boot_cpu) = NULL;\n"
            "extern void arm64_force_wfi_clock_gate(void);")
    replace(cpu, "\t\tmt_sleep();\n#endif /* CONFIG_CPU_COUNTERS */\n",
            "\t\tmt_sleep();\n#endif /* CONFIG_CPU_COUNTERS */\n"
            "\t\tif (arm64_platform_sleep_hook != NULL) {\n"
            "\t\t\tarm64_platform_sleep_hook(TRUE);\n"
            "\t\t\tarm_init_cpu(cpu_data_ptr, 0);\n\t\t}\n")
    replace(cpu, "\t\t/* ARM64-specific preparation */\n#if APPLEVIRTUALPLATFORM\n"
            "\t\tarm64_prepare_for_sleep(true, cpu_data_ptr->cpu_number, ml_vtophys(reset_vector_vaddr));",
            "\t\tif (arm64_platform_sleep_hook != NULL) {\n"
            "\t\t\tarm64_platform_sleep_hook(FALSE);\n\t\t}\n"
            "\t\t/* ARM64-specific preparation */\n#if APPLEVIRTUALPLATFORM\n"
            "\t\tarm64_prepare_for_sleep(true, cpu_data_ptr->cpu_number, ml_vtophys(reset_vector_vaddr));")
    tables = 'const char * gIOKernelConfigTables =\n    "("\n'
    replace(XNU / "iokit/KernelConfigTables.cpp", tables, tables +
            '    "   {"\n'
            '    "     \'IOClass\' = ArmCpu;"\n'
            '    "     \'IOProviderClass\' = IOPlatformDevice;"\n'
            '    "     \'IOProbeScore\' = 2000:32;"\n'
            '    "   },"\n'
            '    "   {"\n'
            '    "     \'IOClass\' = ArmDTPlatform;"\n'
            '    "     \'IOProviderClass\' = IOPlatformExpertDevice;"\n'
            '    "     \'IONameMatch\' = \'device-tree\';"\n'
            '    "     \'IOProbeScore\' = 5000:32;"\n'
            '    "   },"\n')

    platform = DEPS / "libplatform"
    shutil.copytree(platform / "include", SDK / "usr/local/include", dirs_exist_ok=True)
    shutil.copytree(platform / "private", SDK / "usr/local/include", dirs_exist_ok=True)
    shutil.copytree(platform / "private/platform",
                    SDK / "System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders/platform",
                    dirs_exist_ok=True)
    os_headers = SDK / "usr/local/include/os"
    os_headers.mkdir(exist_ok=True)
    for path in (DEPS / "libdispatch/os").glob("*.h"):
        result = run(["unifdef", "-DKERNEL=1", "-DOS_FIREHOSE_SPI=1",
                      "-DOS_VOUCHER_ACTIVITY_SPI_TYPES=1", "-UOS_VOUCHER_ACTIVITY_SPI", path], required=False)
        assert result.returncode in (0, 1), path
        (os_headers / path.name).write_text(result.stdout)
    run(["make", "install", "-j3", "OBJROOT=" + str(BUILD / "availability"),
         "SYMROOT=" + str(BUILD / "availability"), "DSTROOT=" + str(SDK),
         "CMAKE=" + shutil.which("cmake"), "NINJA=" + shutil.which("ninja")],
        cwd=DEPS / "AvailabilityVersions", log="availability.log")
    replace(XNU / "bsd/sys/make_symbol_aliasing.sh",
            'AVAILABILITY_PL="${SDKROOT}/${DRIVERKITROOT}/usr/local/libexec/availability.pl"',
            'AVAILABILITY_PL="${XNU_AVAILABILITY_PL}"')
    # Capture each expanded driver argument in precisely the invocation used by make.
    link = "$(LD) $(LDFLAGS_KERNEL) $(LDFLAGS_KERNEL_ONLY) -filelist link.filelist $(filter %.o,$+) -o $@ $(LD_KERNEL_LIBS) $(LD_KERNEL_ARCHIVES)"
    replace(XNU / "makedefs/MakeInc.kernel", "\t$(_v)" + link,
            "\t@pwd > kernel-link.cwd\n\t@printf '%s\\n' " + link + " > kernel-link.argv\n\t$(_v)" + link)
    run([sys.executable, ROOT / "smp-next/install.py", "--xnu", XNU,
         "--armcpu", DEPS / "ArmCpu/ArmCpu.cpp", "--out", BUILD / "smp-next"],
        log="smp-next.log")
    run([sys.executable, ROOT / "smp-gpu-wi/install.py", "--xnu", XNU,
         "--out", BUILD / "smp-gpu-wi"], log="smp-gpu-wi.log")
    shutil.copy2(BUILD / "smp-gpu-wi/merge.json", OUT / "smp-gpu-wi-source.json")
    shutil.copy2(BUILD / "smp-gpu-wi/gpu-wi-after-smp-ui.patch", OUT)
    REPORT["smp_gpu_wi"] = json.loads((BUILD / "smp-gpu-wi/merge.json").read_text())
    shutil.copy2(XNU / "pexpert/pexpert/arm64/PLQ110_SMP.h", OUT)
    shutil.copy2(BUILD / "smp-next/source.json", OUT / "smp-next-source.json")
    shutil.copy2(BUILD / "smp-next/smp-ui-overlay.patch", OUT)
    REPORT["target"] = "PLQ110 / SM8750 / SMP next 6+2 / D74AP iOS 18.6.2 22G100"
    REPORT["smp_next"] = json.loads((BUILD / "smp-next/source.json").read_text())
    run(["git", "diff", "--", "pexpert", "osfmk/arm64/proc_reg.h", "osfmk/arm64/start.s",
         "bsd/sys/make_symbol_aliasing.sh", "EXTERNAL_HEADERS/CoreEntitlements",
         "bsd/net/necp_client.c", "bsd/kern/kern_exec.c", "osfmk", "config/MASTER",
         "iokit/KernelConfigTables.cpp", "libkern/c++/OSKext.cpp", "security/mac_base.c", "config/Private.arm64.exports",
         "makedefs/MakeInc.def", "makedefs/MakeInc.kernel"],
        cwd=XNU, log="xnu-source.diff.txt")
    iphone_sdk = run(["xcrun", "--sdk", "iphoneos", "--show-sdk-path"]).stdout.strip()
    env = os.environ | {"XNU_AVAILABILITY_PL": str(SDK / "usr/local/libexec/availability.pl")}
    common = ["SDKROOT=iphoneos", "SDKVERSION=18.0", "ARCH_CONFIGS=ARM64",
              "MACHINE_CONFIGS=PLQ110_SMP", "SUPPORTED_ARM64_MACHINE_CONFIGS=PLQ110_SMP",
              "MACHINE_FLAGS_ARM64_PLQ110_SMP=-DARM64_BOARD_CONFIG_PLQ110_SMP -march=armv8.3-a",
              "KERNEL_CONFIGS=" + CONFIG, "ARCH_STRING_FOR_CURRENT_MACHINE_CONFIG=" + ARCH,
              "RC_ProjectSourceVersion=11417.140.69", "RC_DARWIN_KERNEL_VERSION=24.6.0",
              "CFLAGS_EXTRA=-DIMAGE4_STRIP_AVAILABILITY=1",
              "BUILD_LTO=0", "BUILD_WERROR=0", "MAKEJOBS=-j3", "OBJROOT=" + str(OBJ),
              "SYMROOT=" + str(BUILD / "sym"), "DSTROOT=" + str(SDK),
              "INCFLAGS_SDK=-I" + str(SDK / "usr/include") + " -I" + str(SDK / "usr/local/include") + " -I" + str(XNU / "pexpert")
              + " -I" + iphone_sdk + "/usr/include",
              "INCFLAGS_PLATFORM=-I" + str(SDK / "System/Library/Frameworks/Kernel.framework/Versions/A/PrivateHeaders/platform")]
    (OUT / "make-arguments.json").write_text(json.dumps(common, indent=2) + "\n")
    run(["make", "exporthdrs", *common], cwd=XNU, env=env, log="exporthdrs.log")
    run(["make", "installhdrs", *common], cwd=XNU, env=env, log="installhdrs.log")
    if sys.argv[1:] == ["r73-complete-r3"]:
        def patch_one(path, old, new, label):
            t = path.read_text()
            if t.count(old) != 1:
                raise RuntimeError(f"{label}: expected 1 match in {path.name}, got {t.count(old)}")
            path.write_text(t.replace(old, new, 1))

        def patch_in_fn(path, fn_header, anchor, insert, label):
            t = path.read_text()
            start = t.find(fn_header)
            if start < 0:
                raise RuntimeError(f"{label}: function header not found in {path.name}: {fn_header!r}")
            pos = t.find(anchor, start)
            if pos < 0:
                raise RuntimeError(f"{label}: anchor not found after {fn_header!r} in {path.name}: {anchor!r}")
            path.write_text(t[:pos] + insert + t[pos:])

        # 1. bsd/miscfs/bindfs/{bindfs.h, bind_vnops.c, bind_vfsops.c}:
        #    initproc + ace6-debug bindfs gate AND BINDM_PATH_FROM_ID + bindfs_vget
        bindfs_h = XNU / "bsd/miscfs/bindfs/bindfs.h"
        patch_one(bindfs_h,
            '#define BINDM_CASEINSENSITIVE 0x0000000000000002\n',
            '#define BINDM_CASEINSENSITIVE 0x0000000000000002\n'
            '#define BINDM_PATH_FROM_ID 0x40000000ULL\n'
            '#define BIND_ROOT_INO 2\n',
            "bindfs.h flags")

        bind_vnops = XNU / "bsd/miscfs/bindfs/bind_vnops.c"
        patch_one(bind_vnops, '#define BIND_ROOT_INO 2\n\n', '', "bind_vnops.c BIND_ROOT_INO")

        bindfs_c = XNU / "bsd/miscfs/bindfs/bind_vfsops.c"
        patch_one(bindfs_c,
            '#include <IOKit/IOBSD.h>\n',
            '#include <IOKit/IOBSD.h>\n#include <os/atomic_private.h>\n#include <pexpert/pexpert.h>\n',
            "bindfs includes")
        patch_one(bindfs_c,
            '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n',
            '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n'
            'extern int ace6_startup_bindfs_active;\n'
            'extern int ace6_startup_bindfs_file_ids;\n'
            'extern int proc_isinitproc(proc_t p);\n'
            'static bool ace6_debug_bindfs_allowed(kauth_cred_t cred) {\n'
            '\tuint32_t flag = 0;\n'
            '\treturn cred != NULL && kauth_cred_getuid(cred) == 0 &&\n'
            '\t    PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1;\n'
            '}\n',
            "bindfs hdr")
        patch_one(bindfs_c,
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT)) {\n\t\treturn EPERM;\n\t}\n',
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT) &&\n'
            '\t    !(ace6_startup_bindfs_active && proc_isinitproc(current_proc())) &&\n'
            '\t    !ace6_debug_bindfs_allowed(cred)) {\n\t\treturn EPERM;\n\t}\n',
            "bindfs check")
        patch_one(bindfs_c,
            '\txmp->bindm_flags = BINDM_CASEINSENSITIVE; /* default to case insensitive */\n',
            '\txmp->bindm_flags = BINDM_CASEINSENSITIVE; /* default to case insensitive */\n'
            '\tif (ace6_startup_bindfs_active && ace6_startup_bindfs_file_ids && proc_isinitproc(current_proc())) {\n'
            '\t\txmp->bindm_flags |= BINDM_PATH_FROM_ID;\n'
            '\t\tmp->mnt_kern_flag |= MNTK_PATH_FROM_ID;\n'
            '\t}\n',
            "bindfs mount file_ids")
        patch_one(bindfs_c,
            '\t\t\t/* don\'t support vget */\n'
            '\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n'
            '\n'
            '\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] |= VOL_CAP_FMT_HIDDEN_FILES; /* Always support UF_HIDDEN */\n'
            '\n'
            '\t\t\tcapabilities.valid[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n',
            '\t\t\t/* Preserve lower persistent IDs only on the staged-apps view. */\n'
            '\t\t\tif (!(bind_mp->bindm_flags & BINDM_PATH_FROM_ID)) {\n'
            '\t\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n'
            '\t\t\t\tcapabilities.valid[VOL_CAPABILITIES_FORMAT] &= ~(VOL_CAP_FMT_PERSISTENTOBJECTIDS | VOL_CAP_FMT_PATH_FROM_ID);\n'
            '\t\t\t}\n'
            '\n'
            '\t\t\tcapabilities.capabilities[VOL_CAPABILITIES_FORMAT] |= VOL_CAP_FMT_HIDDEN_FILES; /* Always support UF_HIDDEN */\n',
            "bindfs caps")
        vget_fn = (
            'static int\n'
            'bindfs_vget(struct mount * mp, ino64_t ino, struct vnode ** vpp, vfs_context_t ctx)\n'
            '{\n'
            '\tstruct bind_mount * bindm = MOUNTTOBINDMOUNT(mp);\n'
            '\tvnode_t lowerroot;\n'
            '\tvnode_t lowervp = NULLVP;\n'
            '\tchar * lowerpath = NULL;\n'
            '\tchar * rootpath = NULL;\n'
            '\tconst char * relative = NULL;\n'
            '\tsize_t rootlen;\n'
            '\tint len, error;\n'
            '\t*vpp = NULLVP;\n'
            '\tif (bindm == NULL || !(bindm->bindm_flags & BINDM_PATH_FROM_ID)) {\n'
            '\t\treturn ENOTSUP;\n'
            '\t}\n'
            '\tlowerroot = bindm->bindm_lowerrootvp;\n'
            '\tif (ino == BIND_ROOT_INO) {\n'
            '\t\treturn bindfs_root(mp, vpp, ctx);\n'
            '\t}\n'
            '\terror = vnode_getwithref(lowerroot);\n'
            '\tif (error) {\n'
            '\t\treturn error;\n'
            '\t}\n'
            '\terror = VFS_VGET(vnode_mount(lowerroot), ino, &lowervp, ctx);\n'
            '\tif (error) {\n'
            '\t\tvnode_put(lowerroot);\n'
            '\t\treturn error;\n'
            '\t}\n'
            '\tif (lowervp == lowerroot) {\n'
            '\t\tvnode_put(lowervp);\n'
            '\t\tvnode_put(lowerroot);\n'
            '\t\treturn bindfs_root(mp, vpp, ctx);\n'
            '\t}\n'
            '\tlowerpath = zalloc(ZV_NAMEI);\n'
            '\trootpath = zalloc(ZV_NAMEI);\n'
            '\tlen = MAXPATHLEN;\n'
            '\terror = vn_getpath_fsenter(lowervp, lowerpath, &len);\n'
            '\tvnode_put(lowervp);\n'
            '\tif (error == 0) {\n'
            '\t\tlen = MAXPATHLEN;\n'
            '\t\terror = vn_getpath_fsenter(lowerroot, rootpath, &len);\n'
            '\t}\n'
            '\tvnode_put(lowerroot);\n'
            '\tif (error == 0) {\n'
            '\t\trootlen = strlen(rootpath);\n'
            '\t\tif (rootlen == 1 && rootpath[0] == \'/\') {\n'
            '\t\t\trelative = lowerpath + 1;\n'
            '\t\t} else if (strncmp(lowerpath, rootpath, rootlen) == 0 && lowerpath[rootlen] == \'/\') {\n'
            '\t\t\trelative = lowerpath + rootlen + 1;\n'
            '\t\t}\n'
            '\t\tif (relative && *relative) {\n'
            '\t\t\terror = vnode_getwithref(bindm->bindm_rootvp);\n'
            '\t\t\tif (error == 0) {\n'
            '\t\t\t\terror = vnode_lookupat(relative, VNODE_LOOKUP_NOFOLLOW | VNODE_LOOKUP_NOCROSSMOUNT,\n'
            '\t\t\t\t    vpp, vfs_context_kernel(), bindm->bindm_rootvp);\n'
            '\t\t\t\tvnode_put(bindm->bindm_rootvp);\n'
            '\t\t\t}\n'
            '\t\t} else {\n'
            '\t\t\terror = ENOENT;\n'
            '\t\t}\n'
            '\t}\n'
            '\tzfree(ZV_NAMEI, lowerpath);\n'
            '\tzfree(ZV_NAMEI, rootpath);\n'
            '\treturn error;\n'
            '}\n\n'
        )
        patch_one(bindfs_c,
            'extern const struct vnodeopv_desc bindfs_vnodeop_opv_desc;\n',
            vget_fn + 'extern const struct vnodeopv_desc bindfs_vnodeop_opv_desc;\n',
            "bindfs_vget def")
        patch_one(bindfs_c,
            '\t.vfs_sync               = bindfs_sync,\n',
            '\t.vfs_sync               = bindfs_sync,\n\t.vfs_vget               = bindfs_vget,\n',
            "bindfs_vget wire")

        # 2. iokit/Kernel/IOUserClient.cpp: plr-native-sandbox-grant + plr-kobj-map-grant
        iouc_cpp = XNU / "iokit/Kernel/IOUserClient.cpp"
        iouc_helpers = (
            'extern "C" void proc_selfname(char * buf, int size);\n'
            'static bool\n'
            'native_sandbox_grant(IOService * service)\n'
            '{\n'
            '\tif (!service) {\n'
            '\t\treturn false;\n'
            '\t}\n'
            '\tconst char * cls = service->getMetaClass() ? service->getMetaClass()->getClassName() : nullptr;\n'
            '\tif (cls && (0 == strcmp(cls, "AnnibaleGPU") ||\n'
            '\t    0 == strcmp(cls, "Ace6AudioDevice") ||\n'
            '\t    0 == strcmp(cls, "AnnibaleIris"))) {\n'
            '\t\treturn true;\n'
            '\t}\n'
            '\tOSString * list = OSDynamicCast(OSString, service->getProperty("NativeSandboxGrantProcess"));\n'
            '\tif (!list) {\n'
            '\t\treturn false;\n'
            '\t}\n'
            '\tconst char * at = list->getCStringNoCopy();\n'
            '\tif (at && at[0] == \'*\' && at[1] == 0) {\n'
            '\t\treturn true;\n'
            '\t}\n'
            '\tchar name[17] = {};\n'
            '\tproc_selfname(name, sizeof(name));\n'
            '\tfor (; at && *at;) {\n'
            '\t\tsize_t length = 0;\n'
            '\t\twhile (at[length] && at[length] != \',\') {\n'
            '\t\t\t++length;\n'
            '\t\t}\n'
            '\t\tif (length && 0 == strncmp(name, at, length < sizeof(name) - 1 ? length : sizeof(name) - 1)\n'
            '\t\t    && (length >= sizeof(name) - 1 || name[length] == 0)) {\n'
            '\t\t\treturn true;\n'
            '\t\t}\n'
            '\t\tat += length + (at[length] == \',\' ? 1 : 0);\n'
            '\t}\n'
            '\treturn false;\n'
            '}\n\n'
            'extern "C" boolean_t native_adreno_connect_granted(io_object_t obj);\n'
            'extern "C" boolean_t\n'
            'native_adreno_connect_granted(io_object_t obj)\n'
            '{\n'
            '\tIOUserClient * client = OSDynamicCast(IOUserClient, (OSObject *) obj);\n'
            '\tif (!client || !client->getMetaClass()) {\n'
            '\t\treturn FALSE;\n'
            '\t}\n'
            '\tconst char * cls = client->getMetaClass()->getClassName();\n'
            '\treturn cls && (0 == strcmp(cls, "AnnibaleGPUUserClient") ||\n'
            '\t    0 == strcmp(cls, "AGXDeviceUserClient") ||\n'
            '\t    0 == strcmp(cls, "Ace6AudioUserClient") ||\n'
            '\t    0 == strcmp(cls, "AnnibaleIrisUserClient"));\n'
            '}\n\n'
        )
        patch_one(iouc_cpp,
            '/* Routine io_registry_entry_set_properties */\n',
            iouc_helpers + '/* Routine io_registry_entry_set_properties */\n',
            "iouc helpers")
        patch_one(iouc_cpp,
            '\t\telse if (0 != mac_iokit_check_set_properties(kauth_cred_get(),\n'
            '\t\t    registry_entry, obj)) {\n',
            '\t\telse if (!(OSDynamicCast(IOService, entry) && native_sandbox_grant(OSDynamicCast(IOService, entry)))\n'
            '\t\t    && 0 != mac_iokit_check_set_properties(kauth_cred_get(),\n'
            '\t\t    registry_entry, obj)) {\n',
            "iouc set_properties")
        patch_one(iouc_cpp,
            '\tif (mac_iokit_check_open_service(kauth_cred_get(), service, connect_type) != 0) {\n',
            '\tif (!native_sandbox_grant(service) && mac_iokit_check_open_service(kauth_cred_get(), service, connect_type) != 0) {\n',
            "iouc open_service")
        patch_one(iouc_cpp,
            '\t\t\telse if (0 != mac_iokit_check_open(kauth_cred_get(), client, connect_type)) {\n',
            '\t\t\telse if (!native_sandbox_grant(service)\n'
            '\t\t\t    && 0 != mac_iokit_check_open(kauth_cred_get(), client, connect_type)) {\n',
            "iouc check_open")
        patch_one(iouc_cpp,
            '\t\t\tif ((kIOReturnSuccess == res)\n'
            '\t\t\t    && gIOUCFilterCallbacks\n'
            '\t\t\t    && gIOUCFilterCallbacks->io_filter_resolver) {\n',
            '\t\t\tif ((kIOReturnSuccess == res)\n'
            '\t\t\t    && !native_sandbox_grant(service)\n'
            '\t\t\t    && gIOUCFilterCallbacks\n'
            '\t\t\t    && gIOUCFilterCallbacks->io_filter_resolver) {\n',
            "iouc filter")

        # 3. osfmk/device/iokit_rpc.c & osfmk/kern/ipc_kobject.c: plr-kobj-map-grant
        iokit_rpc = XNU / "osfmk/device/iokit_rpc.c"
        patch_one(iokit_rpc,
            'MIGEXTERN io_object_t\niokit_lookup_ident_port(\n',
            'extern boolean_t native_adreno_connect_granted(io_object_t obj);\n'
            'boolean_t native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id);\n'
            'boolean_t\n'
            'native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id)\n'
            '{\n'
            '\tif ((msgh_id != 2863 && msgh_id != 2864) || !IP_VALID(port) || ip_kotype(port) != IKOT_IOKIT_CONNECT) {\n'
            '\t\treturn FALSE;\n'
            '\t}\n'
            '\tio_object_t obj = iokit_lookup_connect_port(port);\n'
            '\tif (!obj) {\n'
            '\t\treturn FALSE;\n'
            '\t}\n'
            '\tboolean_t granted = native_adreno_connect_granted(obj);\n'
            '\tiokit_remove_connect_reference(obj);\n'
            '\treturn granted;\n'
            '}\n\n'
            'MIGEXTERN io_object_t\niokit_lookup_ident_port(\n',
            "iokit_rpc kobj_map_grant")

        ipc_kobj = XNU / "osfmk/kern/ipc_kobject.c"
        patch_one(ipc_kobj,
            '#include <ipc/ipc_port.h>\n',
            '#include <ipc/ipc_port.h>\n\nextern boolean_t native_kobj_map_grant(ipc_port_t port, mach_msg_id_t msgh_id);\n',
            "ipc_kobject decl")
        patch_one(ipc_kobj,
            '\t    mac_task_kobj_msg_evaluate != NULL) {\n',
            '\t    mac_task_kobj_msg_evaluate != NULL &&\n'
            '\t    !native_kobj_map_grant(port, request_msgh_id)) {\n',
            "ipc_kobject hook")

        # 4. osfmk/vm/vm_dyld_pager.c: plr-dyld-pages + plr-dyld-image-offset
        dyld_c = XNU / "osfmk/vm/vm_dyld_pager.c"
        patch_one(dyld_c,
            '\t\tif (delta * 4 >= PAGE_SIZE) {\n',
            '\t\tif (delta * 4 >= segInfo->page_size) {\n',
            "dyld delta")
        patch_one(dyld_c,
            '\t\tsegStartAddress = hdr->mwli_image_address + seg->segment_offset;\n'
            '\t\tsegEndAddress = segStartAddress + seg->page_count * seg->page_size;\n'
            '\t\tif (segStartAddress <= userVA && userVA < segEndAddress) {\n'
            '\t\t\tsegInfo = seg;\n'
            '\t\t\tpageIndex = (uint32_t)(userVA - segStartAddress) / PAGE_SIZE;\n',
            '\t\tif (!startsInfo->seg_info_offset[segIndex]) {\n'
            '\t\t\tcontinue;\n'
            '\t\t}\n'
            '\t\tif (seg->page_size != hdr->mwli_page_size || seg->page_size != end_contents - contents ||\n'
            '\t\t    seg->segment_offset > UINT64_MAX - hdr->mwli_image_address) {\n'
            '\t\t\treturn KERN_FAILURE;\n'
            '\t\t}\n'
            '\t\tsegStartAddress = hdr->mwli_image_address + seg->segment_offset;\n'
            '\t\tif (segStartAddress > UINT64_MAX - (uint64_t)seg->page_count * seg->page_size) {\n'
            '\t\t\treturn KERN_FAILURE;\n'
            '\t\t}\n'
            '\t\tsegEndAddress = segStartAddress + seg->page_count * seg->page_size;\n'
            '\t\tif (segStartAddress <= userVA && userVA < segEndAddress) {\n'
            '\t\t\tsegInfo = seg;\n'
            '\t\t\tif (seg->page_size > PAGE_SIZE && (userVA - segStartAddress) % seg->page_size) {\n'
            '\t\t\t\treturn KERN_INVALID_ARGUMENT;\n'
            '\t\t\t}\n'
            '\t\t\tpageIndex = (uint32_t)(userVA - segStartAddress) / seg->page_size;\n',
            "dyld seg bounds")
        patch_one(dyld_c,
            '\t\t\tif (pageIndex >= seg->page_count) {\n',
            '\t\t\tif ((uintptr_t)&seg->page_start[seg->page_count] > (uintptr_t)seg + seg->size || pageIndex >= seg->page_count) {\n',
            "dyld pageIndex bounds")
        dyld_helpers = (
            'static bool\n'
            'plr_fixup_window(uint64_t image, uint64_t va, uint64_t off,\n'
            '    uint64_t map_va, uint64_t map_off, uint64_t size, uint32_t unit,\n'
            '    uint64_t *within)\n'
            '{\n'
            '\tif (unit != 16384 || PAGE_SIZE != 4096 || va < image || va < map_va ||\n'
            '\t    off < map_off || va - map_va != off - map_off ||\n'
            '\t    ((image | va | off | map_va | map_off) & (PAGE_SIZE - 1)) ||\n'
            '\t    size < unit || size > UINT64_MAX - map_off || size > UINT64_MAX - map_va) {\n'
            '\t\treturn false;\n'
            '\t}\n'
            '\tconst uint64_t delta = (va - image) & (unit - 1);\n'
            '\tconst uint64_t rel = off - map_off;\n'
            '\tif (rel < delta || rel - delta > size - unit) {\n'
            '\t\treturn false;\n'
            '\t}\n'
            '\t*within = delta;\n'
            '\treturn true;\n'
            '}\n\n'
            'static kern_return_t\n'
            'dyld_pager_peek(\n'
            '\tvm_object_t                    object,\n'
            '\tvm_object_offset_t             backing_offset,\n'
            '\tvoid                           *buffer,\n'
            '\tstruct vm_object_fault_info    *fault_info)\n'
            '{\n'
            '\tvm_page_t page, top_page = VM_PAGE_NULL;\n'
            '\tvm_prot_t prot;\n'
            '\tkern_return_t error_code;\n'
            '\tvm_fault_return_t vmfr;\n'
            '\tstruct vm_object_fault_info local_fault = *fault_info;\n'
            '\tlocal_fault.lo_offset = backing_offset;\n'
            '\tlocal_fault.hi_offset = backing_offset + PAGE_SIZE;\n'
            'retry:\n'
            '\tvm_object_lock(object);\n'
            '\tvm_object_paging_begin(object);\n'
            '\terror_code = 0;\n'
            '\tprot = VM_PROT_READ;\n'
            '\tpage = VM_PAGE_NULL;\n'
            '\tvmfr = vm_fault_page(object, backing_offset, VM_PROT_READ, FALSE, FALSE, &prot, &page, &top_page, NULL,\n'
            '\t    &error_code, FALSE, &local_fault);\n'
            '\tswitch (vmfr) {\n'
            '\tcase VM_FAULT_SUCCESS:\n'
            '\t\tbreak;\n'
            '\tcase VM_FAULT_RETRY:\n'
            '\t\tgoto retry;\n'
            '\tcase VM_FAULT_MEMORY_SHORTAGE:\n'
            '\t\tif (vm_page_wait(local_fault.interruptible)) {\n'
            '\t\t\tgoto retry;\n'
            '\t\t}\n'
            '\t\treturn KERN_RESOURCE_SHORTAGE;\n'
            '\tcase VM_FAULT_SUCCESS_NO_VM_PAGE:\n'
            '\t\tvm_object_paging_end(object);\n'
            '\t\tvm_object_unlock(object);\n'
            '\t\treturn KERN_MEMORY_ERROR;\n'
            '\tdefault:\n'
            '\t\treturn KERN_MEMORY_ERROR;\n'
            '\t}\n'
            '\tvm_object_t page_object = VM_PAGE_OBJECT(page);\n'
            '\tconst void *source = (const void *)phystokv((pmap_paddr_t)VM_PAGE_GET_PHYS_PAGE(page) << PAGE_SHIFT);\n'
            '\tif (page_object->code_signed) {\n'
            '\t\tvm_page_validate_cs_mapped(page, PAGE_SIZE, 0, source);\n'
            '\t}\n'
            '\tconst bool tainted = page->vmp_cs_tainted;\n'
            '\tif (!tainted) {\n'
            '\t\tbcopy(source, buffer, PAGE_SIZE);\n'
            '\t}\n'
            '\tvm_page_wakeup_done(page_object, page);\n'
            '\tvm_object_paging_end(page_object);\n'
            '\tvm_object_unlock(page_object);\n'
            '\tif (top_page != VM_PAGE_NULL) {\n'
            '\t\tvm_object_lock(object);\n'
            '\t\tVM_PAGE_FREE(top_page);\n'
            '\t\tvm_object_paging_end(object);\n'
            '\t\tvm_object_unlock(object);\n'
            '\t}\n'
            '\treturn tainted ? KERN_CODESIGN_ERROR : KERN_SUCCESS;\n'
            '}\n\n'
        )
        patch_one(dyld_c,
            '/*\n * dyld_pager_data_request()\n',
            dyld_helpers + '/*\n * dyld_pager_data_request()\n',
            "dyld_pager_peek def")
        patch_one(dyld_c,
            '\tuint64_t                userVA;\n',
            '\tuint64_t                userVA;\n'
            '\tuint32_t                mwli_page_size;\n'
            '\tvoid                   *fixup_buffer = NULL;\n'
            '\tvoid                   *fixup_alloc = NULL;\n'
            '\tuint32_t                i;\n',
            "dyld locals")
        patch_one(dyld_c,
            '\thdr = (struct mwl_info_hdr *)pager->dyld_link_info;\n',
            '\thdr = (struct mwl_info_hdr *)pager->dyld_link_info;\n'
            '\tmwli_page_size = hdr->mwli_page_size;\n'
            '\tif (mwli_page_size != PAGE_SIZE && !(PAGE_SIZE == 4096 && mwli_page_size == 16384)) {\n'
            '\t\treturn KERN_INVALID_ARGUMENT;\n'
            '\t}\n',
            "dyld mwli_page_size")
        patch_one(dyld_c,
            '\tvm_object_reference(src_top_object); /* keep the source object alive */\n',
            '\tvm_object_reference(src_top_object); /* keep the source object alive */\n'
            '\tif (mwli_page_size > PAGE_SIZE) {\n'
            '\t\tfixup_alloc = kalloc_data(2 * (vm_size_t)mwli_page_size, Z_WAITOK);\n'
            '\t\tif (fixup_alloc == NULL) {\n'
            '\t\t\tretval = KERN_RESOURCE_SHORTAGE;\n'
            '\t\t\tgoto done;\n'
            '\t\t}\n'
            '\t\tfixup_buffer = (void *)(((uintptr_t)fixup_alloc + mwli_page_size - 1) & ~((uintptr_t)mwli_page_size - 1));\n'
            '\t}\n',
            "dyld fixup_alloc")
        patch_one(dyld_c,
            '\t\tbcopy((const char *)src_vaddr, (char *)dst_vaddr, PAGE_SIZE);\n',
            '\t\tbcopy((const char *)src_vaddr, (char *)dst_vaddr, PAGE_SIZE);\n'
            '\t\tassert(VM_PAGE_OBJECT(src_page) == src_page_object);\n'
            '\t\tassert(src_page->vmp_busy);\n'
            '\t\tassert(src_page_object->paging_in_progress > 0);\n'
            '\t\tvm_object_lock(src_page_object);\n'
            '\t\tvm_page_wakeup_done(src_top_object, src_page);\n'
            '\t\tsrc_page = VM_PAGE_NULL;\n'
            '\t\tvm_object_paging_end(src_page_object);\n'
            '\t\tvm_object_unlock(src_page_object);\n'
            '\t\tif (top_page != VM_PAGE_NULL) {\n'
            '\t\t\tassert(VM_PAGE_OBJECT(top_page) == src_top_object);\n'
            '\t\t\tvm_object_lock(src_top_object);\n'
            '\t\t\tVM_PAGE_FREE(top_page);\n'
            '\t\t\tvm_object_paging_end(src_top_object);\n'
            '\t\t\tvm_object_unlock(src_top_object);\n'
            '\t\t}\n',
            "dyld early release")
        patch_one(dyld_c,
            '\t\t\tif (pager->dyld_file_offset[r] <= o &&\n'
            '\t\t\t    o < pager->dyld_file_offset[r] + pager->dyld_size[r]) {\n',
            '\t\t\tif (pager->dyld_file_offset[r] <= o &&\n'
            '\t\t\t    o - pager->dyld_file_offset[r] < pager->dyld_size[r] &&\n'
            '\t\t\t    o - pager->dyld_file_offset[r] <= UINT64_MAX - pager->dyld_address[r]) {\n',
            "dyld range check")
        patch_one(dyld_c,
            '\t\t} else if (fixup_page(dst_vaddr, dst_vaddr + PAGE_SIZE, userVA, pager) != KERN_SUCCESS) {\n',
            '\t\t} else if (mwli_page_size > PAGE_SIZE) {\n'
            '\t\t\tconst vm_object_offset_t page_off = offset + cur_offset;\n'
            '\t\t\tuint64_t within;\n'
            '\t\t\tif (!plr_fixup_window(hdr->mwli_image_address, userVA, page_off,\n'
            '\t\t\t    pager->dyld_address[r], pager->dyld_file_offset[r],\n'
            '\t\t\t    pager->dyld_size[r], mwli_page_size, &within)) {\n'
            '\t\t\t\tprintf("PLR dyld range rejected va=%llx image=%llx off=%llx map=%llx/%llx size=%llx\\n",\n'
            '\t\t\t\t    userVA, (uint64_t)hdr->mwli_image_address, (uint64_t)page_off,\n'
            '\t\t\t\t    (uint64_t)pager->dyld_address[r], (uint64_t)pager->dyld_file_offset[r],\n'
            '\t\t\t\t    (uint64_t)pager->dyld_size[r]);\n'
            '\t\t\t\tretval = KERN_INVALID_ARGUMENT;\n'
            '\t\t\t\tbreak;\n'
            '\t\t\t}\n'
            '\t\t\tconst vm_object_offset_t base_off = page_off - within;\n'
            '\t\t\tconst uint32_t part = (uint32_t)(within / PAGE_SIZE);\n'
            '\t\t\tconst uint64_t base_userVA = userVA - within;\n'
            '\t\t\tbcopy((const char *)dst_vaddr, (char *)fixup_buffer + (vm_offset_t)part * PAGE_SIZE, PAGE_SIZE);\n'
            '\t\t\tretval = KERN_SUCCESS;\n'
            '\t\t\tfor (i = 0; i < mwli_page_size / PAGE_SIZE; ++i) {\n'
            '\t\t\t\tif (i == part) {\n'
            '\t\t\t\t\tcontinue;\n'
            '\t\t\t\t}\n'
            '\t\t\t\tkr = dyld_pager_peek(src_top_object, base_off + (vm_object_offset_t)i * PAGE_SIZE,\n'
            '\t\t\t\t    (char *)fixup_buffer + (vm_object_offset_t)i * PAGE_SIZE, &fault_info);\n'
            '\t\t\t\tif (kr != KERN_SUCCESS) {\n'
            '\t\t\t\t\tretval = kr;\n'
            '\t\t\t\t\tbreak;\n'
            '\t\t\t\t}\n'
            '\t\t\t}\n'
            '\t\t\tif (retval == KERN_SUCCESS) {\n'
            '\t\t\t\tif (fixup_page((vm_offset_t)fixup_buffer, (vm_offset_t)fixup_buffer + mwli_page_size, base_userVA, pager) != KERN_SUCCESS) {\n'
            '\t\t\t\t\tretval = KERN_FAILURE;\n'
            '\t\t\t\t} else {\n'
            '\t\t\t\t\tbcopy((const char *)fixup_buffer + (vm_offset_t)part * PAGE_SIZE, (char *)dst_vaddr, PAGE_SIZE);\n'
            '\t\t\t\t}\n'
            '\t\t\t}\n'
            '\t\t} else if (fixup_page(dst_vaddr, dst_vaddr + PAGE_SIZE, userVA, pager) != KERN_SUCCESS) {\n',
            "dyld fixup_window")
        patch_one(dyld_c,
            '\t\tassert(VM_PAGE_OBJECT(src_page) == src_page_object);\n'
            '\t\tassert(src_page->vmp_busy);\n'
            '\t\tassert(src_page_object->paging_in_progress > 0);\n'
            '\t\tvm_object_lock(src_page_object);\n'
            '\n'
            '\t\t/*\n'
            '\t\t * Cleanup the result of vm_fault_page() of the source page.\n'
            '\t\t */\n'
            '\t\tvm_page_wakeup_done(src_top_object, src_page);\n'
            '\t\tsrc_page = VM_PAGE_NULL;\n'
            '\t\tvm_object_paging_end(src_page_object);\n'
            '\t\tvm_object_unlock(src_page_object);\n'
            '\n'
            '\t\tif (top_page != VM_PAGE_NULL) {\n'
            '\t\t\tassert(VM_PAGE_OBJECT(top_page) == src_top_object);\n'
            '\t\t\tvm_object_lock(src_top_object);\n'
            '\t\t\tVM_PAGE_FREE(top_page);\n'
            '\t\t\tvm_object_paging_end(src_top_object);\n'
            '\t\t\tvm_object_unlock(src_top_object);\n'
            '\t\t}\n'
            '\t}\n',
            '\t\tif (retval != KERN_SUCCESS) {\n\t\t\tbreak;\n\t\t}\n\t}\n',
            "dyld remove old release")
        patch_one(dyld_c,
            '\tif (src_top_object != VM_OBJECT_NULL) {\n'
            '\t\tvm_object_deallocate(src_top_object);\n'
            '\t}\n'
            '\treturn retval;\n',
            '\tif (src_top_object != VM_OBJECT_NULL) {\n'
            '\t\tvm_object_deallocate(src_top_object);\n'
            '\t}\n'
            '\tif (fixup_alloc != NULL) {\n'
            '\t\tkfree_data(fixup_alloc, 2 * (vm_size_t)mwli_page_size);\n'
            '\t}\n'
            '\treturn retval;\n',
            "dyld free fixup_alloc")

        # 5. bsd/kern/kern_memorystatus.c: nuwa-jetsam-min-memlimit (128 MB floor, override jetsam-min-mb)
        ms_c = XNU / "bsd/kern/kern_memorystatus.c"
        patch_one(ms_c,
            '__private_extern__ void\nmemorystatus_init(void)\n',
            'static int32_t memorystatus_min_memlimit_mb = 128;\n\n'
            '__private_extern__ void\nmemorystatus_init(void)\n',
            "ms static")
        patch_one(ms_c,
            '\t\tPE_get_default("kern.jetsam_idle_snapshot", &memorystatus_idle_snapshot, sizeof(memorystatus_idle_snapshot));\n\t}\n',
            '\t\tPE_get_default("kern.jetsam_idle_snapshot", &memorystatus_idle_snapshot, sizeof(memorystatus_idle_snapshot));\n\t}\n'
            '\tPE_parse_boot_argn("jetsam-min-mb", &memorystatus_min_memlimit_mb, sizeof(memorystatus_min_memlimit_mb));\n',
            "ms bootarg")
        patch_one(ms_c,
            '\tif (default_inactive_limit && inactive_limit == default_inactive_limit) {\n'
            '\t\toptions |= MEMLIMIT_INACTIVE_FATAL;\n'
            '\t}\n',
            '\tif (default_inactive_limit && inactive_limit == default_inactive_limit) {\n'
            '\t\toptions |= MEMLIMIT_INACTIVE_FATAL;\n'
            '\t}\n'
            '\tif (memorystatus_min_memlimit_mb > 0) {\n'
            '\t\tif (active_limit > 0 && active_limit < memorystatus_min_memlimit_mb) {\n'
            '\t\t\tactive_limit = memorystatus_min_memlimit_mb;\n'
            '\t\t}\n'
            '\t\tif (inactive_limit > 0 && inactive_limit < memorystatus_min_memlimit_mb) {\n'
            '\t\t\tinactive_limit = memorystatus_min_memlimit_mb;\n'
            '\t\t}\n'
            '\t}\n',
            "ms floor")

        # 6. bsd/vfs/kpi_vfs.c: data-protection class emulation on !MNT_CPROTECT writable Data
        #    defaulting enabled=1 unless owner-dataprotect=0 is explicitly passed.
        kpi_c = XNU / "bsd/vfs/kpi_vfs.c"
        dp_helpers = (
            '#include <pexpert/pexpert.h>\n'
            '#define NATIVE_DATAPROTECT_XATTR "com.unixnu.dataprotect-class"\n'
            '#define NATIVE_DATAPROTECT_CLASS_D 4\n\n'
            'static int\n'
            'native_dataprotect_emulated(vnode_t vp)\n'
            '{\n'
            '\tstatic int enabled = -1;\n'
            '\tif (enabled < 0) {\n'
            '\t\tuint32_t value = 1;\n'
            '\t\tPE_parse_boot_argn("owner-dataprotect", &value, sizeof(value));\n'
            '\t\tenabled = (value != 0) ? 1 : 0;\n'
            '\t}\n'
            '\tmount_t mp = vp != NULLVP ? vnode_mount(vp) : NULL;\n'
            '\treturn enabled && mp != NULL && !(vfs_flags(mp) & MNT_CPROTECT) && !vfs_isrdonly(mp) &&\n'
            '\t       (vnode_isreg(vp) || vnode_isdir(vp));\n'
            '}\n\n'
            'static void\n'
            'native_dataprotect_store_xattr(vnode_t vp, uint32_t dp_class, vfs_context_t ctx)\n'
            '{\n'
            '\tif (vp == NULLVP || dp_class == 0 || dp_class > 7) {\n'
            '\t\treturn;\n'
            '\t}\n'
            '\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_WRITE);\n'
            '\tif (uio == NULL) {\n'
            '\t\treturn;\n'
            '\t}\n'
            '\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));\n'
            '\t(void)vn_setxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, XATTR_NOSECURITY, ctx);\n'
            '\tuio_free(uio);\n'
            '}\n\n'
            'static void\n'
            'native_dataprotect_getattr(vnode_t vp, struct vnode_attr *vap, vfs_context_t ctx)\n'
            '{\n'
            '\tuint32_t dp_class = 0;\n'
            '\tsize_t size = sizeof(dp_class);\n'
            '\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_READ);\n'
            '\tif (uio == NULL) {\n'
            '\t\treturn;\n'
            '\t}\n'
            '\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));\n'
            '\tif (vn_getxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, &size, XATTR_NOSECURITY, ctx) != 0 ||\n'
            '\t    dp_class == 0 || dp_class > 7) {\n'
            '\t\tdp_class = NATIVE_DATAPROTECT_CLASS_D;\n'
            '\t}\n'
            '\tuio_free(uio);\n'
            '\tvap->va_dataprotect_class = dp_class;\n'
            '\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);\n'
            '}\n\n'
            'static void\n'
            'native_dataprotect_setattr(vnode_t vp, struct vnode_attr *vap, vfs_context_t ctx)\n'
            '{\n'
            '\tuint32_t dp_class = vap->va_dataprotect_class;\n'
            '\tuio_t uio = uio_create(1, 0, UIO_SYSSPACE, UIO_WRITE);\n'
            '\tif (uio == NULL) {\n'
            '\t\treturn;\n'
            '\t}\n'
            '\tuio_addiov(uio, CAST_USER_ADDR_T(&dp_class), sizeof(dp_class));\n'
            '\tif (vn_setxattr(vp, NATIVE_DATAPROTECT_XATTR, uio, XATTR_NOSECURITY, ctx) == 0) {\n'
            '\t\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);\n'
            '\t\tVATTR_CLEAR_ACTIVE(vap, va_dataprotect_class);\n'
            '\t}\n'
            '\tuio_free(uio);\n'
            '}\n\n'
        )
        patch_one(kpi_c,
            'int\nVNOP_COMPOUND_OPEN(vnode_t dvp, vnode_t *vpp, struct nameidata *ndp, int32_t flags, int32_t fmode, uint32_t *statusp, struct vnode_attr *vap, vfs_context_t ctx)\n',
            dp_helpers + 'int\nVNOP_COMPOUND_OPEN(vnode_t dvp, vnode_t *vpp, struct nameidata *ndp, int32_t flags, int32_t fmode, uint32_t *statusp, struct vnode_attr *vap, vfs_context_t ctx)\n',
            "kpi helpers")
        patch_one(kpi_c,
            '\tstruct componentname *cnp = &ndp->ni_cnd;\n',
            '\tstruct componentname *cnp = &ndp->ni_cnd;\n\tuint32_t saved_dp_class = 0;\n',
            "kpi compound local")
        patch_one(kpi_c,
            '\t\tpanic("Don\'t want create, but have a vap?");\n\t}\n',
            '\t\tpanic("Don\'t want create, but have a vap?");\n\t}\n'
            '\tif (want_create && vap != NULL && VATTR_IS_ACTIVE(vap, va_dataprotect_class) && native_dataprotect_emulated(dvp)) {\n'
            '\t\tsaved_dp_class = vap->va_dataprotect_class;\n'
            '\t\tVATTR_CLEAR_ACTIVE(vap, va_dataprotect_class);\n'
            '\t}\n',
            "kpi compound strip")
        patch_one(kpi_c,
            '\tif (did_create) {\n',
            '\tif (did_create) {\n'
            '\t\tif (_err == 0 && saved_dp_class != 0 && vpp != NULL && *vpp != NULLVP) {\n'
            '\t\t\tnative_dataprotect_store_xattr(*vpp, saved_dp_class, ctx);\n'
            '\t\t\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);\n'
            '\t\t}\n',
            "kpi compound store")
        patch_one(kpi_c,
            '\tstruct vnop_create_args a;\n',
            '\tstruct vnop_create_args a;\n'
            '\tuint32_t saved_dp_class = 0;\n'
            '\tif (vap != NULL && VATTR_IS_ACTIVE(vap, va_dataprotect_class) && native_dataprotect_emulated(dvp)) {\n'
            '\t\tsaved_dp_class = vap->va_dataprotect_class;\n'
            '\t\tVATTR_CLEAR_ACTIVE(vap, va_dataprotect_class);\n'
            '\t}\n',
            "kpi create strip")
        patch_one(kpi_c,
            '\t\tDTRACE_FSINFO(create, vnode_t, *vpp);\n',
            '\t\tDTRACE_FSINFO(create, vnode_t, *vpp);\n'
            '\t\tif (saved_dp_class != 0) {\n'
            '\t\t\tnative_dataprotect_store_xattr(*vpp, saved_dp_class, ctx);\n'
            '\t\t\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);\n'
            '\t\t}\n',
            "kpi create store")
        patch_one(kpi_c,
            '\tDTRACE_FSINFO(getattr, vnode_t, vp);\n',
            '\tDTRACE_FSINFO(getattr, vnode_t, vp);\n'
            '\tif (_err == 0 && VATTR_IS_ACTIVE(vap, va_dataprotect_class) && native_dataprotect_emulated(vp)) {\n'
            '\t\tnative_dataprotect_getattr(vp, vap, ctx);\n'
            '\t}\n',
            "kpi getattr")
        patch_in_fn(kpi_c, 'VNOP_SETATTR(vnode_t vp,',
            '\t_err = (*vp->v_op[vnop_setattr_desc.vdesc_offset])(&a);\n',
            '\tif (VATTR_IS_ACTIVE(vap, va_dataprotect_class) && native_dataprotect_emulated(vp)) {\n'
            '\t\tnative_dataprotect_setattr(vp, vap, ctx);\n'
            '\t\tif (vap->va_active == 0) {\n'
            '\t\t\treturn 0;\n'
            '\t\t}\n'
            '\t}\n',
            "kpi setattr")
        patch_one(kpi_c,
            '\tstruct vnop_mkdir_args a;\n',
            '\tstruct vnop_mkdir_args a;\n'
            '\tuint32_t saved_dp_class = 0;\n'
            '\tif (vap != NULL && VATTR_IS_ACTIVE(vap, va_dataprotect_class) && native_dataprotect_emulated(dvp)) {\n'
            '\t\tsaved_dp_class = vap->va_dataprotect_class;\n'
            '\t\tVATTR_CLEAR_ACTIVE(vap, va_dataprotect_class);\n'
            '\t}\n',
            "kpi mkdir strip")
        patch_one(kpi_c,
            '\t\tDTRACE_FSINFO(mkdir, vnode_t, *vpp);\n',
            '\t\tDTRACE_FSINFO(mkdir, vnode_t, *vpp);\n'
            '\t\tif (saved_dp_class != 0) {\n'
            '\t\t\tnative_dataprotect_store_xattr(*vpp, saved_dp_class, ctx);\n'
            '\t\t\tVATTR_SET_SUPPORTED(vap, va_dataprotect_class);\n'
            '\t\t}\n',
            "kpi mkdir store")

        # 7. security/mac_process.c: R73 ace6-debug=1 hooks + ExtensionKit union-root launch constraint rescue
        mp_c = XNU / "security/mac_process.c"
        patch_one(mp_c,
            '#include <sys/spawn.h>\n',
            '#include <sys/spawn.h>\n#include <sys/codesign.h>\n#include <sys/mount.h>\n#include <pexpert/pexpert.h>\n',
            "mp hdr")
        mp_helpers = (
            '\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            'extern int ace6_verified_systemos_device(dev_t *, char *, size_t);\n'
            'static bool ace6_debug_bootarg_enabled(void) {\n'
            '\tstatic int cached = -1;\n'
            '\tint val = __atomic_load_n(&cached, __ATOMIC_RELAXED);\n'
            '\tif (__improbable(val < 0)) {\n'
            '\t\tuint32_t flag = 0;\n'
            '\t\tval = (PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1) ? 1 : 0;\n'
            '\t\t__atomic_store_n(&cached, val, __ATOMIC_RELAXED);\n'
            '\t}\n'
            '\treturn val == 1;\n'
            '}\n'
            'static bool ace6_debug_is_root_cred(kauth_cred_t cred) {\n'
            '\treturn ace6_debug_bootarg_enabled() && cred != NULL && kauth_cred_getuid(cred) == 0;\n'
            '}\n'
            'static bool ace6_debug_is_dev_path(struct vnode *vp) {\n'
            '\tif (vp == NULLVP) return false;\n'
            '\tchar *path = zalloc(ZV_NAMEI);\n'
            '\tif (path == NULL) return false;\n'
            '\tint len = MAXPATHLEN;\n'
            '\tbool match = false;\n'
            '\tif (vn_getpath(vp, path, &len) == 0) {\n'
            '\t\tmatch = strncmp(path, "/private/var/jb/", 16) == 0 ||\n'
            '\t\t    strncmp(path, "/var/jb/", 8) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/tmp/", 17) == 0 ||\n'
            '\t\t    strncmp(path, "/var/tmp/", 9) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/maple/", 19) == 0 ||\n'
            '\t\t    strncmp(path, "/var/maple/", 11) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/ngpu/", 18) == 0 ||\n'
            '\t\t    strncmp(path, "/var/ngpu/", 10) == 0;\n'
            '\t}\n'
            '\tzfree(ZV_NAMEI, path);\n'
            '\treturn match;\n'
            '}\n'
            'static bool ace6_ext_launch_desc_mismatch(const char *desc, size_t size) {\n'
            '\tstatic const char marker[] = "c[1]p[1]m[1]e[4]";\n'
            '\tif (desc == NULL || size < sizeof(marker) - 1) return false;\n'
            '\tfor (size_t i = 0; i + sizeof(marker) - 1 <= size; i++) {\n'
            '\t\tif (!memcmp(desc + i, marker, sizeof(marker) - 1)) return true;\n'
            '\t}\n'
            '\treturn false;\n'
            '}\n'
            'static bool ace6_ext_launch_allowed(struct vnode *vp, struct image_params *imgp, const char *path) {\n'
            '\tstatic const char prefix[] = "/System/Library/ExtensionKit/Extensions/";\n'
            '\tbool valid = (imgp->ip_csflags & CS_VALID) == CS_VALID;\n'
            '\tbool vreg = vp != NULLVP && vnode_vtype(vp) == VREG;\n'
            '\tbool same_mnt = vreg && rootvnode && vnode_mount(vp) == vnode_mount(rootvnode);\n'
            '\tstruct cs_blob *blob = vreg ? csvnode_get_blob(vp, imgp->ip_arch_offset) : NULL;\n'
            '\tbool plat = blob != NULL && csblob_get_platform_binary(blob);\n'
            '\tbool prefix_ok = path != NULL && !strncmp(path, prefix, sizeof(prefix) - 1) && path[sizeof(prefix) - 1];\n'
            '\tdev_t systemos = NODEV, mdev = NODEV;\n'
            '\tchar device[64] = {0};\n'
            '\tbool src_ok = ace6_verified_systemos_device(&systemos, device, sizeof(device));\n'
            '\tif (same_mnt) {\n'
            '\t\tvnode_t devvp = vfs_devvp(vnode_mount(vp));\n'
            '\t\tif (devvp) { mdev = vnode_specrdev(devvp); vnode_put(devvp); }\n'
            '\t}\n'
            '\treturn valid && vreg && same_mnt && plat && prefix_ok && src_ok && mdev == systemos;\n'
            '}\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP */\n\n'
        )
        patch_one(mp_c,
            'int\nmac_proc_check_debug(proc_ident_t tracing_ident, kauth_cred_t tracing_cred, proc_ident_t traced_ident)\n',
            mp_helpers + 'int\nmac_proc_check_debug(proc_ident_t tracing_ident, kauth_cred_t tracing_cred, proc_ident_t traced_ident)\n',
            "mp helpers")
        patch_in_fn(mp_c, 'mac_proc_check_debug(', '\tif (!enforce) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(tracing_cred)) return 0;\n#endif\n',
            "mp check_debug")
        patch_in_fn(mp_c, 'mac_proc_check_remote_thread_create(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp remote_thread")
        patch_in_fn(mp_c, 'mac_proc_check_get_task(', '\tMAC_CHECK(proc_check_get_task_with_flavor',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(cred)) return 0;\n#endif\n',
            "mp get_task")
        patch_in_fn(mp_c, 'mac_proc_check_expose_task(', '\tMAC_CHECK(proc_check_expose_task_with_flavor',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(cred)) return 0;\n#endif\n',
            "mp expose_task")
        patch_in_fn(mp_c, 'mac_proc_check_mprotect(', '\tif (!mac_proc_check_enforce(proc)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() &&\n'
            '\t    ((proc_getcsflags(proc) & CS_DEBUGGED) != 0 ||\n'
            '\t     (proc->p_lflag & P_LTRACED) != 0 ||\n'
            '\t     kauth_cred_getuid(current_cached_proc_cred(proc)) == 0)) return 0;\n'
            '#endif\n',
            "mp mprotect")
        patch_in_fn(mp_c, 'mac_proc_check_run_cs_invalid(', '\tMAC_CHECK(proc_check_run_cs_invalid',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_bootarg_enabled()) return 0;\n#endif\n',
            "mp run_cs_invalid")
        patch_in_fn(mp_c, 'mac_proc_check_signal(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp signal")
        patch_in_fn(mp_c, 'mac_proc_check_suspend_resume(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp suspend_resume")
        patch_in_fn(mp_c, 'mac_proc_check_launch_constraints(', '\tMAC_POLICY_ITERATE({',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() && ace6_debug_is_dev_path(vp)) {\n'
            '\t\tif (reasonp != NULL) *reasonp = OS_REASON_NULL;\n'
            '\t\treturn 0;\n'
            '\t}\n'
            '#endif\n',
            "mp launch_constraints")
        patch_in_fn(mp_c, 'policy_fail:\n', '\t\tif (error == 0) {\n',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\t\tif (error != 0 && ace6_ext_launch_desc_mismatch(fatal_failure_desc, fatal_failure_desc_len) &&\n'
            '\t\t    ace6_ext_launch_allowed(vp, imgp, path)) {\n'
            '\t\t\terror = 0;\n'
            '\t\t\tif (reasonp != NULL) *reasonp = OS_REASON_NULL;\n'
            '\t\t\tif (vn_path) zfree(ZV_NAMEI, vn_path);\n'
            '\t\t\tif (fatal_failure_desc_len > 0 && fatal_failure_desc != NULL) kfree_data(fatal_failure_desc, fatal_failure_desc_len);\n'
            '\t\t\treturn 0;\n'
            '\t\t}\n'
            '#endif\n',
            "mp ext launch rescue")

        # 8. security/mac_vfs.c: root mount + rescue 4K ad-hoc sigs under /private/var/{jb,tmp,maple,ngpu}/
        mv_c = XNU / "security/mac_vfs.c"
        patch_one(mv_c,
            '#include <security/mac_internal.h>\n',
            '#include <security/mac_internal.h>\n#include <pexpert/pexpert.h>\n',
            "mv hdr")
        mv_helpers = (
            '\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            'static bool ace6_vfs_debug_enabled(void) {\n'
            '\tstatic int cached = -1;\n'
            '\tint val = __atomic_load_n(&cached, __ATOMIC_RELAXED);\n'
            '\tif (__improbable(val < 0)) {\n'
            '\t\tuint32_t flag = 0;\n'
            '\t\tval = (PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1) ? 1 : 0;\n'
            '\t\t__atomic_store_n(&cached, val, __ATOMIC_RELAXED);\n'
            '\t}\n'
            '\treturn val == 1;\n'
            '}\n'
            'static bool ace6_vfs_debug_mount_allowed(kauth_cred_t cred) {\n'
            '\treturn ace6_vfs_debug_enabled() && cred != NULL && kauth_cred_getuid(cred) == 0;\n'
            '}\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP */\n\n'
        )
        patch_one(mv_c,
            'int\nmac_vnode_check_signature(struct vnode *vp, struct cs_blob *cs_blob,\n',
            mv_helpers + 'int\nmac_vnode_check_signature(struct vnode *vp, struct cs_blob *cs_blob,\n',
            "mv helpers")
        mv_text = mv_c.read_text()
        sig_rescue = (
            '\t\t\t#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\t\t\tif (ace6_vfs_debug_enabled() &&\n'
            '\t\t\t    (strncmp(nuwa_path, "/private/var/jb/", 16) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/jb/", 8) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/tmp/", 17) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/tmp/", 9) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/maple/", 19) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/maple/", 11) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/ngpu/", 18) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/ngpu/", 10) == 0)) {\n'
            '\t\t\t\t*cs_flags = (*cs_flags | CS_VALID | CS_SIGNED | CS_PLATFORM_BINARY) & ~CS_REQUIRE_LV;\n'
            '\t\t\t\tif (signer_type != NULL) *signer_type = 0;\n'
            '\t\t\t\terror = 0;\n'
            '\t\t\t\tzfree(ZV_NAMEI, nuwa_path);\n'
            '\t\t\t\tgoto out;\n'
            '\t\t\t}\n'
            '\t\t\t#endif\n'
        )
        idx = mv_text.index('int\nmac_vnode_check_signature(')
        out_lbl = mv_text.find('\nout:', idx)
        if 'zfree(ZV_NAMEI, nuwa_path);' in mv_text[idx:out_lbl]:
            last_zfree = mv_text.rfind('\t\t\tzfree(ZV_NAMEI, nuwa_path);\n', idx, out_lbl)
            assert last_zfree != -1, "nuwa_path zfree not found"
            mv_text = mv_text[:last_zfree] + sig_rescue + mv_text[last_zfree:]
        else:
            standalone = (
                '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
                '\tif (error != 0 && ace6_vfs_debug_enabled()) {\n'
                '\t\tchar *nuwa_path = zalloc(ZV_NAMEI);\n'
                '\t\tif (nuwa_path != NULL) {\n'
                '\t\t\tint nuwa_len = MAXPATHLEN;\n'
                '\t\t\tif (vn_getpath(vp, nuwa_path, &nuwa_len) == 0) {\n'
                + sig_rescue +
                '\t\t\t}\n'
                '\t\t\tzfree(ZV_NAMEI, nuwa_path);\n'
                '\t\t}\n'
                '\t}\n'
                '#endif\n'
            )
            mv_text = mv_text[:out_lbl + 1] + standalone + mv_text[out_lbl + 1:]
        mv_c.write_text(mv_text)
        patch_in_fn(mv_c, 'mac_mount_check_mount(', '\tif (!mac_cred_check_enforce(cred)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n#endif\n',
            "mv check_mount")
        patch_in_fn(mv_c, 'mac_mount_check_mount_late(', '\tif (!mac_cred_check_enforce(cred)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n#endif\n',
            "mv check_mount_late")

        # 9. osfmk/arm64/locore.s: disable EL0 PAC keys for non-arm64e threads (NO_MONITOR path)
        locore_s = XNU / "osfmk/arm64/locore.s"
        patch_one(locore_s,
            '.macro EL0_64_VECTOR guest_label\n'
            '\tstp\t\tx0, x1, [sp, #-16]!\t\t\t\t\t// Save x0 and x1 to the exception stack\n',
            '.macro EL0_64_VECTOR guest_label\n'
            '\tstp\t\tx0, x1, [sp, #-16]!\t\t\t\t\t// Save x0 and x1 to the exception stack\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP) && defined(HAS_APPLE_PAC)\n'
            '\tmrs\t\tx0, SCTLR_EL1\n'
            '\ttbnz\tx0, #SCTLR_PACIA_ENABLED_SHIFT, Lel0_jop_keys_on_\\@\n'
            '\tMOV64\tx1, SCTLR_PAC_KEYS_ENABLED\n'
            '\torr\t\tx0, x0, x1\n'
            '\tmsr\t\tSCTLR_EL1, x0\n'
            '\tisb\t\tsy\n'
            'Lel0_jop_keys_on_\\@:\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP && HAS_APPLE_PAC */\n',
            "locore.s EL0_64_VECTOR")
        patch_one(locore_s,
            '\tstrb\twzr, [x1, CPU_SYNC_ON_CSWITCH]\n\n'
            '\t/* Restore arm_saved_state64 */\n',
            '\tstrb\twzr, [x1, CPU_SYNC_ON_CSWITCH]\n\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP) && defined(HAS_APPLE_PAC)\n'
            '\tmrs\t\tx2, SPSR_EL1\n'
            '\ttst\t\tw2, PSR64_MODE_EL_MASK\n'
            '\tb.ne\tLskip_user_jop_keys_off\n'
            '\tmrs\t\tx2, TPIDR_EL1\n'
            '\tldr\t\tw2, [x2, TH_ARM_MACHINE_FLAGS]\n'
            '\ttbz\t\tw2, #ARM_MACHINE_THREAD_DISABLE_USER_JOP_SHIFT, Lskip_user_jop_keys_off\n'
            '\tmrs\t\tx2, SCTLR_EL1\n'
            '\tMOV64\tx3, SCTLR_PAC_KEYS_ENABLED\n'
            '\tbic\t\tx2, x2, x3\n'
            '\tmsr\t\tSCTLR_EL1, x2\n'
            'Lskip_user_jop_keys_off:\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP && HAS_APPLE_PAC */\n\n'
            '\t/* Restore arm_saved_state64 */\n',
            "locore.s Lexception_return_restore_registers")

        run(["git", "diff", "--",
             "bsd/miscfs/bindfs/bindfs.h", "bsd/miscfs/bindfs/bind_vnops.c", "bsd/miscfs/bindfs/bind_vfsops.c",
             "iokit/Kernel/IOUserClient.cpp", "osfmk/device/iokit_rpc.c", "osfmk/kern/ipc_kobject.c",
             "osfmk/vm/vm_dyld_pager.c", "osfmk/arm64/locore.s", "bsd/kern/kern_memorystatus.c", "bsd/vfs/kpi_vfs.c",
             "security/mac_process.c", "security/mac_vfs.c"],
            cwd=XNU, log="r73-complete-r3.patch")
        kernel_obj = OBJ / (CONFIG + "_ARM64_PLQ110_SMP")
        for component, objs in (
            ("bsd", [("bind_vfsops.o", "bind_vfsops.o"), ("bind_vnops.o", "bind_vnops.o"),
                     ("kern_memorystatus.o", "kern_memorystatus.o"), ("kpi_vfs.o", "kpi_vfs.o")]),
            ("iokit", [("IOUserClient.cpo", "IOUserClient.o")]),
            ("osfmk", [("iokit_rpc.o", "iokit_rpc.o"), ("ipc_kobject.o", "ipc_kobject.o"),
                       ("vm_dyld_pager.o", "vm_dyld_pager.o"), ("locore.o", "locore.o")]),
            ("security", [("mac_process.o", "mac_process.o"), ("mac_vfs.o", "mac_vfs.o")]),
        ):
            directory = kernel_obj / component / CONFIG
            directory.mkdir(parents=True, exist_ok=True)
            conf_env = env | {"SRCROOT": str(XNU), "OBJROOT": str(OBJ),
                              "SOURCE": str(XNU / component / "conf") + "/"}
            run([XNU / "SETUP/config/doconf", "-c", "-cpu", "arm64", "-soc", "plq110_smp",
                 "-platform", "iPhoneOS", "-d", directory, "-s", XNU / component / "conf",
                 "-m", XNU / "config", CONFIG], cwd=XNU, env=conf_env, log=component + "-config.log")
            cargs = [*common, "SRCROOT=" + str(XNU), "CURRENT_KERNEL_CONFIG=" + CONFIG,
                     "CURRENT_ARCH_CONFIG=ARM64", "CURRENT_MACHINE_CONFIG=PLQ110_SMP",
                     "SOURCE=" + str(XNU / component) + "/", "TARGET=" + str(kernel_obj / component) + "/",
                     "OBJPATH=" + str(kernel_obj), "RELATIVE_SOURCE_PATH=./" + component]
            if component == "osfmk":
                run(["make", "build_all_recurse_into_device", "build_all_recurse_into_mach",
                     "build_all_recurse_into_UserNotification", *cargs],
                    cwd=directory, env=env, log="osfmk-mig.log")
            for target_obj, out_name in objs:
                stem = out_name[:-2]
                run(["make", target_obj, *cargs], cwd=directory, env=env, log=stem + ".log")
                shutil.copy2(directory / target_obj, OUT / out_name)
                if (directory / (target_obj + ".json")).exists():
                    shutil.copy2(directory / (target_obj + ".json"), OUT / (out_name + ".json"))
                REPORT["objects"][out_name] = audit(OUT / out_name)
                run(["xcrun", "nm", "-a", OUT / out_name], log=stem + ".nm.txt")
        REPORT["status"] = "PLQ110 RELEASE R73 complete 11 objects; no kernel link"
        return
    if sys.argv[1:] == ["r73-foundation-r2"]:
        def patch_one(path, old, new, label):
            t = path.read_text()
            if t.count(old) != 1:
                raise RuntimeError(f"{label}: expected 1 match in {path.name}, got {t.count(old)}")
            path.write_text(t.replace(old, new, 1))

        # 1. bsd/miscfs/bindfs/bind_vfsops.c: keep initproc gate + allow root when ace6-debug=1
        bindfs_c = XNU / "bsd/miscfs/bindfs/bind_vfsops.c"
        patch_one(bindfs_c,
            '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n',
            '#include <pexpert/pexpert.h>\n'
            '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n'
            'extern int ace6_startup_bindfs_active;\n'
            'extern int proc_isinitproc(proc_t p);\n'
            'static bool ace6_debug_bindfs_allowed(kauth_cred_t cred) {\n'
            '\tuint32_t flag = 0;\n'
            '\treturn cred != NULL && kauth_cred_getuid(cred) == 0 &&\n'
            '\t    PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1;\n'
            '}\n',
            "bindfs hdr")
        patch_one(bindfs_c,
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT)) {\n\t\treturn EPERM;\n\t}\n',
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT) &&\n'
            '\t    !(ace6_startup_bindfs_active && proc_isinitproc(current_proc())) &&\n'
            '\t    !ace6_debug_bindfs_allowed(cred)) {\n\t\treturn EPERM;\n\t}\n',
            "bindfs check")

        def patch_in_fn(path, fn_header, anchor, insert, label):
            t = path.read_text()
            start = t.find(fn_header)
            if start < 0:
                raise RuntimeError(f"{label}: function header not found in {path.name}: {fn_header!r}")
            pos = t.find(anchor, start)
            if pos < 0:
                raise RuntimeError(f"{label}: anchor not found after {fn_header!r} in {path.name}: {anchor!r}")
            path.write_text(t[:pos] + insert + t[pos:])

        # 2. security/mac_process.c: R73 hooks gated on ARM64_BOARD_CONFIG_PLQ110_SMP + ace6-debug=1
        mp_c = XNU / "security/mac_process.c"
        patch_one(mp_c,
            '#include <sys/spawn.h>\n',
            '#include <sys/spawn.h>\n#include <sys/codesign.h>\n#include <pexpert/pexpert.h>\n',
            "mp hdr")
        mp_helpers = (
            '\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            'static bool ace6_debug_bootarg_enabled(void) {\n'
            '\tstatic int cached = -1;\n'
            '\tint val = __atomic_load_n(&cached, __ATOMIC_RELAXED);\n'
            '\tif (__improbable(val < 0)) {\n'
            '\t\tuint32_t flag = 0;\n'
            '\t\tval = (PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1) ? 1 : 0;\n'
            '\t\t__atomic_store_n(&cached, val, __ATOMIC_RELAXED);\n'
            '\t}\n'
            '\treturn val == 1;\n'
            '}\n'
            'static bool ace6_debug_is_root_cred(kauth_cred_t cred) {\n'
            '\treturn ace6_debug_bootarg_enabled() && cred != NULL && kauth_cred_getuid(cred) == 0;\n'
            '}\n'
            'static bool ace6_debug_is_dev_path(struct vnode *vp) {\n'
            '\tif (vp == NULLVP) return false;\n'
            '\tchar *path = zalloc(ZV_NAMEI);\n'
            '\tif (path == NULL) return false;\n'
            '\tint len = MAXPATHLEN;\n'
            '\tbool match = false;\n'
            '\tif (vn_getpath(vp, path, &len) == 0) {\n'
            '\t\tmatch = strncmp(path, "/private/var/jb/", 16) == 0 ||\n'
            '\t\t    strncmp(path, "/var/jb/", 8) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/tmp/", 17) == 0 ||\n'
            '\t\t    strncmp(path, "/var/tmp/", 9) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/maple/", 19) == 0 ||\n'
            '\t\t    strncmp(path, "/var/maple/", 11) == 0 ||\n'
            '\t\t    strncmp(path, "/private/var/ngpu/", 18) == 0 ||\n'
            '\t\t    strncmp(path, "/var/ngpu/", 10) == 0;\n'
            '\t}\n'
            '\tzfree(ZV_NAMEI, path);\n'
            '\treturn match;\n'
            '}\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP */\n\n'
        )
        patch_one(mp_c,
            'int\nmac_proc_check_debug(proc_ident_t tracing_ident, kauth_cred_t tracing_cred, proc_ident_t traced_ident)\n',
            mp_helpers + 'int\nmac_proc_check_debug(proc_ident_t tracing_ident, kauth_cred_t tracing_cred, proc_ident_t traced_ident)\n',
            "mp helpers")
        patch_in_fn(mp_c, 'mac_proc_check_debug(', '\tif (!enforce) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(tracing_cred)) return 0;\n#endif\n',
            "mp check_debug")
        patch_in_fn(mp_c, 'mac_proc_check_remote_thread_create(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp remote_thread")
        patch_in_fn(mp_c, 'mac_proc_check_get_task(', '\tMAC_CHECK(proc_check_get_task_with_flavor',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(cred)) return 0;\n#endif\n',
            "mp get_task")
        patch_in_fn(mp_c, 'mac_proc_check_expose_task(', '\tMAC_CHECK(proc_check_expose_task_with_flavor',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(cred)) return 0;\n#endif\n',
            "mp expose_task")
        patch_in_fn(mp_c, 'mac_proc_check_mprotect(', '\tif (!mac_proc_check_enforce(proc)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() &&\n'
            '\t    ((proc_getcsflags(proc) & CS_DEBUGGED) != 0 ||\n'
            '\t     (proc->p_lflag & P_LTRACED) != 0 ||\n'
            '\t     kauth_cred_getuid(current_cached_proc_cred(proc)) == 0)) return 0;\n'
            '#endif\n',
            "mp mprotect")
        patch_in_fn(mp_c, 'mac_proc_check_run_cs_invalid(', '\tMAC_CHECK(proc_check_run_cs_invalid',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_bootarg_enabled()) return 0;\n#endif\n',
            "mp run_cs_invalid")
        patch_in_fn(mp_c, 'mac_proc_check_signal(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp signal")
        patch_in_fn(mp_c, 'mac_proc_check_suspend_resume(', '\tif (!mac_proc_check_enforce(curp)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n#endif\n',
            "mp suspend_resume")
        patch_in_fn(mp_c, 'mac_proc_check_launch_constraints(', '\tMAC_POLICY_ITERATE({',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() && ace6_debug_is_dev_path(vp)) {\n'
            '\t\tif (reasonp != NULL) *reasonp = OS_REASON_NULL;\n'
            '\t\treturn 0;\n'
            '\t}\n'
            '#endif\n',
            "mp launch_constraints")

        # 3. security/mac_vfs.c: root mount + rescue 4K ad-hoc sigs under /private/var/{jb,tmp,maple,ngpu}/
        mv_c = XNU / "security/mac_vfs.c"
        patch_one(mv_c,
            '#include <security/mac_internal.h>\n',
            '#include <security/mac_internal.h>\n#include <pexpert/pexpert.h>\n',
            "mv hdr")
        mv_helpers = (
            '\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            'static bool ace6_vfs_debug_enabled(void) {\n'
            '\tstatic int cached = -1;\n'
            '\tint val = __atomic_load_n(&cached, __ATOMIC_RELAXED);\n'
            '\tif (__improbable(val < 0)) {\n'
            '\t\tuint32_t flag = 0;\n'
            '\t\tval = (PE_parse_boot_argn("ace6-debug", &flag, sizeof(flag)) && flag == 1) ? 1 : 0;\n'
            '\t\t__atomic_store_n(&cached, val, __ATOMIC_RELAXED);\n'
            '\t}\n'
            '\treturn val == 1;\n'
            '}\n'
            'static bool ace6_vfs_debug_mount_allowed(kauth_cred_t cred) {\n'
            '\treturn ace6_vfs_debug_enabled() && cred != NULL && kauth_cred_getuid(cred) == 0;\n'
            '}\n'
            '#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP */\n\n'
        )
        patch_one(mv_c,
            'int\nmac_vnode_check_signature(struct vnode *vp, struct cs_blob *cs_blob,\n',
            mv_helpers + 'int\nmac_vnode_check_signature(struct vnode *vp, struct cs_blob *cs_blob,\n',
            "mv helpers")
        mv_text = mv_c.read_text()
        sig_rescue = (
            '\t\t\t#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\t\t\tif (ace6_vfs_debug_enabled() &&\n'
            '\t\t\t    (strncmp(nuwa_path, "/private/var/jb/", 16) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/jb/", 8) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/tmp/", 17) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/tmp/", 9) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/maple/", 19) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/maple/", 11) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/private/var/ngpu/", 18) == 0 ||\n'
            '\t\t\t     strncmp(nuwa_path, "/var/ngpu/", 10) == 0)) {\n'
            '\t\t\t\t*cs_flags = (*cs_flags | CS_VALID | CS_SIGNED | CS_PLATFORM_BINARY) & ~CS_REQUIRE_LV;\n'
            '\t\t\t\tif (signer_type != NULL) *signer_type = 0;\n'
            '\t\t\t\terror = 0;\n'
            '\t\t\t\tzfree(ZV_NAMEI, nuwa_path);\n'
            '\t\t\t\tgoto out;\n'
            '\t\t\t}\n'
            '\t\t\t#endif\n'
        )
        idx = mv_text.index('int\nmac_vnode_check_signature(')
        out_lbl = mv_text.find('\nout:', idx)
        if 'zfree(ZV_NAMEI, nuwa_path);' in mv_text[idx:out_lbl]:
            last_zfree = mv_text.rfind('\t\t\tzfree(ZV_NAMEI, nuwa_path);\n', idx, out_lbl)
            assert last_zfree != -1, "nuwa_path zfree not found"
            mv_text = mv_text[:last_zfree] + sig_rescue + mv_text[last_zfree:]
        else:
            standalone = (
                '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
                '\tif (error != 0 && ace6_vfs_debug_enabled()) {\n'
                '\t\tchar *nuwa_path = zalloc(ZV_NAMEI);\n'
                '\t\tif (nuwa_path != NULL) {\n'
                '\t\t\tint nuwa_len = MAXPATHLEN;\n'
                '\t\t\tif (vn_getpath(vp, nuwa_path, &nuwa_len) == 0) {\n'
                + sig_rescue +
                '\t\t\t}\n'
                '\t\t\tzfree(ZV_NAMEI, nuwa_path);\n'
                '\t\t}\n'
                '\t}\n'
                '#endif\n'
            )
            mv_text = mv_text[:out_lbl + 1] + standalone + mv_text[out_lbl + 1:]
        mv_c.write_text(mv_text)
        patch_in_fn(mv_c, 'mac_mount_check_mount(', '\tif (!mac_cred_check_enforce(cred)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n#endif\n',
            "mv check_mount")
        patch_in_fn(mv_c, 'mac_mount_check_mount_late(', '\tif (!mac_cred_check_enforce(cred)) {',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n#endif\n',
            "mv check_mount_late")

        # 4. bsd/kern/kern_exec.c: WebKit ExtensionKit union-root launch constraint fix
        ke_c = XNU / "bsd/kern/kern_exec.c"
        ke_helper = r"""
#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)
extern int ace6_verified_systemos_device(dev_t *, char *, size_t);
static bool ace6_ext_launch_mismatch(os_reason_t reason) {
	static const char marker[] = "c[1]p[1]m[1]e[4]";
	if (reason == OS_REASON_NULL || reason->osr_namespace != OS_REASON_CODESIGNING ||
	    reason->osr_code != CODESIGNING_EXIT_REASON_LAUNCH_CONSTRAINT_VIOLATION ||
	    !reason->osr_kcd_buf || !reason->osr_bufsize) {
		return false;
	}
	kcdata_iter_t it = kcdata_iter(reason->osr_kcd_buf, reason->osr_bufsize);
	if (!kcdata_iter_valid(it) || kcdata_iter_type(it) != KCDATA_BUFFER_BEGIN_OS_REASON) return false;
	it = kcdata_iter_find_type(it, EXIT_REASON_USER_DESC);
	if (!kcdata_iter_valid(it)) return false;
	const char *desc = kcdata_iter_payload(it);
	size_t size = kcdata_iter_size(it);
	for (size_t i = 0; i + sizeof(marker) - 1 <= size; i++) {
		if (!memcmp(desc + i, marker, sizeof(marker) - 1)) return true;
	}
	return false;
}
static int ace6_ext_launch_check(proc_t p, struct image_params *imgp, os_reason_t *reason) {
	static const char prefix[] = "/System/Library/ExtensionKit/Extensions/";
	*reason = OS_REASON_NULL;
	int error = mac_proc_check_launch_constraints(p, imgp, reason);
	if (!error || !ace6_ext_launch_mismatch(*reason)) return error;
	bool valid = (imgp->ip_csflags & CS_VALID) == CS_VALID;
	bool vreg = imgp->ip_vp != NULLVP && vnode_vtype(imgp->ip_vp) == VREG;
	bool same_mnt = vreg && rootvnode && vnode_mount(imgp->ip_vp) == vnode_mount(rootvnode);
	struct cs_blob *blob = vreg ? csvnode_get_blob(imgp->ip_vp, imgp->ip_arch_offset) : NULL;
	bool plat = blob != NULL && csblob_get_platform_binary(blob);
	char path[MAXPATHLEN] = {0}, device[64] = {0};
	int len = sizeof(path);
	dev_t systemos = NODEV, mdev = NODEV;
	int path_err = vreg ? vn_getpath(imgp->ip_vp, path, &len) : EINVAL;
	bool prefix_ok = !path_err && !strncmp(path, prefix, sizeof(prefix) - 1) && path[sizeof(prefix) - 1];
	bool src_ok = ace6_verified_systemos_device(&systemos, device, sizeof(device));
	if (same_mnt) {
		vnode_t devvp = vfs_devvp(vnode_mount(imgp->ip_vp));
		if (devvp) { mdev = vnode_specrdev(devvp); vnode_put(devvp); }
	}
	if (!valid || !vreg || !same_mnt || !plat || !prefix_ok || !src_ok || mdev != systemos) {
		return error;
	}
	os_reason_free(*reason);
	*reason = OS_REASON_NULL;
	return 0;
}
#define mac_proc_check_launch_constraints ace6_ext_launch_check
#endif /* ARM64_BOARD_CONFIG_PLQ110_SMP */
"""
        patch_one(ke_c,
            'static int\nprocess_signature(proc_t p, struct image_params *imgp)\n',
            ke_helper + 'static int\nprocess_signature(proc_t p, struct image_params *imgp)\n',
            "ke start")
        patch_one(ke_c,
            'return error;\n}\n\n/*\n * Typically as soon as we start executing this process,',
            'return error;\n}\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n#undef mac_proc_check_launch_constraints\n#endif\n\n/*\n * Typically as soon as we start executing this process,',
            "ke end")

        run(["git", "diff", "--", "bsd/miscfs/bindfs/bind_vfsops.c", "security/mac_process.c",
             "security/mac_vfs.c", "bsd/kern/kern_exec.c"],
            cwd=XNU, log="r73-foundation-r2.patch")
        kernel_obj = OBJ / (CONFIG + "_ARM64_PLQ110_SMP")
        for component, objs in (
            ("bsd", [("bind_vfsops.o", "bind_vfsops.o"), ("kern_exec.o", "kern_exec.plq110.o")]),
            ("security", [("mac_process.o", "mac_process.o"), ("mac_vfs.o", "mac_vfs.o")]),
        ):
            directory = kernel_obj / component / CONFIG
            directory.mkdir(parents=True, exist_ok=True)
            conf_env = env | {"SRCROOT": str(XNU), "OBJROOT": str(OBJ),
                              "SOURCE": str(XNU / component / "conf") + "/"}
            run([XNU / "SETUP/config/doconf", "-c", "-cpu", "arm64", "-soc", "plq110_smp",
                 "-platform", "iPhoneOS", "-d", directory, "-s", XNU / component / "conf",
                 "-m", XNU / "config", CONFIG], cwd=XNU, env=conf_env, log=component + "-config.log")
            cargs = [*common, "SRCROOT=" + str(XNU), "CURRENT_KERNEL_CONFIG=" + CONFIG,
                     "CURRENT_ARCH_CONFIG=ARM64", "CURRENT_MACHINE_CONFIG=PLQ110_SMP",
                     "SOURCE=" + str(XNU / component) + "/", "TARGET=" + str(kernel_obj / component) + "/",
                     "OBJPATH=" + str(kernel_obj), "RELATIVE_SOURCE_PATH=" + component + "/"]
            for target_obj, out_name in objs:
                stem = out_name[:-2]
                run(["make", target_obj, *cargs], cwd=directory, env=env, log=stem + ".log")
                shutil.copy2(directory / target_obj, OUT / out_name)
                if (directory / (target_obj + ".json")).exists():
                    shutil.copy2(directory / (target_obj + ".json"), OUT / (out_name + ".json"))
                REPORT["objects"][out_name] = audit(OUT / out_name)
                run(["xcrun", "nm", "-a", OUT / out_name], log=stem + ".nm.txt")
                run(["xcrun", "otool", "-tvV", OUT / out_name], log=stem + ".disasm.txt")
        REPORT["status"] = "PLQ110 RELEASE R73 foundation objects (mac_process, mac_vfs, bind_vfsops, kern_exec.plq110); no kernel link"
        return
    if sys.argv[1:] == ["bindfs-tc-r2"]:
        # Patch 1: allow pre-launchd initproc bindfs mount during ace6_startup_bindfs_active == 1.
        bindfs_c = XNU / "bsd/miscfs/bindfs/bind_vfsops.c"
        btext = bindfs_c.read_text()
        b_old_hdr = '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n'
        b_new_hdr = (
            '#define BINDFS_ENTITLEMENT "com.apple.private.bindfs-allow"\n'
            'extern int ace6_startup_bindfs_active;\n'
            'extern int proc_isinitproc(proc_t p);\n'
        )
        assert btext.count(b_old_hdr) == 1
        btext = btext.replace(b_old_hdr, b_new_hdr, 1)
        b_old_chk = (
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT)) {\n'
            '\t\treturn EPERM;\n'
            '\t}\n'
        )
        b_new_chk = (
            '\tif (!IOCurrentTaskHasEntitlement(BINDFS_ENTITLEMENT) &&\n'
            '\t    !(ace6_startup_bindfs_active && proc_isinitproc(current_proc()))) {\n'
            '\t\treturn EPERM;\n'
            '\t}\n'
        )
        assert btext.count(b_old_chk) == 1
        btext = btext.replace(b_old_chk, b_new_chk, 1)
        bindfs_c.write_text(btext)

        # Patch 2: enable engineering trust cache module loading (module index >= 2) alongside
        # CONFIG_SECOND_STATIC_TRUST_CACHE, keeping modules 0 and 1 intact.
        tc_c = XNU / "bsd/kern/kern_trustcache.c"
        ttext = tc_c.read_text()
        t_old = (
            "#if TRUST_CACHE_INCLUDE_INTERNAL_CODE\n"
            "\tallow_engineering_caches = true;\n"
            "#endif\n"
        )
        t_new = (
            "#if TRUST_CACHE_INCLUDE_INTERNAL_CODE\n"
            "\tallow_engineering_caches = true;\n"
            "#endif\n"
            "\tallow_engineering_caches = true;\n"
        )
        assert ttext.count(t_old) == 1
        ttext = ttext.replace(t_old, t_new, 1)
        tc_c.write_text(ttext)

        run(["git", "diff", "--", "bsd/miscfs/bindfs/bind_vfsops.c", "bsd/kern/kern_trustcache.c"],
            cwd=XNU, log="bindfs-tc-r2.patch")
        kernel_obj = OBJ / (CONFIG + "_ARM64_PLQ110_SMP")
        directory = kernel_obj / "bsd" / CONFIG
        directory.mkdir(parents=True, exist_ok=True)
        conf_env = env | {"SRCROOT": str(XNU), "OBJROOT": str(OBJ),
                          "SOURCE": str(XNU / "bsd/conf") + "/"}
        run([XNU / "SETUP/config/doconf", "-c", "-cpu", "arm64", "-soc", "plq110_smp",
             "-platform", "iPhoneOS", "-d", directory, "-s", XNU / "bsd/conf",
             "-m", XNU / "config", CONFIG], cwd=XNU, env=conf_env, log="bsd-config.log")
        args = [*common, "SRCROOT=" + str(XNU), "CURRENT_KERNEL_CONFIG=" + CONFIG,
                "CURRENT_ARCH_CONFIG=ARM64", "CURRENT_MACHINE_CONFIG=PLQ110_SMP",
                "SOURCE=" + str(XNU / "bsd") + "/", "TARGET=" + str(kernel_obj / "bsd") + "/",
                "OBJPATH=" + str(kernel_obj), "RELATIVE_SOURCE_PATH=bsd/"]
        for obj in ("kern_trustcache.o", "bind_vfsops.o"):
            stem = obj[:-2]
            run(["make", obj, *args], cwd=directory, env=env, log=stem + ".log")
            for name in (obj, obj + ".json"):
                if (directory / name).exists():
                    shutil.copy2(directory / name, OUT / name)
            REPORT["objects"][obj] = audit(OUT / obj)
            run(["xcrun", "nm", "-a", OUT / obj], log=stem + ".nm.txt")
            run(["xcrun", "otool", "-tvV", OUT / obj], log=stem + ".disasm.txt")
        REPORT["status"] = "PLQ110 RELEASE bind_vfsops.o + kern_trustcache.o (allow_engineering_caches=true); no kernel link"
        return
    # Use libdispatch's real kernel logging target, with the exported XNU SDK.
    firehose_config = DEPS / "libdispatch/xcodeconfig/libfirehose_kernel.xcconfig"
    text = firehose_config.read_text().replace(
        "$(SDKROOT)/System/Library/Frameworks/Kernel.framework",
        "$(FAKEROOT_DIR)/System/Library/Frameworks/Kernel.framework").replace(
        "$(SDKROOT)/usr/local/include", "$(FAKEROOT_DIR)/usr/local/include")
    text = "\n".join(line + (" $(FAKEROOT_DIR)/usr/include $(FAKEROOT_DIR)/usr/local/include"
        " $(SDKROOT)/usr/include $(PROJECT_DIR)/../xnu/EXTERNAL_HEADERS"
        if line.startswith("HEADER_SEARCH_PATHS =") else "") for line in text.splitlines()) + "\n"
    firehose_config.write_text(text)
    run(["xcodebuild", "install", "-project", DEPS / "libdispatch/libdispatch.xcodeproj",
         "-target", "libfirehose_kernel", "-configuration", "Release", "-sdk", "iphoneos",
         "-jobs", "3", "ARCHS=" + ARCH, "VALID_ARCHS=" + ARCH, "ONLY_ACTIVE_ARCH=NO",
         "PRODUCT_NAME=firehose_kernel",
         "IPHONEOS_DEPLOYMENT_TARGET=18.0", "CODE_SIGNING_ALLOWED=NO",
         "GCC_TREAT_WARNINGS_AS_ERRORS=NO", "OBJROOT=" + str(BUILD / "firehose/obj"),
         "SYMROOT=" + str(BUILD / "firehose/sym"), "DSTROOT=" + str(SDK),
         "FAKEROOT_DIR=" + str(SDK)], cwd=DEPS / "libdispatch", log="firehose.log")
    firehose = SDK / "usr/local/lib/kernel/libfirehose_kernel.a"
    assert firehose.is_file(), firehose
    shutil.copy2(firehose, OUT)

    kernel_obj = OBJ / (CONFIG + "_ARM64_PLQ110_SMP")
    component_args = {}
    for component in ("iokit", "osfmk", "pexpert"):
        target = kernel_obj / component
        directory = target / CONFIG
        directory.mkdir(parents=True, exist_ok=True)
        conf_env = env | {"SRCROOT": str(XNU), "OBJROOT": str(OBJ),
                          "SOURCE": str(XNU / component / "conf") + "/"}
        run([XNU / "SETUP/config/doconf", "-c", "-cpu", "arm64", "-soc", "plq110_smp",
             "-platform", "iPhoneOS", "-d", directory, "-s", XNU / component / "conf",
             "-m", XNU / "config", CONFIG], cwd=XNU, env=conf_env, log=component + "-config.log")
        component_args[component] = [*common, "SRCROOT=" + str(XNU),
            "CURRENT_KERNEL_CONFIG=" + CONFIG, "CURRENT_ARCH_CONFIG=ARM64",
            "CURRENT_MACHINE_CONFIG=PLQ110_SMP", "SOURCE=" + str(XNU / component) + "/",
            "TARGET=" + str(target) + "/", "OBJPATH=" + str(kernel_obj),
            "RELATIVE_SOURCE_PATH=" + component + "/"]

    directory = kernel_obj / "iokit" / CONFIG
    run(["make", "IOPlatformExpert.cpo", *component_args["iokit"]], cwd=directory,
        env=env, log="IOPlatformExpert.log")
    shutil.copy2(directory / "IOPlatformExpert.cpo", OUT / "IOPlatformExpert.o")
    REPORT["objects"]["IOPlatformExpert.o"] = audit(OUT / "IOPlatformExpert.o")
    record = json.loads((directory / "IOPlatformExpert.cpo.json").read_text().strip().rstrip(","))
    for component in ("ArmCpu", "ArmDTPlatform"):
        source, output = DEPS / component / (component + ".cpp"), OUT / (component + ".o")
        arguments, command, index = record["arguments"], [], 0
        while index < len(arguments):
            value = arguments[index]
            if value in ("-o", "-MF", "-MJ"):
                if value == "-o":
                    command += ["-o", str(output)]
                index += 2
                continue
            if value == "-Xclang" and arguments[index + 1].startswith("-W"):
                index += 2
                continue
            if value == record["file"]:
                command.append(str(source))
            elif not value.startswith("-W") and value not in ("-MD", "-MP"):
                command.append(value)
            index += 1
        command += ["-I", str(XNU / "osfmk"), "-Wall", "-Wextra", "-Werror",
                    "-Wno-unused-parameter", "-Wno-c99-designator", "-Wno-reorder-init-list",
                    "-Wno-deprecated-enum-enum-conversion"]
        (OUT / (component + "-command.json")).write_text(json.dumps(command, indent=2) + "\n")
        run(command, cwd=record["directory"], env=env, log=component + ".log")
        REPORT["objects"][output.name] = audit(output)
        archive = OUT / ("lib" + component + ".a")
        run(["xcrun", "ar", "rcs", archive, output])
        REPORT["archives"][archive.name] = {"kind": "static archive", "members": [output.name],
            "bytes": archive.stat().st_size, "sha256": hashlib.sha256(archive.read_bytes()).hexdigest()}

    for component, name in (("pexpert", "pe_init.o"), ("osfmk", "arm_init.o"), ("osfmk", "start.o")):
        directory = kernel_obj / component / CONFIG
        run(["make", name, *component_args[component]], cwd=directory, env=env, log=name + ".log")
        shutil.copy2(directory / name, OUT / name)
        REPORT["objects"][name] = audit(OUT / name)
    osfmk = kernel_obj / "osfmk" / CONFIG
    shutil.copy2(osfmk / "assym.s", OUT)
    run(["make", "prng_random.o", *component_args["osfmk"]],
        cwd=osfmk, env=env, log="prng_random.o.log")
    pthread = BUILD / "pthread"
    run([sys.executable, ROOT / "build-pthread.py", "--source", DEPS / "libpthread",
         "--compat-patch", DEPS / "UniXNU/patches/libpthread/explicit-kernel-address.patch",
         "--recipe", osfmk / "prng_random.o.json",
         "--sdk", SDK, "--out", pthread, "--arch", ARCH, "--config", CONFIG], log="pthread.log")
    pthread_archive = pthread / "libpthread_kernel.a"
    shutil.copy2(pthread_archive, OUT)
    shutil.copytree(pthread, OUT / "pthread", ignore=shutil.ignore_patterns("source"))
    REPORT["archives"][pthread_archive.name] = {"kind": "static archive",
        "members": ["kern_init.o", "kern_support.o", "kern_synch.o", "source_pthread_bootstrap.o"],
        "bytes": pthread_archive.stat().st_size,
        "sha256": hashlib.sha256(pthread_archive.read_bytes()).hexdigest()}

    members = [OUT / name for name in REPORT["objects"]]
    partial = OUT / "plq110-cpu0-platform.partial.o"
    run(["xcrun", "ld", "-r", "-arch", ARCH, "-platform_version", "ios", "18.0", "18.5",
         "-o", partial, *members], log="partial-link.log")
    REPORT["partial_link"] = audit(partial) | {"purpose": "relocatable partial link; unresolved symbols retained",
                                               "members": [path.name for path in members]}
    REPORT["status"] = "CPU0 objects including start.o and relocatable platform link built"
    REPORT["full_kernel"] = "not linked; official make all log is full-kernel.log"
    link_archives = "LD_KERNEL_ARCHIVES=-L" + str(firehose.parent) + " -lfirehose_kernel"
    link_archives += " -Wl,-force_load," + str(OUT / "libArmCpu.a")
    link_archives += " -Wl,-force_load," + str(OUT / "libArmDTPlatform.a")
    link_archives += " -Wl,-force_load," + str(pthread_archive)
    if ARCH == "arm64e":
        # XnuPrelink fills this field after relocating the kernel's __text.
        # The retained provider has its own independent integrity record.
        field = BUILD / "kernel-hmac.bin"
        field.write_bytes(bytes(32))
        link_archives += " -Wl,-sectcreate,__TEXT,__fips_hmacs," + str(field)
    result = run(["make", "-k", "all", *common, link_archives],
                 cwd=XNU, env=env, log="full-kernel.log", required=False)
    REPORT["make_returncode"] = result.returncode
    pattern = f"mach.{CONFIG.lower()}.plq110_smp*"
    kernels = sorted(path for path in kernel_obj.glob(pattern) if path.is_file())
    REPORT["kernel_candidates"] = []
    for path in kernels:
        data = path.read_bytes()
        if len(data) < 32 or struct.unpack_from("<I", data)[0] != 0xFEEDFACF:
            continue
        _, cpu, subtype, kind = struct.unpack_from("<4I", data)
        if kind != 2:
            continue
        output = OUT / path.name
        shutil.copy2(path, output)
        assert (cpu, subtype & 0xFF) == (0x100000C, 2 if ARCH == "arm64e" else 0), path
        commands, offset, entry = [], 32, None
        for _ in range(struct.unpack_from("<I", data, 16)[0]):
            command, size = struct.unpack_from("<II", data, offset)
            commands.append(command)
            if command == 0x5:
                flavor, count = struct.unpack_from("<II", data, offset + 8)
                assert (flavor, count) == (6, 68), (path, flavor, count)
                entry = struct.unpack_from("<Q", data, offset + 16 + 32 * 8)[0]
            offset += size
        if ARCH == "arm64e":
            assert 0x80000034 in commands and 0x1e in commands, "fileset requires chained fixups and split seg info"
        else:
            assert 0x80000034 not in commands, "standalone XNU does not process LC_DYLD_CHAINED_FIXUPS"
        assert 0xE not in commands, "standalone kernel must not depend on LC_LOAD_DYLINKER"
        assert entry, "standalone kernel must have an ARM64 thread entry"
        undefined = run(["xcrun", "nm", "-u", output], log=output.name + ".undefined.txt").stdout
        assert not undefined.strip(), (path, undefined)
        REPORT["kernel_candidates"].append({"name": output.name, "kind": "MH_EXECUTE",
            "architecture": ARCH, "entry": hex(entry), "undefined_symbols": 0,
            "bytes": len(data), "sha256": hashlib.sha256(data).hexdigest(),
            "load_commands": commands, "use": "fileset input" if ARCH == "arm64e" else "standalone"})
        run(["xcrun", "otool", "-l", output], log=output.name + ".load-commands.txt")
    assert REPORT["kernel_candidates"], f"make all produced no MH_EXECUTE {pattern}"
    REPORT["full_kernel"] = "linked by official make all target"
    REPORT["status"] = ("arm64e prelink input; requires local boot collection" if ARCH == "arm64e"
                        else "complete CPU0 XNU executable linked; hardware not tested")
    if result.returncode:
        REPORT["status"] += "; make all post-link steps failed"
        raise subprocess.CalledProcessError(result.returncode, result.args)
    if ARCH == "arm64e":
        (OUT / "report.json").write_text(json.dumps(REPORT, indent=2) + "\n")
        run([sys.executable, ROOT / "smp-next/export_relink.py", "--root", ROOT,
             "--sdk", iphone_sdk, "--out", OUT / "smp-native-relink.tar.gz"], log="native-relink.log")
        REPORT["native_relink"] = json.loads((OUT / "smp-native-relink.json").read_text())


try:
    build()
finally:
    (OUT / "report.json").write_text(json.dumps(REPORT, indent=2) + "\n")
