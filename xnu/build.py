#!/usr/bin/env python3
"""Build the isolated PLQ110 SMP XNU target from pinned public sources on macOS."""
import hashlib
import json
import os
from pathlib import Path
import re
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


def board_bsd_object(kernel, source, variant, callback=None, suffix="", component="bsd"):
    """Replay the captured Apple compiler invocation for one board-specific object."""
    rec = json.loads((kernel / component / CONFIG / (source.stem + ".o.json")).read_text().strip().rstrip(","))
    assert source.samefile(rec["file"])
    obj = OUT / (source.stem + ".plq110" + suffix + ".o")
    command = rec["arguments"]
    command[command.index(rec["file"])] = str(variant)
    command[command.index("-o") + 1] = str(obj)
    command += ["-iquote", str(source.parent)]
    assert "ARM64_BOARD_CONFIG_PLQ110_SMP" in command
    original = kernel / component / CONFIG / (source.stem + ".o")
    REPORT.setdefault("board_originals", {})[original.name] = audit(original)
    run(command, cwd=rec["directory"], log=obj.with_suffix(".log").name)
    undefined = run(["xcrun", "nm", "-uj", obj]).stdout.splitlines()
    if callback:
        assert undefined.count("_" + callback) == 1
    REPORT["objects"][obj.name] = audit(obj)


def board_bsd_objects(xnu, kernel):
    source = xnu / "bsd/kern/bsd_init.c"
    variant = BUILD / "bsd_init.c"
    shutil.copyfile(source, variant)
    decl = "extern void bsd_bufferinit(void);"
    replace(variant, decl, decl + "\nextern void plq110_bsd_start(void);")
    replace(variant, "\tbsd_bufferinit();\n", "\tbsd_bufferinit();\n\tplq110_bsd_start();\n")
    board_bsd_object(kernel, source, variant, "plq110_bsd_start")

    trust = BUILD / "bsd_init.trust.c"
    shutil.copyfile(variant, trust)
    replace(trust, "extern void plq110_bsd_start(void);",
            "extern void plq110_bsd_start(void);\n"
            "extern int ace6_verified_boot_root(vnode_t, dev_t);")
    replace(trust, "\tvnode_t init_rootvnode = NULLVP;\n",
            "\tvnode_t init_rootvnode = NULLVP;\n\tdev_t ace6_selected = NODEV;\n")
    replace(trust, "\t\tbsd_init_kprintf(\"calling setconf\\n\");\n\t\tsetconf();\n",
            "\t\tbsd_init_kprintf(\"calling setconf\\n\");\n\t\tsetconf();\n"
            "\t\tace6_selected = rootdev;\n")
    replace(trust,
            "\t\t\tint autherr = VNOP_IOCTL(rootvnode, FSIOC_KERNEL_ROOTAUTH, NULL, 0, vfs_context_kernel());\n"
            "\t\t\tif (autherr) {\n"
            "\t\t\t\tpanic(\"rootvp not authenticated after mounting\");\n"
            "\t\t\t}\n",
            "\t\t\tint autherr = VNOP_IOCTL(rootvnode, FSIOC_KERNEL_ROOTAUTH, NULL, 0, vfs_context_kernel());\n"
            "\t\t\tint binding = ace6_verified_boot_root(rootvnode, ace6_selected);\n"
            "\t\t\tprintf(\"ACE6 root selected=%x mounted=%x APFS auth=%d VerifiedRoot=%d\\n\",\n"
            "\t\t\t    (unsigned)ace6_selected, (unsigned)rootdev, autherr, binding);\n"
            "\t\t\tif (binding || (autherr && autherr != EAUTH && autherr != EACCES &&\n"
            "\t\t\t    autherr != EPERM && autherr != ENOTSUP && autherr != ENOENT)) {\n"
            "\t\t\t\tpanic(\"ACE6 root rejected: binding=%d APFS=%d\", binding, autherr);\n"
            "\t\t\t}\n")
    board_bsd_object(kernel, source, trust, "ace6_verified_boot_root", suffix=".trust")

    board_launch_events(xnu, kernel)


