// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <metal_stdlib>
using namespace metal;

struct ColorInput {
    float4 position [[position]];
    float red [[flat]];
};

vertex ColorInput ssbo_optional_vertex(uint id [[vertex_id]],
                                       device const uint *red [[buffer(3)]]) {
    constexpr float2 xy[] = {float2(-1, -1), float2(3, -1), float2(-1, 3)};
    return {float4(xy[id], 0, 1), red == nullptr ? 17.0f : float(red[0])};
}

fragment float4 ssbo_optional_fragment(ColorInput in [[stage_in]],
                                       device const uint *gb [[buffer(5)]]) {
    float2 pair = gb == nullptr ? float2(34, 51) : float2(float(gb[0]), float(gb[1]));
    return float4(in.red, pair, 255.0f) / 255.0f;
}
