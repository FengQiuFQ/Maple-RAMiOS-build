#!/usr/bin/env python3
"""Compile the public Metal/m2v frontend for the paired iOS 18 Turnip build."""
import argparse
import json
from pathlib import Path
import shutil
import subprocess
import sys
import zipfile

from build import PINS, checkout, digest, read, run


HERE = Path(__file__).resolve().parent
SOURCES = {
    ".": ("https://github.com/UniXNU/UniXNU.git", "137740473de6ce9026484f69eb3c5d1703cf77ee"),
    "drivers/AdrenoMetal": ("https://github.com/UniXNU/AdrenoMetal.git", "bfb49d4e7230e03898a51dea0d51c2ba79e69645"),
    "drivers/Adreno740": ("https://github.com/UniXNU/Adreno740.git", "18384cb4f5ed73538c05c16ee5e66b8015f39028"),
    "drivers/GopFramebuffer": ("https://github.com/UniXNU/GopFramebuffer.git", "96c183498769aadd9af774ee71588570afb9b5e3"),
    "kits/AdrenoPM4": ("https://github.com/UniXNU/AdrenoPM4.git", "282606b528b2595bc4274ea7490b62b323f35a5f"),
    ".cache/gpu-reference/metal2vulkan": ("https://github.com/UniXNU/metal2vulkan.git", "87a869f7fc4b73265d4812c40d8cccb6a83c7b17"),
    ".cache/mesa-work": (PINS["mesa"]["url"], PINS["mesa"]["commit"]),
}


def edit(path, changes):
    text = path.read_text()
    for original, replacement in changes:
        assert original in text, f"public script boundary changed: {path.name}: {original}"
        text = text.replace(original, replacement)
    path.write_text(text)


