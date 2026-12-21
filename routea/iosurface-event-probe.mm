// SPDX-License-Identifier: BSD-2-Clause-Patent
// Explicitly invoked API check; no plugin loading, installation or display ownership.
#import <Foundation/Foundation.h>
#import <IOSurface/IOSurfaceRef.h>
#import <Metal/Metal.h>
#include <dispatch/dispatch.h>
#include <stdio.h>
#include <unistd.h>

static constexpr NSUInteger width = 1272, height = 2800;
static constexpr NSUInteger rowBytes = (width * 4 + 255) & ~NSUInteger(255);
static constexpr uint32_t blue = 0xff0000ff, red = 0xffff0000, green = 0xff00ff00;

static void fill(void *address, uint32_t pixel) {
    for (NSUInteger y = 0; y < height; ++y) {
        auto *row = reinterpret_cast<volatile uint32_t *>(
            static_cast<uint8_t *>(address) + y * rowBytes);
        for (NSUInteger x = 0; x < width; ++x) row[x] = pixel;
    }
}

static NSDictionary *compare(const void *address, uint32_t expected) {
    uint64_t mismatches = 0;
    uint32_t first = 0;
    NSUInteger firstX = 0, firstY = 0;
    for (NSUInteger y = 0; y < height; ++y) {
        auto *row = reinterpret_cast<const volatile uint32_t *>(
            static_cast<const uint8_t *>(address) + y * rowBytes);
        for (NSUInteger x = 0; x < width; ++x) {
            const uint32_t actual = row[x];
            if (actual == expected) continue;
            if (!mismatches) { first = actual; firstX = x; firstY = y; }
            ++mismatches;
        }
    }
    return @{ @"expected": @(expected), @"mismatches": @(mismatches),
        @"first_actual": @(first), @"first_x": @(firstX), @"first_y": @(firstY) };
}

