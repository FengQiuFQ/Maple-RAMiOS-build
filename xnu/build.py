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
    if sys.argv[1:] in (["tc-second-static"], ["bindfs-tc-r2"], ["r73-foundation-r2"]):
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
        patch_one(mp_c,
            '\tenforce = mac_proc_check_enforce(tracingp);\n\tproc_rele(tracingp);\n',
            '\tenforce = mac_proc_check_enforce(tracingp);\n\tproc_rele(tracingp);\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(tracing_cred)) return 0;\n'
            '#endif\n',
            "mp check_debug")
        patch_one(mp_c,
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_remote_thread_create',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n'
            '#endif\n'
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_remote_thread_create',
            "mp remote_thread")
        patch_one(mp_c,
            '\tassert(flavor <= TASK_FLAVOR_NAME);\n\n\tMAC_CHECK(proc_check_get_task_with_flavor',
            '\tassert(flavor <= TASK_FLAVOR_NAME);\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(cred)) return 0;\n'
            '#endif\n\n\tMAC_CHECK(proc_check_get_task_with_flavor',
            "mp get_task")
        patch_one(mp_c,
            '\tassert(flavor <= TASK_FLAVOR_NAME);\n\n\tMAC_CHECK(proc_check_expose_task_with_flavor',
            '\tassert(flavor <= TASK_FLAVOR_NAME);\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(cred)) return 0;\n'
            '#endif\n\n\tMAC_CHECK(proc_check_expose_task_with_flavor',
            "mp expose_task")
        patch_one(mp_c,
            '\tif (!mac_proc_check_enforce(proc)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_mprotect',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() &&\n'
            '\t    ((proc_getcsflags(proc) & CS_DEBUGGED) != 0 ||\n'
            '\t     (proc->p_lflag & P_LTRACED) != 0 ||\n'
            '\t     kauth_cred_getuid(current_cached_proc_cred(proc)) == 0)) return 0;\n'
            '#endif\n'
            '\tif (!mac_proc_check_enforce(proc)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_mprotect',
            "mp mprotect")
        patch_one(mp_c,
            '\tMAC_CHECK(proc_check_run_cs_invalid, proc);',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled()) return 0;\n'
            '#endif\n'
            '\tMAC_CHECK(proc_check_run_cs_invalid, proc);',
            "mp run_cs_invalid")
        patch_one(mp_c,
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_signal',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n'
            '#endif\n'
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_signal',
            "mp signal")
        patch_one(mp_c,
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_suspend_resume',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_is_root_cred(current_cached_proc_cred(curp))) return 0;\n'
            '#endif\n'
            '\tif (!mac_proc_check_enforce(curp)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(proc_check_suspend_resume',
            "mp suspend_resume")
        patch_one(mp_c,
            '\tMAC_POLICY_ITERATE({\n\t\tmpo_proc_check_launch_constraints_t *hook',
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_debug_bootarg_enabled() && ace6_debug_is_dev_path(vp)) {\n'
            '\t\tif (reasonp != NULL) *reasonp = OS_REASON_NULL;\n'
            '\t\treturn 0;\n'
            '\t}\n'
            '#endif\n'
            '\tMAC_POLICY_ITERATE({\n\t\tmpo_proc_check_launch_constraints_t *hook',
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
        if 'zfree(ZV_NAMEI, nuwa_path);' in mv_text:
            # Place right before the final zfree(ZV_NAMEI, nuwa_path) in mac_vnode_check_signature
            idx = mv_text.index('int\nmac_vnode_check_signature(')
            end = mv_text.index('\n\tout:', idx)
            last_zfree = mv_text.rfind('\t\t\tzfree(ZV_NAMEI, nuwa_path);\n', idx, end)
            assert last_zfree != -1, "nuwa_path zfree not found"
            mv_text = mv_text[:last_zfree] + sig_rescue + mv_text[last_zfree:]
            mv_c.write_text(mv_text)
        else:
            # Insert standalone check right before out:
            idx = mv_text.index('int\nmac_vnode_check_signature(')
            end = mv_text.index('\n\tif (error == 0)', idx) if '\n\tif (error == 0)' in mv_text[idx:idx+4000] else mv_text.index('\n\tMAC_CHECK(vnode_check_signature', idx)
            standalone = (
                '\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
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
            mv_text = mv_text[:end] + standalone + mv_text[end:]
            mv_c.write_text(mv_text)
        patch_one(mv_c,
            '\tcred = vfs_context_ucred(ctx);\n\tif (!mac_cred_check_enforce(cred)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(mount_check_mount,',
            '\tcred = vfs_context_ucred(ctx);\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n'
            '#endif\n'
            '\tif (!mac_cred_check_enforce(cred)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(mount_check_mount,',
            "mv check_mount")
        patch_one(mv_c,
            '\tcred = vfs_context_ucred(ctx);\n\tif (!mac_cred_check_enforce(cred)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(mount_check_mount_late,',
            '\tcred = vfs_context_ucred(ctx);\n'
            '#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n'
            '\tif (ace6_vfs_debug_mount_allowed(cred)) return 0;\n'
            '#endif\n'
            '\tif (!mac_cred_check_enforce(cred)) {\n\t\treturn 0;\n\t}\n\n\tMAC_CHECK(mount_check_mount_late,',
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
