// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <metal_stdlib>
using namespace metal;

struct Ace6FullscreenVertex {
    float4 position [[position]];
};

vertex Ace6FullscreenVertex ace6_fullscreen_vertex(uint vid [[vertex_id]])
{
    // Vertex IDs 0, 1, 2 produce (-1,-1), (3,-1), (-1,3).
    float2 corner = float2((vid << 1u) & 2u, vid & 2u);
    return {float4(corner * 2.0f - 1.0f, 0.0f, 1.0f)};
}

fragment float4 ace6_fullscreen_fragment()
{
    // Logical RGBA; linear BGRA8 stores aa 66 22 ff, LE word 0xff2266aa.
    return float4(34.0f, 102.0f, 170.0f, 255.0f) / 255.0f;
}