static int run(NSMutableDictionary *receipt) {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) { receipt[@"failed_stage"] = @"normal_metal_enumeration"; return 1; }
    receipt[@"device_name"] = device.name;
    receipt[@"registry_id"] = @(device.registryID);
    receipt[@"device_class"] = NSStringFromClass([(id)device class]);
    NSDictionary *properties = @{
        (__bridge NSString *)kIOSurfaceWidth: @(width),
        (__bridge NSString *)kIOSurfaceHeight: @(height),
        (__bridge NSString *)kIOSurfaceBytesPerElement: @4,
        (__bridge NSString *)kIOSurfaceBytesPerRow: @(rowBytes),
        (__bridge NSString *)kIOSurfaceAllocSize: @(rowBytes * height),
        (__bridge NSString *)kIOSurfacePixelFormat: @(uint32_t('BGRA')),
    };
    IOSurfaceRef surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
    if (!surface) { receipt[@"failed_stage"] = @"iosurface_create"; return 1; }
    receipt[@"surface_id"] = @(IOSurfaceGetID(surface));
    receipt[@"allocation_bytes"] = @(IOSurfaceGetAllocSize(surface));
    void *pixels = IOSurfaceGetBaseAddress(surface);
    if (!pixels) {
        receipt[@"failed_stage"] = @"iosurface_cpu_mapping";
        CFRelease(surface);
        return 1;
    }
    // Seed the original CPU alias so a missed GPU-to-CPU acquire is observable.
    fill(pixels, blue);
    MTLTextureDescriptor *descriptor = [MTLTextureDescriptor
        texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:width height:height mipmapped:NO];
    descriptor.storageMode = MTLStorageModeShared;
    descriptor.usage = MTLTextureUsageRenderTarget | MTLTextureUsageShaderRead;
    id<MTLTexture> texture = [device newTextureWithDescriptor:descriptor iosurface:surface plane:0];
    id<MTLBuffer> readback = [device newBufferWithLength:rowBytes * height
        options:MTLResourceStorageModeShared];
    id<MTLSharedEvent> rendered = [device newSharedEvent];
    id<MTLSharedEvent> release = [device newSharedEvent];
    id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!texture || !readback || !rendered || !release || !queue) {
        receipt[@"failed_stage"] = @"metal_resource_creation";
        receipt[@"texture_created"] = @(texture != nil);
        receipt[@"readback_created"] = @(readback != nil);
        receipt[@"events_created"] = @(rendered != nil && release != nil);
        CFRelease(surface);
        return 1;
    }
    fill(readback.contents, blue);
    id<MTLCommandBuffer> command = [queue commandBuffer];
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = texture;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(1, 0, 0, 1);
    id<MTLRenderCommandEncoder> render = [command renderCommandEncoderWithDescriptor:pass];
    [render endEncoding];
    [command encodeSignalEvent:rendered value:1];
    [command encodeWaitForEvent:release value:1];
    id<MTLBlitCommandEncoder> blit = [command blitCommandEncoder];
    [blit copyFromTexture:texture sourceSlice:0 sourceLevel:0 sourceOrigin:MTLOriginMake(0, 0, 0)
        sourceSize:MTLSizeMake(width, height, 1) toBuffer:readback destinationOffset:0
        destinationBytesPerRow:rowBytes destinationBytesPerImage:rowBytes * height];
    [blit endEncoding];
    [command encodeSignalEvent:rendered value:2];
    [command encodeWaitForEvent:release value:2];
    dispatch_semaphore_t completed = dispatch_semaphore_create(0);
    [command addCompletedHandler:^(id<MTLCommandBuffer>) { dispatch_semaphore_signal(completed); }];
    [command commit];
    // This first read precedes whole-command-buffer retirement and uses the original alias.
    const BOOL firstReached = [rendered waitUntilSignaledValue:1 timeoutMS:10000];
    receipt[@"gpu_signal_reached"] = @(firstReached);
    receipt[@"status_at_first_signal"] = @(command.status);
    const BOOL endedBeforeRelease = command.status >= MTLCommandBufferStatusCompleted;
    BOOL firstOK = NO, secondOK = NO;
    if (firstReached) {
        NSDictionary *result = compare(pixels, red);
        receipt[@"gpu_to_cpu"] = result;
        firstOK = [result[@"mismatches"] unsignedLongLongValue] == 0;
        // A host release must flush these writes before the following GPU blit reads them.
        fill(pixels, green);
    }
    release.signaledValue = 1;
    const BOOL secondReached = [rendered waitUntilSignaledValue:2 timeoutMS:10000];
    receipt[@"copy_signal_reached"] = @(secondReached);
    receipt[@"status_at_second_signal"] = @(command.status);
    if (secondReached) {
        NSDictionary *result = compare(readback.contents, green);
        receipt[@"cpu_to_gpu_to_cpu"] = result;
        secondOK = [result[@"mismatches"] unsignedLongLongValue] == 0;
        // Neither allocation is accessed by the GPU after this signal. A later
        // command retirement must not invalidate the same dirty generation again.
        fill(pixels, blue);
        fill(readback.contents, blue);
    }
    // Release the queue even after a failed comparison; this does not change its verdict.
    release.signaledValue = 2;
    const long timedOut = dispatch_semaphore_wait(completed,
        dispatch_time(DISPATCH_TIME_NOW, 10LL * NSEC_PER_SEC));
    receipt[@"completion_callback_reached"] = @(timedOut == 0);
    receipt[@"final_status"] = @(command.status);
    if (command.error) receipt[@"command_error"] = command.error.description;
    BOOL finalOwnershipOK = NO;
    if (secondReached && !timedOut) {
        NSDictionary *surfaceResult = compare(pixels, blue);
        NSDictionary *bufferResult = compare(readback.contents, blue);
        receipt[@"cpu_writes_survive_completion"] = @{
            @"surface": surfaceResult, @"buffer": bufferResult };
        finalOwnershipOK = [surfaceResult[@"mismatches"] unsignedLongLongValue] == 0 &&
            [bufferResult[@"mismatches"] unsignedLongLongValue] == 0;
    }
    const BOOL passed = firstReached && secondReached && !endedBeforeRelease && firstOK && secondOK && !timedOut &&
        finalOwnershipOK && command.status == MTLCommandBufferStatusCompleted;
    receipt[@"passed"] = @(passed);
    CFRelease(surface);
    return passed ? 0 : 1;
}

int main(void) {
    @autoreleasepool {
        NSMutableDictionary *receipt = [@{ @"format": @"Ace6IOSurfaceSharedEventProbe/v1",
            @"pid": @(getpid()), @"width": @(width), @"height": @(height),
            @"bytes_per_row": @(rowBytes), @"passed": @NO } mutableCopy];
        const int result = run(receipt);
        NSData *json = [NSJSONSerialization dataWithJSONObject:receipt
            options:NSJSONWritingPrettyPrinted | NSJSONWritingSortedKeys error:nil];
        fwrite(json.bytes, 1, json.length, stdout);
        fputc('\n', stdout);
        return result;
    }
}
