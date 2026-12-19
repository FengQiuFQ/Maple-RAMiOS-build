// SPDX-License-Identifier: MIT
#include "encode-load.h"

id<MTLCommandBuffer> ace6EncodeLoadLayers(
    id<MTLCommandQueue> queue, id<MTLRenderPipelineState> sourceOverPipeline,
    id<MTLTexture> target, id<MTLTexture> first, MTLScissorRect firstClip,
    id<MTLTexture> second, MTLScissorRect secondClip, id<MTLSamplerState> sampler)
{
    id<MTLCommandBuffer> command = [queue commandBuffer];
    command.label = @"ace6-incremental-two-layer-load-store";
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionLoad;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return nil;
    [encoder setRenderPipelineState:sourceOverPipeline];
    [encoder setViewport:MTLViewport{0, 0, double(target.width), double(target.height), 0, 1}];
    [encoder setFragmentSamplerState:sampler atIndex:0];
    [encoder setScissorRect:firstClip];
    [encoder setFragmentTexture:first atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder setScissorRect:secondClip];
    [encoder setFragmentTexture:second atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder endEncoding];
    return command;
}
