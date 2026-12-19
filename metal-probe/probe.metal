// SPDX-License-Identifier: MIT
#include <metal_stdlib>
using namespace metal;

struct VertexOut {
    float4 position [[position]];
};

vertex VertexOut probe_vertex(uint index [[vertex_id]],
                              const device float2 *positions [[buffer(0)]]) {
    return {float4(positions[index], 0.0, 1.0)};
}

fragment half4 probe_fragment(VertexOut input [[stage_in]],
                               constant uint &frame [[buffer(0)]]) {
    uint value = ((uint(input.position.x) >> 4) ^
                  ((uint(input.position.y) >> 4) << 1) ^ frame) & 7;
    return half4(half(value & 1), half((value >> 1) & 1),
                 half((value >> 2) & 1), 1.0h);
}
