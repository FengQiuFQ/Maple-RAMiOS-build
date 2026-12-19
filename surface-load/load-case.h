// SPDX-License-Identifier: MIT
#pragma once
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include <stdint.h>
#include <stdio.h>
#include "../graphics-load/encode-load.h"

namespace loadcase {
constexpr NSUInteger Width = 1290, Height = 2796;
constexpr uint32_t Pixels[] = {0x80400000, 0xc0006000, 0x40000030,
                               0x40201000, 0xa0401050, 0x80106040};
constexpr MTLScissorRect ClipA{17, 23, 1256, 2750}, ClipB{430, 699, 430, 1398};

static void emit(NSDictionary *event) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:event options:0 error:NULL];
    fwrite(data.bytes, 1, data.length, stdout); fputc('\n', stdout); fflush(stdout);
}

static int fail(NSString *stage, NSError *error = nil) {
    loadcase::emit(@{ @"event": @"failure", @"stage": stage, @"error_domain": error.domain ?: (id)[NSNull null],
            @"error_code": error ? @(error.code) : (id)[NSNull null],
            @"error_description": error.localizedDescription ?: (id)[NSNull null] });
    return 1;
}

struct Resources {
    __strong id<MTLCommandQueue> queue;
    __strong id<MTLRenderPipelineState> pipeline;
    __strong id<MTLSamplerState> sampler;
    __strong id<MTLTexture> base, first, second;
};

static int prepare(id<MTLDevice> device, id<MTLLibrary> library, Resources &r) {
    NSError *error = nil;
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
    pd.vertexFunction = [library newFunctionWithName:@"ace6_ui_texture_vertex"];
    pd.fragmentFunction = [library newFunctionWithName:@"ace6_ui_texture_fragment"];
    if (!pd.vertexFunction || !pd.fragmentFunction) return loadcase::fail(@"texture functions");
    MTLRenderPipelineColorAttachmentDescriptor *color = pd.colorAttachments[0];
    color.pixelFormat = MTLPixelFormatBGRA8Unorm; color.blendingEnabled = YES;
    color.sourceRGBBlendFactor = color.sourceAlphaBlendFactor = MTLBlendFactorOne;
    color.destinationRGBBlendFactor = color.destinationAlphaBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
    color.rgbBlendOperation = color.alphaBlendOperation = MTLBlendOperationAdd;
    color.writeMask = MTLColorWriteMaskAll; pd.rasterSampleCount = 1;
    r.pipeline = [device newRenderPipelineStateWithDescriptor:pd error:&error];
    if (!r.pipeline) return loadcase::fail(@"newRenderPipelineStateWithDescriptor", error);
    MTLSamplerDescriptor *sd = [MTLSamplerDescriptor new];
    sd.minFilter = sd.magFilter = MTLSamplerMinMagFilterNearest;
    sd.mipFilter = MTLSamplerMipFilterNotMipmapped;
    sd.sAddressMode = sd.tAddressMode = MTLSamplerAddressModeClampToEdge;
    sd.normalizedCoordinates = YES; sd.lodMinClamp = sd.lodMaxClamp = 0;
    sd.maxAnisotropy = 1; sd.compareFunction = MTLCompareFunctionNever;
    r.sampler = [device newSamplerStateWithDescriptor:sd];
    if (!r.sampler) return loadcase::fail(@"newSamplerStateWithDescriptor");
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:3 height:2 mipmapped:NO];
    td.storageMode = MTLStorageModeShared; td.usage = MTLTextureUsageShaderRead;
    r.base = [device newTextureWithDescriptor:td]; r.first = [device newTextureWithDescriptor:td];
    r.second = [device newTextureWithDescriptor:td];
    if (!r.base || !r.first || !r.second) return loadcase::fail(@"source texture allocation");
    uint32_t base[6], second[6];
    for (unsigned i = 0; i < 6; ++i) { base[i] = Pixels[i] | 0xff000000u; second[i] = Pixels[5 - i]; }
    const MTLRegion region = MTLRegionMake2D(0, 0, 3, 2);
    [r.base replaceRegion:region mipmapLevel:0 withBytes:base bytesPerRow:12];
    [r.first replaceRegion:region mipmapLevel:0 withBytes:Pixels bytesPerRow:12];
    [r.second replaceRegion:region mipmapLevel:0 withBytes:second bytesPerRow:12];
    r.queue = [device newCommandQueue]; if (!r.queue) return loadcase::fail(@"newCommandQueue");
    loadcase::emit(@{ @"event": @"resources_created", @"pipeline_count": @1, @"source_texture_count": @3,
            @"sampler_count": @1, @"queue_count": @1, @"reuse_across_frames": @YES,
            @"source_words": @[@"0x80400000", @"0xc0006000", @"0x40000030", @"0x40201000", @"0xa0401050", @"0x80106040"] });
    return 0;
}

