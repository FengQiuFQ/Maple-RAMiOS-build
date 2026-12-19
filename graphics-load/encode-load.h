// SPDX-License-Identifier: MIT
#pragma once
#import <Metal/Metal.h>

// The caller owns the initialized target and a BGRA8 source-over pipeline built
// from ace6_ui_texture_vertex / ace6_ui_texture_fragment (50505942821).
id<MTLCommandBuffer> ace6EncodeLoadLayers(
    id<MTLCommandQueue> queue, id<MTLRenderPipelineState> sourceOverPipeline,
    id<MTLTexture> target, id<MTLTexture> first, MTLScissorRect firstClip,
    id<MTLTexture> second, MTLScissorRect secondClip, id<MTLSamplerState> sampler);
