"""Recompile two public k39 translation units with their original Apple recipes."""
from pathlib import Path
import hashlib
import json
import os
import shutil
import subprocess
import tarfile
import urllib.request

TOP = Path(__file__).resolve().parents[1]
OUT = TOP / "p05/out"
OUT.mkdir(parents=True, exist_ok=True)
PINS = json.loads((TOP / "p05/pins.json").read_text())


def digest(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()


def record(p, data):
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(json.dumps(data, indent=2) + "\n")


def run(args, log, cwd=TOP):
    result = subprocess.run(list(map(str, args)), cwd=cwd, capture_output=True)
    log.parent.mkdir(parents=True, exist_ok=True)
    log.write_bytes(result.stdout + result.stderr)
    print(log.relative_to(OUT), "rc", result.returncode, flush=True)
    result.check_returncode()
    return result.stdout


archives = list((TOP / "public-inputs").rglob("smp-native-relink.tar.gz"))
archive, = archives
root = TOP / "p05/receipt/root"
with tarfile.open(archive) as tf:
    tf.extractall(root.parent, filter="data")
config = "RELEASE_ARM64_PLQ110_SMP"
obj = root / "build/obj" / config
commands_path = obj / "compile_commands.json"
assert digest(commands_path) == PINS["compile_commands_sha256"]
commands = json.loads(commands_path.read_text())
toolchain = run(["xcrun", "--find", "clang"], OUT / "clang-path.log").decode().strip()
assert "/Xcode_16.4.app/" in toolchain, toolchain
version = run([toolchain, "--version"], OUT / "clang-version.txt").decode()
assert "clang-1700.0.13.5" in version, version

relcons = "bsd/dev/arm/cons.c"
sourcecons = root / "deps/xnu" / relcons
url = ("https://raw.githubusercontent.com/apple-oss-distributions/xnu/"
       "43a90889846e00bfb5cf1d255cdc0a701a1e05a4/" + relcons)
sourcecons.parent.mkdir(parents=True, exist_ok=True)
sourcecons.write_bytes(urllib.request.urlopen(url).read())
assert digest(sourcecons) == PINS["cons_source_sha256"]
manifest = {"configuration": config, "public_receipt_run": 50711006438,
            "public_receipt_sha256": digest(archive), "compiler": toolchain,
            "compiler_version": version, "compiler_sha256": digest(Path(toolchain)),
            "compile_commands_sha256": digest(commands_path),
            "cons_source_url": url, "objects": {}, "device_operations": 0}

for name, rel in (("work_interval", "osfmk/kern/work_interval.c"), ("cons", relcons)):
    entry, = [c for c in commands if c["output"] == name + ".o"]
    source = root / "deps/xnu" / rel
    assert digest(source) == PINS[name + "_source_sha256"]
    original = source.read_text()
    bsrc = OUT / "baseline-source" / rel
    bsrc.parent.mkdir(parents=True, exist_ok=True)
    bsrc.write_bytes(source.read_bytes())
    record(OUT / "provenance" / (name + ".original.command.json"), entry)
    before = obj / ("osfmk" if name == "work_interval" else "bsd") / "RELEASE" / (name + ".o")
    assert digest(before) == PINS[name + "_baseline_object_sha256"]
    manifest["objects"][name] = {"input_source_sha256": digest(source),
                                  "original_object_sha256": digest(before)}
    for stage in ("baseline", "candidate"):
        if stage == "candidate":
            if name == "work_interval":
                anchor = "\tstruct work_interval *work_interval = kalloc_type(struct work_interval,\n"
                assert original.count(anchor) == 1
                block = ("\t/* 22G100 CoreAudio expects WI instance operations 6..8.\n"
                         "\t * This XNU lacks them. Advertise the existing ignored\n"
                         "\t * mode until the instance ABI is implemented. */\n"
                         "\tif ((create_flags & WORK_INTERVAL_TYPE_MASK) ==\n"
                         "\t    WORK_INTERVAL_TYPE_COREAUDIO) {\n"
                         "\t\tcreate_flags |= WORK_INTERVAL_FLAG_IGNORED;\n"
                         "\t\tcreate_params->wica_create_flags = create_flags;\n\t}\n\n")
                source.write_text(original.replace(anchor, block + anchor))
            else:
                anchor = "cnioctl(__unused dev_t dev, u_long cmd, caddr_t addr, int flag, struct proc *p)\n{\n"
                assert original.count(anchor) == 1
                source.write_text(original.replace(anchor, anchor +
                                  "\t/* Keep the shared diagnostic console out of session-leader revocation. */\n"
                                  "\tif (cmd == TIOCSCTTY) {\n\t\treturn ENOTTY;\n\t}\n"))
            dest = OUT / "source" / rel
            dest.parent.mkdir(parents=True, exist_ok=True)
            dest.write_bytes(source.read_bytes())
        folder = OUT / stage / name
        folder.mkdir(parents=True, exist_ok=True)
        output = folder / (name + ".o")
        cwd = Path(entry["directory"].replace("${ROOT}", str(root)))
        args = [a.replace("${ROOT}", str(root)).replace("${TOOLCHAIN}/bin/clang", toolchain)
                for a in entry["arguments"]]
        args[args.index("-o") + 1] = str(output)
        codegen = ["-mgeneral-regs-only"] if name == "work_interval" and stage == "candidate" else []
        args += codegen
        args += ["-MMD", "-MF", str(output.with_suffix(".d"))]
        record(folder / (name + ".compile.command.json"),
               {"arguments": args, "cwd": str(cwd), "configuration": config,
                "original_arguments_preserved": True,
                "changes": ["ROOT/TOOLCHAIN expansion", "output redirection", "dependency output"],
                "additional_codegen_for_required_fp_simd_zero": codegen})
        run(args, folder / "compile.log", cwd)
        manifest["objects"][name][stage] = {"sha256": digest(output), "bytes": output.stat().st_size}
        pp = args[:-3]
        pp[pp.index("-c")] = "-E"
        pp[pp.index("-o") + 1] = str(folder / (name + ".i"))
        run(pp, folder / "preprocess.log", cwd)
        pp.insert(pp.index("-E") + 1, "-dM")
        pp[pp.index("-o") + 1] = str(folder / "macros.txt")
        run(pp, folder / "macros.log", cwd)
        run(["xcrun", "otool", "-tvV", output], folder / (name + ".disasm.txt"))
        run(["xcrun", "nm", "-m", output], folder / (name + ".nm.txt"))
        run(["xcrun", "otool", "-l", output], folder / (name + ".load-commands.txt"))
    manifest["objects"][name]["candidate_source_sha256"] = digest(source)
    source.write_text(original)
record(OUT / "build-receipt.json", manifest)