static id<MTLCommandBuffer> encode(const Resources &r, id<MTLTexture> target, unsigned frame) {
    if (frame == 1) return ace6EncodeLoadLayers(r.queue, r.pipeline, target,
        r.first, ClipA, r.second, ClipB, r.sampler);
    id<MTLCommandBuffer> command = [r.queue commandBuffer]; command.label = @"ace6-load-seed-full-frame";
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = target; pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(24.0 / 255, 48.0 / 255, 72.0 / 255, 96.0 / 255);
    id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return nil;
    [encoder setRenderPipelineState:r.pipeline];
    [encoder setViewport:MTLViewport{0, 0, double(Width), double(Height), 0, 1}];
    [encoder setScissorRect:MTLScissorRect{0, 0, Width, Height}];
    [encoder setFragmentTexture:r.base atIndex:0]; [encoder setFragmentSamplerState:r.sampler atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3]; [encoder endEncoding];
    return command;
}

static int complete(id<MTLCommandBuffer> command, unsigned frame) {
    if (!command) return loadcase::fail(@"command encoding");
    loadcase::emit(@{ @"event": @"commit", @"frame": @(frame), @"load": frame ? @"Load" : @"Clear", @"store": @"Store",
            @"draws": frame ? @2 : @1, @"target_reused": @YES, @"heavy_resources_reused": @YES });
    [command commit]; [command waitUntilCompleted];
    loadcase::emit(@{ @"event": @"command_return", @"frame": @(frame), @"status": @(command.status),
            @"error_domain": command.error.domain ?: (id)[NSNull null],
            @"error_code": command.error ? @(command.error.code) : (id)[NSNull null],
            @"hardware_fence": @"not-observed", @"screen_present": @"not-requested" });
    return command.status == MTLCommandBufferStatusCompleted ? 0 : loadcase::fail(@"command completion", command.error);
}

static constexpr uint32_t over(uint32_t src, uint32_t dst) {
    uint32_t result = 0;
    for (unsigned shift = 0; shift < 32; shift += 8)
        result |= ((((src >> shift) & 255u) * 255u + ((dst >> shift) & 255u) * (255u - (src >> 24u)) + 127u) / 255u) << shift;
    return result;
}

static bool inside(NSUInteger x, NSUInteger y, MTLScissorRect clip) {
    return x >= clip.x && x < clip.x + clip.width && y >= clip.y && y < clip.y + clip.height;
}

static int check(const uint8_t *base, size_t row, unsigned frame) {
    NSUInteger counts[3]{}, errors[3]{}, alphaErrors = 0, firstX = 0, firstY = 0;
    uint32_t firstExpected = 0, firstActual = 0;
    for (NSUInteger y = 0; y < Height; ++y) for (NSUInteger x = 0; x < Width; ++x) {
        const NSUInteger cell = (((2 * y + 1) * 2) / (2 * Height)) * 3 + ((2 * x + 1) * 3) / (2 * Width);
        const bool a = inside(x, y, ClipA), b = inside(x, y, ClipB);
        const NSUInteger category = b ? 2 : a ? 1 : 0;
        uint32_t expected = Pixels[cell] | 0xff000000u;
        if (frame && a) expected = over(Pixels[cell], expected);
        if (frame && b) expected = over(Pixels[5 - cell], expected);
        const uint32_t actual = reinterpret_cast<const uint32_t *>(base + y * row)[x];
        ++counts[category];
        if (actual != expected) {
            if (!(errors[0] + errors[1] + errors[2])) { firstX = x; firstY = y; firstExpected = expected; firstActual = actual; }
            ++errors[category];
        }
        if ((actual >> 24) != (expected >> 24)) ++alphaErrors;
    }
    const NSUInteger failures = errors[0] + errors[1] + errors[2];
    NSMutableDictionary *event = [@{ @"event": @"pixel_readback", @"frame": @(frame), @"pixels_checked": @(Width * Height),
        @"region_order": @[@"untouched", @"first_only", @"two_layer_overlap"],
        @"region_counts": @[@(counts[0]), @(counts[1]), @(counts[2])],
        @"region_mismatches": @[@(errors[0]), @(errors[1]), @(errors[2])], @"alpha_mismatches": @(alphaErrors),
        @"correct": @(!failures), @"load_preservation_verified": @(frame == 1 && !failures),
        @"overlap_premultiplied_verified": @(frame == 1 && !failures), @"padding_checked": @NO } mutableCopy];
    if (failures) event[@"first_mismatch"] = @{ @"x": @(firstX), @"y": @(firstY),
        @"expected": [NSString stringWithFormat:@"0x%08x", firstExpected], @"actual": [NSString stringWithFormat:@"0x%08x", firstActual] };
    loadcase::emit(event); return failures ? 1 : 0;
}
} // namespace loadcase