def board_launch_exec(xnu, kernel):
    # Only the full volume target links this variant. Normal root authentication
    # has already run in bsd_init; use the initial process's existing scratch page.
    source = xnu / "bsd/kern/kern_exec.c"
    variant = BUILD / source.name
    shutil.copyfile(source, variant)
    alloc = ("mach_vm_allocate_kernel(map, &scratch_addr, map_page_size,\n"
             "\t    VM_MAP_KERNEL_FLAGS_ANYWHERE());\n")
    replace(variant, "\t(void) " + alloc,
            "\textern int ace6_mount_startup_volumes(proc_t, user_addr_t, size_t);\n"
            "\tkern_return_t kr = " + alloc +
            "\tif (kr != KERN_SUCCESS) {\n"
            "\t\tpanic(\"init scratch allocation: %d\", kr);\n\t}\n"
            "\terror = ace6_mount_startup_volumes(p, scratch_addr, map_page_size);\n"
            "\tif (error) {\n\t\tpanic(\"startup volume mount: %d\", error);\n\t}\n")
    replace(variant, "static int\nload_init_program_at_path(",
            "extern void ace6_boot_exec(int);\n\nstatic int\nload_init_program_at_path(")
    replace(variant, "\treturn execve(p, &init_exec_args, retval);",
            "\terror = execve(p, &init_exec_args, retval);\n"
            "\tace6_boot_exec(error);\n"
            '\tprintf("ACE6 PID1: exec path=%s rc=%d\\n", path, error);\n'
            "\treturn error;")
    board_bsd_object(kernel, source, variant, "ace6_mount_startup_volumes")


def board_launch_events(xnu, kernel):
    """Record only the initial program and its shared-cache mapping result."""
    board_launch_exec(xnu, kernel)
    source = xnu / "bsd/vm/vm_unix.c"
    variant = BUILD / source.name
    shutil.copyfile(source, variant)
    replace(variant, "int\nshared_region_map_and_slide_2_np(",
            "extern void ace6_boot_cache(unsigned, unsigned, int);\n\n"
            "int\nshared_region_map_and_slide_2_np(")
    replace(variant, "\tfiles_count = uap->files_count;\n\tmappings_count = uap->mappings_count;\n",
            "\tfiles_count = uap->files_count;\n\tmappings_count = uap->mappings_count;\n"
            "\tif (proc_isinitproc(p)) {\n"
            '\t\tprintf("ACE6 PID1 cache-map enter files=%u mappings=%u\\n", files_count, mappings_count);\n'
            "\t}\n")
    end = "\tkr = _shared_region_map_and_slide(p, files_count, shared_files, mappings_count, mappings);\ndone:\n"
    replace(variant, end, end +
            "\tif (proc_isinitproc(p)) {\n"
            "\t\tace6_boot_cache(files_count, mappings_count, (int)kr);\n"
            '\t\tprintf("ACE6 PID1: cache-map files=%u mappings=%u rc=%d\\n", '
            "files_count, mappings_count, (int)kr);\n\t}\n")
    board_bsd_object(kernel, source, variant, "ace6_boot_cache")


