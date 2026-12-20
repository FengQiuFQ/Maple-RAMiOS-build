#!/usr/bin/env python3
# SPDX-License-Identifier: MIT
"""Add tagged AIR one-word constexpr samplers to the pinned A830 lowering."""

import argparse
import difflib
import hashlib
import json
from pathlib import Path
import textwrap


AIR = "cpp/air-to-nir/"
PREIMAGES = {
    AIR + "src/air_to_nir.cpp": "d88bb01536bd4a64c0ca6a27fd69744cc6ae6bdd879b75e30094289c17e00abb",
    AIR + "src/air_to_nir_cabi.cpp": "fa66811ac7843427d7335338a0b450cd5fd5608470f55772e0603edf4f889597",
}
HEADER = AIR + "include/air_to_nir/air_to_nir_cabi.h"
HEADER_SHA = "78307ab52ab8b3697554491a3d7707b1e75a9032e5ba91eaa6c820f4d18e0696"
BEFORE_REVISION = "air-to-nir-v10+a830+mesa-85fda3b36405bcaea8bffc64aa4f2651dc90770d+vfx-89b22a0c"
REVISION = BEFORE_REVISION + "+sampler-word-v1"


def sha(data):
    return hashlib.sha256(data).hexdigest()


def lowerer(text):
    start = text.index("            const std::pair<uint64_t, uint64_t> raw_key{raw0, raw1};\n",
                       text.index("    PointerRef materialize_global_ptr("))
    cache = "            const_global_ptrs_[gkey] = pr;\n            return pr;\n"
    end = text.index(cache, start)
    body = textwrap.dedent(text[start:end]).replace("gv.name", "name").replace(
        "gv.value_type_id", "pointee_tid")
    helper = (
        "    PointerRef materialize_inline_sampler(uint64_t raw0, uint64_t raw1,\n"
        "                                          uint32_t pointee_tid, const std::string &name) {\n"
        + textwrap.indent(body, " " * 8)
        + "        return pr;\n    }\n\n"
    )
    text = text[:start] + (
        "            PointerRef pr = materialize_inline_sampler(raw0, raw1, gv.value_type_id, gv.name);\n"
        + cache
    ) + text[end + len(cache):]
    anchor = "    AirVal materialize_constant(const AirFunction &fn, const AirConstant &c) {\n"
    text = text.replace(anchor, helper + anchor, 1)
    cast = "        if (c.kind == ValueKind::ConstExprCast && !c.elems.empty()) {\n"
    one_word = """\
            // AIR tags a one-word constexpr sampler in bit 63 of an i64 AS2 inttoptr.
            const AirType &sampler_type = cur_mod_->types[c.type_id];
            if (c.opcode == 10 && sampler_type.kind == TypeKind::Pointer && sampler_type.addr_space == 2) {
                const AirConstant *word = cur_mod_->lookup_constant(&fn, c.elems[0]);
                if (word && word->kind == ValueKind::ConstInt &&
                    cur_mod_->types[word->type_id].kind == TypeKind::Integer &&
                    cur_mod_->types[word->type_id].bit_width == 64 &&
                    (word->int_val & (1ull << 63)) != 0) {
                    const uint64_t raw0 = word->int_val & ~(1ull << 63);
                    av.is_ptr = true;
                    av.ptr = materialize_inline_sampler(
                        raw0, 0, sampler_type.elem_type,
                        "__air_sampler_state_word_" + std::to_string(raw0));
                    return av;
                }
            }
"""
    return text.replace(cast, cast + one_word, 1)


def adapt(source, out):
    old = {name: (source / name).read_text(encoding="utf-8") for name in PREIMAGES}
    assert {name: sha(text.encode()) for name, text in old.items()} == PREIMAGES
    assert sha((source / HEADER).read_text(encoding="utf-8").encode()) == HEADER_SHA
    changed = dict(old)
    changed[AIR + "src/air_to_nir.cpp"] = lowerer(old[AIR + "src/air_to_nir.cpp"])
    abi = AIR + "src/air_to_nir_cabi.cpp"
    assert old[abi].count(BEFORE_REVISION) == 1
    changed[abi] = old[abi].replace(BEFORE_REVISION, REVISION, 1)
    patch = ""
    for name, text in changed.items():
        target = out / "source" / name
        target.parent.mkdir(parents=True, exist_ok=True)
        target.write_text(text, encoding="utf-8", newline="\n")
        patch += "".join(difflib.unified_diff(
            old[name].splitlines(True), text.splitlines(True),
            fromfile="a/" + name, tofile="b/" + name))
    (out / "sampler-word.patch").write_text(patch, encoding="utf-8", newline="\n")
    report = {
        "reference": "melvincarroz/ios-hyper@9692d35df5400aecef2fc63e7b1e1b55a5c00026",
        "preimages_lf_sha256": PREIMAGES,
        "postimages_lf_sha256": {name: sha(text.encode()) for name, text in changed.items()},
        "header_sha256": HEADER_SHA,
        "compiler_revision": REVISION,
        "cabi_version": 3,
        "cache_format_version": 3,
        "cabi_descriptor_size": 72,
        "rebuild": "all seven AIR translation units; unchanged paired CABI header",
        "status": "source-prepared",
        "shader_execution": "not-run",
        "device_execution": "not-run",
    }
    (out / "adaptation.json").write_text(json.dumps(report, indent=2) + "\n", encoding="utf-8")
    return report


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--source", required=True, type=Path,
                        help="the b2ba build's Gen8 + full-name + VFX source root")
    parser.add_argument("--out", required=True, type=Path)
    args = parser.parse_args()
    print(json.dumps(adapt(args.source, args.out), indent=2))


if __name__ == "__main__":
    main()
