// SPDX-License-Identifier: BSD-2-Clause-Patent
// Public Apple Metal reference. Shares the exact calibration header with linear-frame.mm.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#include "linear-reference.hpp"
#include <stdio.h>
#include <stdlib.h>

static constexpr NSUInteger Width = 1290, Height = 2796, RowBytes = 5248;
static constexpr NSUInteger SX = 17, SY = 23, SW = 1256, SH = 2750;
static constexpr uint32_t ClearPixel = 0x60203040;
static constexpr uint32_t SourcePixels[6] = {
    0x80400000, 0xc0006000, 0x40000030,
    0x40201000, 0xa0401050, 0x80106040,
};

static void emit(NSDictionary *event) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:event options:0 error:NULL];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
    fflush(stdout);
}

static int fail(NSString *stage, NSError *error = nil) {
    emit(@{@"event": @"failure", @"stage": stage,
           @"error_domain": error.domain ?: (id)[NSNull null],
           @"error_code": error ? @(error.code) : (id)[NSNull null],
           @"description": error.localizedDescription ?: (id)[NSNull null]});
    return 1;
}

static int run(NSString *path) {
    __attribute__((objc_precise_lifetime)) id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) return fail(@"MTLCreateSystemDefaultDevice");
    emit(@{@"event": @"device", @"reference": @"public system Metal",
           @"name": device.name, @"class": NSStringFromClass([device class])});
    NSError *error = nil;
    __attribute__((objc_precise_lifetime)) id<MTLLibrary> library =
        [device newLibraryWithURL:[NSURL fileURLWithPath:path] error:&error];
    if (!library) return fail(@"newLibraryWithURL", error);
    MTLRenderPipelineDescriptor *pd = [MTLRenderPipelineDescriptor new];
    pd.vertexFunction = [library newFunctionWithName:@"ace6_ui_texture_vertex"];
    pd.fragmentFunction = [library newFunctionWithName:@"ace6_ui_texture_fragment"];
    if (!pd.vertexFunction || !pd.fragmentFunction) return fail(@"ui-texture functions");
    MTLRenderPipelineColorAttachmentDescriptor *color = pd.colorAttachments[0];
    color.pixelFormat = MTLPixelFormatBGRA8Unorm;
    color.blendingEnabled = YES;
    color.sourceRGBBlendFactor = color.sourceAlphaBlendFactor = MTLBlendFactorOne;
    color.destinationRGBBlendFactor = color.destinationAlphaBlendFactor = MTLBlendFactorOneMinusSourceAlpha;
    color.rgbBlendOperation = color.alphaBlendOperation = MTLBlendOperationAdd;
    color.writeMask = MTLColorWriteMaskAll;
    pd.rasterSampleCount = 1;
    __attribute__((objc_precise_lifetime)) id<MTLRenderPipelineState> pipeline =
        [device newRenderPipelineStateWithDescriptor:pd error:&error];
    if (!pipeline) return fail(@"newRenderPipelineStateWithDescriptor", error);

    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:Width height:Height mipmapped:NO];
    td.storageMode = MTLStorageModeShared;
    td.usage = MTLTextureUsageRenderTarget;
    __attribute__((objc_precise_lifetime)) id<MTLTexture> target = [device newTextureWithDescriptor:td];
    if (!target) return fail(@"target texture");
    MTLTextureDescriptor *sd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:3 height:2 mipmapped:NO];
    sd.storageMode = MTLStorageModeShared;
    sd.usage = MTLTextureUsageShaderRead;
    __attribute__((objc_precise_lifetime)) id<MTLTexture> source = [device newTextureWithDescriptor:sd];
    if (!source) return fail(@"source texture");
    [source replaceRegion:MTLRegionMake2D(0, 0, 3, 2) mipmapLevel:0 withBytes:SourcePixels bytesPerRow:12];
    MTLSamplerDescriptor *sp = [MTLSamplerDescriptor new];
    sp.minFilter = sp.magFilter = MTLSamplerMinMagFilterLinear;
    sp.mipFilter = MTLSamplerMipFilterNotMipmapped;
    sp.sAddressMode = sp.tAddressMode = MTLSamplerAddressModeClampToEdge;
    sp.normalizedCoordinates = YES;
    sp.lodMinClamp = sp.lodMaxClamp = 0;
    sp.maxAnisotropy = 1;
    sp.compareFunction = MTLCompareFunctionNever;
    __attribute__((objc_precise_lifetime)) id<MTLSamplerState> sampler = [device newSamplerStateWithDescriptor:sp];
    if (!sampler) return fail(@"sampler");
    __attribute__((objc_precise_lifetime)) id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!queue) return fail(@"queue");
    __attribute__((objc_precise_lifetime)) id<MTLCommandBuffer> command = [queue commandBuffer];
    if (!command) return fail(@"command buffer");
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(32.0/255.0, 48.0/255.0, 64.0/255.0, 96.0/255.0);
    id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return fail(@"render encoder");
    [encoder setRenderPipelineState:pipeline];
    [encoder setViewport:MTLViewport{0, 0, double(Width), double(Height), 0, 1}];
    [encoder setScissorRect:MTLScissorRect{SX, SY, SW, SH}];
    [encoder setFragmentTexture:source atIndex:0];
    [encoder setFragmentSamplerState:sampler atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder endEncoding];
    [command commit];
    [command waitUntilCompleted];
    emit(@{@"event": @"command_return", @"status": @(command.status),
           @"error": command.error.localizedDescription ?: (id)[NSNull null]});
    if (command.status != MTLCommandBufferStatusCompleted) return fail(@"command completion", command.error);
    uint8_t *bytes = static_cast<uint8_t *>(malloc(RowBytes * Height));
    if (!bytes) return fail(@"readback allocation");
    [target getBytes:bytes bytesPerRow:RowBytes fromRegion:MTLRegionMake2D(0, 0, Width, Height) mipmapLevel:0];
    NSUInteger clearErrors = 0, anchorErrors = 0;
    for (NSUInteger y = 0; y < Height; ++y) {
        const uint32_t *row = reinterpret_cast<const uint32_t *>(bytes + y * RowBytes);
        for (NSUInteger x = 0; x < Width; ++x)
            if (!(x >= SX && x < SX+SW && y >= SY && y < SY+SH) && row[x] != ClearPixel) ++clearErrors;
    }
    for (const LinearAnchor &anchor : LinearAnchors) {
        const uint32_t actual = reinterpret_cast<const uint32_t *>(bytes + anchor.y * RowBytes)[anchor.x];
        if (actual != anchor.expected) {
            ++anchorErrors;
            emit(@{@"event": @"anchor_mismatch", @"x": @(anchor.x), @"y": @(anchor.y),
                   @"expected": [NSString stringWithFormat:@"0x%08x", anchor.expected],
                   @"actual": [NSString stringWithFormat:@"0x%08x", actual]});
        }
    }
    free(bytes);
    emit(@{@"event": @"linear_pixel_calibration", @"clear_pixels_checked": @(Width*Height-SW*SH),
           @"linear_anchors_checked": @(sizeof(LinearAnchors)/sizeof(LinearAnchors[0])),
           @"clear_mismatches": @(clearErrors), @"linear_anchor_mismatches": @(anchorErrors),
           @"anchors_and_clear_correct": @(!(clearErrors+anchorErrors)),
           @"full_interpolation_image_checked": @NO, @"viewport_translation": @"not-requested"});
    return clearErrors || anchorErrors ? 1 : 0;
}

int main(int argc, const char **argv) {
    @autoreleasepool {
        if (argc != 2) { fprintf(stderr, "usage: %s /path/to/ui-texture.metallib\n", argv[0]); return 64; }
        return run([NSString stringWithUTF8String:argv[1]]);
    }
}