def prepare(root, turnip, turnip_record):
    for relative, (url, commit) in SOURCES.items():
        checkout({"url": url, "commit": commit}, root / relative)
    metal = root / "drivers/AdrenoMetal"
    patches = sorted((HERE / "frontend-patches").glob("*.patch"))
    assert patches, "missing the PLQ110 frontend adaptation"
    for patch in patches:
        run(["git", "-C", metal, "apply", "--check", patch])
        run(["git", "-C", metal, "apply", patch])
    headers = sorted((HERE / "frontend-headers").glob("*.h"))
    for header in headers:
        shutil.copyfile(header, metal / header.name)

    runtime_patches = sorted((HERE / "runtime-patches").glob("*.patch"))
    assert runtime_patches, "missing the noncoherent host-memory implementation"
    for patch in runtime_patches:
        shutil.copyfile(patch, metal / "bridge/patches" / patch.name)

    # Reuse the public build scripts' actual arm64e/PAC pipeline, targeting iOS 18.
    bridge = root / "scripts/build-adreno-metal-bridge.py"
    edit(bridge, [
        ("    '0096-consumer-worker-start.patch',\n]]",
         "    '0096-consumer-worker-start.patch',\n"
         + "".join(f"    {patch.name!r},\n" for patch in runtime_patches) + "]]"),
        ("IPHONEOS_DEPLOYMENT_TARGET='27.0' if args.target == 'ios27' else '17.0'",
         "IPHONEOS_DEPLOYMENT_TARGET='18.0' if args.target == 'ios27' else '17.0'"),
        ("ios27", "ios18"),
    ])
    plugin = root / "scripts/build-adreno-metal-plugin.py"
    edit(plugin, [
        ("'arm64e-apple-ios27.0'", "'arm64e-apple-ios18.0'"),
        ("{'MinimumOSVersion': '27.0' if IOS27 else '17.0'}",
         "{'MinimumOSVersion': '18.0' if IOS27 else '17.0'}"),
        ("adreno-metal-plugin27", "adreno-metal-plugin18"),
        ("ios27", "ios18"),
    ])
    text = plugin.read_text()
    # Compile the two production frontend objects before building the Rust
    # archive, so an SDK error does not wait for an unrelated runtime rebuild.
    insertion = "\n".join([
        "frontend_objects = []",
        "for name in ('NativeAdrenoMetalPlugin.mm', 'NativeBridgeMetalFrontend.mm'):",
        "    obj = OUT / (name + '.o')",
        "    subprocess.run([*(['xcrun', 'clang++'] + base[2:]), '-std=c++17', '-fobjc-arc',",
        "        '-Wno-deprecated-declarations', '-I', ROOT / 'drivers/Adreno740',",
        "        '-I', ROOT / 'kits/AdrenoPM4', '-I', VULKAN_INCLUDE,",
        "        '-I', ROOT / 'build/turnip-smoke', '-c',",
        "        ROOT / 'drivers/AdrenoMetal' / name, '-o', obj], check=True)",
        "    frontend_objects.append(obj)",
        "",
    ])
    text = text.replace("BRIDGE_TARGET = args.target", insertion + "\nBRIDGE_TARGET = args.target")
    original_sources = ("'-x', 'objective-c++', ROOT / 'drivers/AdrenoMetal/NativeAdrenoMetalPlugin.mm',\n"
                        "                ROOT / 'drivers/AdrenoMetal/NativeBridgeMetalFrontend.mm', '-x', 'none', pm4, BRIDGE,")
    assert original_sources in text
    text = text.replace(original_sources, "*frontend_objects, pm4, BRIDGE,")
    boundary = text.index("# The probe daemon (")
    # This deliverable is the rendering bundle. The unrelated diagnostic daemon
    # and its replacement launchd jobs are outside this component.
    text = text[:boundary] + "\n" + "\n".join([
        "(OUT / 'trust.json').write_text(json.dumps(dict(",
        "    plugin_cdhash=cdhash, turnip_cdhash=turnip_cdhash, target='ios18',",
        "    plugin_sha256=hashlib.sha256(exe.read_bytes()).hexdigest(),",
        "    turnip_sha256=hashlib.sha256(turnip_lib.read_bytes()).hexdigest(),",
        "    runtime_qualified=False), indent=2) + '\\n')",
        "(OUT / 'NativeAdrenoMetal.publish').write_text('1\\n')",
        "print('PASS: iOS 18 rendering bundle built; hardware and deployment remain unqualified')",
        "",
    ])
    plugin.write_text(text)
    staged_turnip = root / "build/mesa-tu-ios18/src/freedreno/vulkan/libvulkan_freedreno.dylib"
    staged_turnip.parent.mkdir(parents=True)
    shutil.copyfile(turnip, staged_turnip)
    profile = json.loads(turnip_record.read_text())
    assert profile["sha256"] == digest(staged_turnip)
    (root / "build/mesa-tu-ios18/builtin-build-profile.json").write_text(json.dumps(profile, indent=2) + "\n")
    return {
        "sources": {relative: {"url": url, "commit": commit}
                    for relative, (url, commit) in SOURCES.items()},
        "frontend_patches": {patch.name: digest(patch) for patch in patches},
        "frontend_headers": {header.name: digest(header) for header in headers},
        "runtime_patches": {patch.name: digest(patch) for patch in runtime_patches},
        "adapted_build_scripts": {str(path.relative_to(root)): digest(path) for path in (bridge, plugin)},
        "turnip_record_sha256": digest(turnip_record),
        "recipe_sha256": digest(__file__),
    }


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--turnip", type=Path, required=True)
    parser.add_argument("--turnip-record", type=Path, required=True)
    parser.add_argument("--out", type=Path, required=True)
    parser.add_argument("--prepare-only", action="store_true")
    args = parser.parse_args()
    output = args.out.resolve()
    output.mkdir(parents=True, exist_ok=True)
    root = output / "work/UniXNU"
    inputs = prepare(root, args.turnip.resolve(), args.turnip_record.resolve())
    (output / "inputs.json").write_text(json.dumps(inputs, indent=2) + "\n")
    if args.prepare_only:
        return 0
    with (output / "bundle.log").open("w") as log:
        run([sys.executable, "-B", root / "scripts/build-adreno-metal-plugin.py",
             "--target", "ios18", "--no-replay"], stdout=log, stderr=subprocess.STDOUT)
    built = root / "build/adreno-metal-plugin18"
    bundle = output / "NativeAdrenoMetal.bundle"
    shutil.copytree(built / bundle.name, bundle)
    for name in ("NativeAdrenoMetal.publish", "trust.json"):
        shutil.copyfile(built / name, output / name)
    members = [*sorted(path for path in bundle.rglob("*") if path.is_file()),
               output / "NativeAdrenoMetal.publish", output / "trust.json"]
    inputs["files"] = {str(path.relative_to(output)): {"sha256": digest(path), "bytes": path.stat().st_size}
                       for path in members}
    inputs["runtime_qualified"] = False
    verify_command = ["codesign", "--verify", "--strict", str(bundle)]
    verified = subprocess.run(verify_command, check=True, capture_output=True, text=True)
    inputs["signature_verification"] = dict(command=verify_command, exit_code=verified.returncode,
                                            stdout=verified.stdout, stderr=verified.stderr)
    (output / "bundle-build.json").write_text(json.dumps(inputs, indent=2) + "\n")
    with zipfile.ZipFile(output / "a830-route-a-ios18.zip", "w", zipfile.ZIP_DEFLATED) as archive:
        for path in [*members, output / "bundle-build.json"]:
            archive.write(path, path.relative_to(output))
    print(json.dumps({"bundle": str(bundle), "runtime_qualified": False}))
    return 0


if __name__ == "__main__":
    sys.exit(main())
