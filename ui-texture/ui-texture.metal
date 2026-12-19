// SPDX-License-Identifier: BSD-2-Clause-Patent
#include <metal_stdlib>
using namespace metal;

struct Ace6TextureVertex {
    float4 position [[position]];
    float2 uv;
};

vertex Ace6TextureVertex ace6_ui_texture_vertex(uint vid [[vertex_id]])
{
    const float2 positions[] = {float2(-1.0f, -1.0f), float2(3.0f, -1.0f),
                                float2(-1.0f, 3.0f)};
    const float2 p = positions[vid];
    Ace6TextureVertex out;
    out.position = float4(p, 0.0f, 1.0f);
    // NativeMetal's Metal viewport is top-left: NDC y=+1 maps to row zero.
    out.uv = float2(p.x * 0.5f + 0.5f, 0.5f - p.y * 0.5f);
    return out;
}

fragment float4 ace6_ui_texture_fragment(
    Ace6TextureVertex in [[stage_in]],
    texture2d<float> source [[texture(0)]], sampler sourceSampler [[sampler(0)]],
    constant float4 &tint [[buffer(0)]])
{
    return source.sample(sourceSampler, in.uv) * tint;
}