def board_pid1_probe(xnu, kernel):
    source = xnu / "bsd/kern/kern_sig.c"
    variant = BUILD / "kern_sig.pid1.c"
    shutil.copyfile(source, variant)
    replace(variant, "\t\tbsdinit_task();\n",
            "\t\tbsdinit_task();\n"
            '\t\tprintf("ACE6 PID1 AST returned after exec\\n");\n')
    board_bsd_object(kernel, source, variant, suffix=".pid1")

    source = xnu / "bsd/dev/arm/systemcalls.c"
    variant = BUILD / "systemcalls.pid1.c"
    shutil.copyfile(source, variant)
    replace(variant, "extern void\nunix_syscall(",
            "extern void ace6_usb_candidate_report(void);\n\nextern void\nunix_syscall(")
    replace(variant, "\tpid = proc_pid(proc);\n",
            "\tpid = proc_pid(proc);\n"
            "\tstatic unsigned ace6_pid1_calls;\n"
            "\tunsigned ace6_pid1_sample = pid == 1 ?\n"
            "\t    __atomic_add_fetch(&ace6_pid1_calls, 1u, __ATOMIC_RELAXED) : 0;\n"
            "\tif (ace6_pid1_sample && ace6_pid1_sample <= 12) {\n"
            '\t\tprintf("ACE6 PID1 syscall enter n=%u code=%u\\n", ace6_pid1_sample, code);\n'
            "\t\tif (code == 427) ace6_usb_candidate_report();\n"
            "\t}\n")
    replace(variant, "#if CONFIG_MACF\nskip_syscall:\n#endif /* CONFIG_MACF */\n\n\tunix_syscall_kprintf(",
            "#if CONFIG_MACF\nskip_syscall:\n#endif /* CONFIG_MACF */\n\n"
            "\tif (ace6_pid1_sample && ace6_pid1_sample <= 12) {\n"
            '\t\tprintf("ACE6 PID1 syscall return n=%u code=%u error=%d\\n",\n'
            "\t\t    ace6_pid1_sample, code, error);\n"
            "\t}\n"
            "\tunix_syscall_kprintf(")
    board_bsd_object(kernel, source, variant, suffix=".pid1")
    shutil.copy2(variant, OUT / variant.name)

    late = BUILD / "systemcalls.pid1.late-fb.c"
    shutil.copyfile(variant, late)
    replace(late, "extern void ace6_usb_candidate_report(void);\n",
            """#include <console/video_console.h>
extern struct vc_info vinfo;

static inline __attribute__((always_inline)) void
ace6_pid1_late_fb(unsigned short code, unsigned int phase, int error)
{
	unsigned int group;
	switch (code) {
	case SYS_shared_region_check_np: group = 0; break;
	case SYS_shared_region_map_and_slide_2_np: group = 1; break;
	case SYS_fsgetpath: group = 2; break;
	default: return;
	}
	uint32_t colour = phase == 2 ? (error ? 0xffff0000u : 0xff00ff00u) : 0xffffffffu;
	for (unsigned int y = 0; y < 16; y++) {
		volatile uint32_t *row = (volatile uint32_t *)(vinfo.v_baseaddr +
		    (vinfo.v_height - 224 + y) * vinfo.v_rowbytes +
		    (32 + 96 * group + 20 * phase) * (vinfo.v_depth >> 3));
		for (unsigned int x = 0; x < 16; x++) {
			row[x] = x == 0 || x == 15 || y == 0 || y == 15 ? 0xffffffffu : colour;
		}
	}
	__asm__ volatile("dsb sy" ::: "memory");
}

extern void ace6_usb_candidate_report(void);
""")
    replace(late, "\tpid = proc_pid(proc);\n",
            "\tpid = proc_pid(proc);\n"
            "\tif (pid == 1) ace6_pid1_late_fb(code, 0, 0);\n")
    call = "\terror = (*(callp->sy_call))(proc, &uthread->uu_arg[0], &(uthread->uu_rval[0]));\n"
    replace(late, call,
            "\tif (pid == 1) ace6_pid1_late_fb(code, 1, 0);\n" + call +
            "\tif (pid == 1) ace6_pid1_late_fb(code, 2, error);\n")
    replace(late, "\tcode = uthread->syscall_code;\n",
            "\tcode = uthread->syscall_code;\n"
            "\tif (proc_pid(proc) == 1) ace6_pid1_late_fb(code, 2, error);\n")
    board_bsd_object(kernel, source, late, suffix=".pid1.late-fb")
    shutil.copy2(late, OUT / late.name)

    source = xnu / "osfmk/arm64/sleh.c"
    variant = BUILD / "sleh.pid1.c"
    shutil.copyfile(source, variant)
    replace(variant, "extern void current_cached_proc_cred_update(void);\n",
            """extern void current_cached_proc_cred_update(void);
extern int proc_selfpid(void);
#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)
#include <console/video_console.h>
extern struct vc_info vinfo;
static arm_saved_state_t *ace6_pid1_fb_state;
static thread_t ace6_pid1_fb_thread;
static unsigned int ace6_pid1_fb_entries, ace6_pid1_fb_svc, ace6_pid1_fb_unix;

static inline __attribute__((always_inline)) void
ace6_pid1_fb_put(unsigned int stage)
{
	unsigned int slot = stage % 9;
	for (unsigned int y = 0; y < 16; y++) {
		volatile uint32_t *row = (volatile uint32_t *)(vinfo.v_baseaddr +
		    (vinfo.v_height - 192 - 16 * (stage / 9) + y) * vinfo.v_rowbytes +
		    (32 + 96 * (slot / 3) + 20 * (slot % 3)) * (vinfo.v_depth >> 3));
		for (unsigned int x = 0; x < 16; x++) {
			row[x] = 0xffffffffu;
		}
	}
	__asm__ volatile("dsb sy" ::: "memory");
}

static inline __attribute__((always_inline)) void
ace6_pid1_fb_stage(arm_saved_state_t *state, unsigned int stage)
{
	if (state == __atomic_load_n(&ace6_pid1_fb_state, __ATOMIC_RELAXED)) {
		ace6_pid1_fb_put(stage);
	}
}
#endif
""")
    anchor = "\tbool is_user = PSR64_IS_USER(get_saved_state_cpsr(state));\n"
    replace(variant, anchor, anchor + "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tif (is_user && thread == __atomic_load_n(&ace6_pid1_fb_thread, __ATOMIC_RELAXED)) {\n"
            "\t\tif (__atomic_fetch_add(&ace6_pid1_fb_entries, 1u, __ATOMIC_RELAXED) == 0) {\n"
            "\t\t\tace6_pid1_fb_put(11);\n"
            "\t\t}\n"
            "\t\tif (class == ESR_EC_SVC_64 &&\n"
            "\t\t    __atomic_exchange_n(&ace6_pid1_fb_svc, 1u, __ATOMIC_RELAXED) == 0) {\n"
            "\t\t\tace6_pid1_fb_put(12);\n"
            "\t\t}\n"
            "\t}\n"
            "#endif\n")
    anchor = "\t/* Inherit the interrupt masks from previous context */\n\tif (SPSR_INTERRUPTS_ENABLED(get_saved_state_cpsr(state))) {\n\t\tml_set_interrupts_enabled(TRUE);\n\t}\n"
    replace(variant, anchor, anchor + "\n#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tif (is_user && proc_selfpid() == 1) {\n"
            "\t\tstatic unsigned samples, fault_seen;\n"
            "\t\tunsigned n = __atomic_fetch_add(&samples, 1u, __ATOMIC_RELAXED);\n"
            "\t\tbool fault = class == ESR_EC_IABORT_EL0 || class == ESR_EC_DABORT_EL0;\n"
            "\t\tunsigned first_fault = fault ? __atomic_exchange_n(&fault_seen, 1u, __ATOMIC_RELAXED) : 1u;\n"
            "\t\tif (n < 8 || (fault && !first_fault)) {\n"
            "\t\t\tif (n == 0 && fault) {\n"
            "\t\t\t\t__atomic_store_n(&ace6_pid1_fb_state, state, __ATOMIC_RELAXED);\n"
            "\t\t\t\t__atomic_store_n(&ace6_pid1_fb_thread, thread, __ATOMIC_RELAXED);\n"
            "\t\t\t}\n"
            "\t\t\tace6_pid1_fb_stage(state, 0);\n"
            '\t\t\tprintf("ACE6 PID1 EL0 n=%u ec=%u pc=%llx esr=%llx far=%llx spsr=%x\\n",\n'
            "\t\t\t    n, class, (unsigned long long)get_saved_state_pc(state),\n"
            "\t\t\t    (unsigned long long)esr, (unsigned long long)far,\n"
            "\t\t\t    get_saved_state_cpsr(state));\n"
            "\t\t\tace6_pid1_fb_stage(state, 1);\n"
            "\t\t}\n\t}\n#endif\n")
    anchor = "\t\tunix_syscall(state, thread, p);\n"
    replace(variant, anchor,
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\t\tbool ace6_unix_trace = thread ==\n"
            "\t\t    __atomic_load_n(&ace6_pid1_fb_thread, __ATOMIC_RELAXED) &&\n"
            "\t\t    __atomic_exchange_n(&ace6_pid1_fb_unix, 1u, __ATOMIC_RELAXED) == 0;\n"
            "\t\tif (ace6_unix_trace) ace6_pid1_fb_put(13);\n"
            "#endif\n" + anchor +
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\t\tif (ace6_unix_trace) ace6_pid1_fb_put(14);\n"
            "#endif\n")
    replace(variant, "\tswitch (class) {\n\tcase ESR_EC_SVC_64:",
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tace6_pid1_fb_stage(state, 2);\n"
            "#endif\n"
            "\tswitch (class) {\n\tcase ESR_EC_SVC_64:")
    replace(variant,
            "\tinspect_abort(ESR_ISS(esr), &fault_code, &fault_type);\n"
            "\thandler(state, esr, fault_addr, fault_code, fault_type, expected_fault_handler);\n",
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tace6_pid1_fb_stage(state, 3);\n"
            "#endif\n"
            "\tinspect_abort(ESR_ISS(esr), &fault_code, &fault_type);\n"
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tace6_pid1_fb_stage(state, 4);\n"
            "\tstatic unsigned ace6_first_iabort;\n"
            "\tbool ace6_trace = ESR_EC(esr) == ESR_EC_IABORT_EL0 &&\n"
            "\t    proc_selfpid() == 1 &&\n"
            "\t    __atomic_fetch_add(&ace6_first_iabort, 1u, __ATOMIC_RELAXED) == 0;\n"
            "\tif (ace6_trace) printf(\"ACE6 PID1 IABORT dispatch fsc=%u prot=%u\\n\",\n"
            "\t    fault_code, fault_type);\n"
            "#endif\n"
            "\thandler(state, esr, fault_addr, fault_code, fault_type, expected_fault_handler);\n"
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tace6_pid1_fb_stage(state, 8);\n"
            "\tif (ace6_trace) printf(\"ACE6 PID1 IABORT handler returned\\n\");\n"
            "\tace6_pid1_fb_stage(state, 9);\n"
            "#endif\n")
    anchor = ("handle_user_abort(arm_saved_state_t *state, uint64_t esr, vm_offset_t fault_addr,\n"
              "    fault_status_t fault_code, vm_prot_t fault_type, expected_fault_handler_t expected_fault_handler)\n{\n")
    replace(variant, anchor, anchor + "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tace6_pid1_fb_stage(state, 5);\n"
            "#endif\n")
    replace(variant, "\tthread_t                   thread   = current_thread();\n\n"
            "\t(void)expected_fault_handler;\n",
            "\tthread_t                   thread   = current_thread();\n\n"
            "\t(void)expected_fault_handler;\n"
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\tstatic unsigned ace6_first_user_iabort;\n"
            "\tbool ace6_trace = ESR_EC(esr) == ESR_EC_IABORT_EL0 &&\n"
            "\t    proc_selfpid() == 1 &&\n"
            "\t    __atomic_fetch_add(&ace6_first_user_iabort, 1u, __ATOMIC_RELAXED) == 0;\n"
            "\tif (ace6_trace) printf(\"ACE6 PID1 IABORT user fsc=%u prot=%u\\n\",\n"
            "\t    fault_code, fault_type);\n"
            "#endif\n")
    replace(variant,
            "\t\t\t\tresult = vm_fault(map, vm_fault_addr, fault_type,\n"
            "\t\t\t\t    /* change_wiring */ FALSE, VM_KERN_MEMORY_NONE, THREAD_ABORTSAFE,\n"
            "\t\t\t\t    /* caller_pmap */ NULL, /* caller_pmap_addr */ 0);\n",
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\t\t\t\tace6_pid1_fb_stage(state, 6);\n"
            "\t\t\t\tif (ace6_trace) printf(\"ACE6 PID1 IABORT vm_fault enter addr=%llx\\n\",\n"
            "\t\t\t\t    (unsigned long long)vm_fault_addr);\n"
            "#endif\n"
            "\t\t\t\tresult = vm_fault(map, vm_fault_addr, fault_type,\n"
            "\t\t\t\t    /* change_wiring */ FALSE, VM_KERN_MEMORY_NONE, THREAD_ABORTSAFE,\n"
            "\t\t\t\t    /* caller_pmap */ NULL, /* caller_pmap_addr */ 0);\n"
            "#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)\n"
            "\t\t\t\tace6_pid1_fb_stage(state, 7);\n"
            "\t\t\t\tif (ace6_trace) printf(\"ACE6 PID1 IABORT vm_fault return=%d\\n\", result);\n"
            "#endif\n")
    text = variant.read_text()
    tail = text.index("\n}", text.index("\nsleh_synchronous(arm_context_t *context,"))
    text = text[:tail] + """
#if defined(ARM64_BOARD_CONFIG_PLQ110_SMP)
	ace6_pid1_fb_stage(state, 10);
	if (state == __atomic_load_n(&ace6_pid1_fb_state, __ATOMIC_RELAXED)) {
		__atomic_store_n(&ace6_pid1_fb_state, NULL, __ATOMIC_RELAXED);
	}
#endif
""" + text[tail:]
    variant.write_text(text)
    board_bsd_object(kernel, source, variant, suffix=".pid1", component="osfmk")
    shutil.copy2(variant, OUT / variant.name)
    quiet = BUILD / "sleh.pid1.fb.c"
    quiet_text, count = re.subn(
        r'\t*(?:if \(ace6_trace\) )?printf\("ACE6 PID1 (?:EL0|IABORT)[^;]*;\n',
        "", variant.read_text())
    assert count == 6, count
    quiet.write_text(quiet_text.replace("\tbool ace6_trace =",
                                        "\tbool __attribute__((unused)) ace6_trace ="))
    board_bsd_object(kernel, source, quiet, suffix=".pid1.fb", component="osfmk")
    shutil.copy2(quiet, OUT / quiet.name)


def board_pan_objects(xnu, kernel):
    # These are the three normal RELEASE consumers of the board's PAN support.
    # The other non-SPTM consumer is pmap's CONFIG_XNUPOST-only test helper.
    for relative in ("arm64/copyio.c", "arm64/pcb.c", "arm/arm_init.c"):
        source = xnu / "osfmk" / relative
        variant = BUILD / (source.stem + ".pan.c")
        shutil.copyfile(source, variant)
        board_bsd_object(kernel, source, variant, suffix=".pan", component="osfmk")


def board_fsgetpath_probe(xnu, kernel):
    source = xnu / "bsd/vfs/vfs_syscalls.c"
    variant = BUILD / "vfs_syscalls.pid1.c"
    text = source.read_text()
    start = text.index("int\nfsgetpath_internal(")
    end = text.index("\n}\n", start) + 3
    body = text[start:end]
    edits = {
        "\tunsigned int retries = 0x10;\n":
            "\tunsigned int retries = 0x10;\n\tbool ace6_pid1 = proc_selfpid() == 1;\n",
        "retry:\n":
            'retry:\n\tif (ace6_pid1) printf("ACE6 fsgetpath: mount lookup enter fsid=%x objid=%llx\\n", '
            "volfs_id, (unsigned long long)objid);\n",
        "\n#if CONFIG_UNION_MOUNTS\nunionget:\n":
            '\n\tif (ace6_pid1) printf("ACE6 fsgetpath: mount lookup returned flags=%x fsid=%x\\n", '
            "mp->mnt_flag, mp->mnt_vfsstat.f_fsid.val[0]);\n\n#if CONFIG_UNION_MOUNTS\nunionget:\n",
        "\tif (objid == 2) {\n":
            '\tif (ace6_pid1) printf("ACE6 fsgetpath: vnode get enter objid=%llx\\n", '
            "(unsigned long long)objid);\n\tif (objid == 2) {\n",
        "\n#if CONFIG_UNION_MOUNTS\n\tif (error == ENOENT":
            '\n\tif (ace6_pid1) printf("ACE6 fsgetpath: vnode get returned error=%d\\n", error);\n'
            "\n#if CONFIG_UNION_MOUNTS\n\tif (error == ENOENT",
        "\terror = mac_vnode_check_fsgetpath(ctx, vp);\n":
            '\tif (ace6_pid1) printf("ACE6 fsgetpath: MAC enter\\n");\n'
            "\terror = mac_vnode_check_fsgetpath(ctx, vp);\n"
            '\tif (ace6_pid1) printf("ACE6 fsgetpath: MAC returned error=%d\\n", error);\n',
        "\terror = build_path(vp, buf, (int)bufsize, &length, bpflags, ctx);\n":
            '\tif (ace6_pid1) printf("ACE6 fsgetpath: build_path enter flags=%x\\n", bpflags);\n'
            "\terror = build_path(vp, buf, (int)bufsize, &length, bpflags, ctx);\n"
            '\tif (ace6_pid1) printf("ACE6 fsgetpath: build_path returned error=%d\\n", error);\n',
    }
    for old, new in edits.items():
        assert body.count(old) == 1, old
        body = body.replace(old, new)
    text = text[:start] + body + text[end:]
    start = text.index("static int\nfsgetpath_extended(")
    end = text.index("\n}\n", start) + 3
    body = text[start:end]
    old = "\tif ((error = copyin(user_fsid, (caddr_t)&fsid, sizeof(fsid)))) {\n"
    assert body.count(old) == 1
    body = body.replace(old, '\tif (proc_selfpid() == 1) printf("ACE6 fsgetpath: copyin enter\\n");\n' + old)
    old = "\tAUDIT_ARG(value32, fsid.val[0]);\n"
    assert body.count(old) == 1
    body = body.replace(old, '\tif (proc_selfpid() == 1) printf("ACE6 fsgetpath: copyin returned fsid=%x.%x objid=%llx\\n", '
                        "fsid.val[0], fsid.val[1], (unsigned long long)objid);\n" + old)
    old = "\terror = copyout((caddr_t)realpath, buf, length);\n"
    assert body.count(old) == 1
    body = body.replace(old, '\tif (proc_selfpid() == 1) printf("ACE6 fsgetpath: copyout enter length=%d\\n", length);\n'
                        + old + '\tif (proc_selfpid() == 1) printf("ACE6 fsgetpath: copyout returned error=%d\\n", error);\n')
    variant.write_text(text[:start] + body + text[end:])
    board_bsd_object(kernel, source, variant, suffix=".pid1")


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
    entry_only = sys.argv[1:] == ["board-entry"]
    for component in (("bsd", "osfmk") if entry_only else ("iokit", "osfmk", "pexpert")):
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

    if entry_only:
        wi = XNU / "bsd/kern/sys_work_interval.c"
        replace(wi,
                "\t\tif ((error = priv_check_cred(kauth_cred_get(), PRIV_WORK_INTERVAL, 0)) != 0) {\n",
                "\t\tif ((create_params.wicp_create_flags & WORK_INTERVAL_TYPE_MASK) != WORK_INTERVAL_TYPE_CA_CLIENT &&\n"
                "\t\t    (error = priv_check_cred(kauth_cred_get(), PRIV_WORK_INTERVAL, 0)) != 0) {\n")
        run(["make", "bsd_init.o", "kern_exec.o", "vm_unix.o", "kern_sig.o", "systemcalls.o",
             "sys_work_interval.o", "vfs_syscalls.o", *component_args["bsd"]],
            cwd=kernel_obj / "bsd" / CONFIG, env=env, log="board-entry.log")
        board_bsd_objects(XNU, kernel_obj)
        mach = kernel_obj / "osfmk" / CONFIG / "mach"
        mach.mkdir(exist_ok=True)
        run(["make", "-f", XNU / "osfmk/mach/Makefile", "do_build_all",
             *component_args["osfmk"], "SOURCE=" + str(XNU / "osfmk/mach") + "/",
             "RELATIVE_SOURCE_PATH=osfmk/mach"],
            cwd=mach, env=env, log="mach-mig.log")
        run(["make", "sleh.o", "copyio.o", "pcb.o", "arm_init.o", *component_args["osfmk"]],
            cwd=kernel_obj / "osfmk" / CONFIG, env=env, log="sleh-original.log")
        board_pid1_probe(XNU, kernel_obj)
        board_pan_objects(XNU, kernel_obj)
        board_fsgetpath_probe(XNU, kernel_obj)
        wi_object = kernel_obj / "bsd" / CONFIG / "sys_work_interval.o"
        shutil.copy2(wi_object, OUT / "sys_work_interval.ca_client.o")
        REPORT["objects"]["sys_work_interval.ca_client.o"] = audit(OUT / "sys_work_interval.ca_client.o")
        REPORT["status"] = "SMP storage and launch objects only; no kernel link"
        return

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
