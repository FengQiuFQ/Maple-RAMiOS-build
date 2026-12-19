// SPDX-License-Identifier: BSD-2-Clause-Patent
// The same translation unit runs with system Metal on iOS Simulator and NativeMetal on iOS.
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <IOSurface/IOSurfaceRef.h>
#include <TargetConditionals.h>
#include <math.h>
#include <stdint.h>
#include <stdio.h>
#include <stdlib.h>
#include <time.h>

static constexpr NSUInteger Width = 1290, Height = 2796, RowBytes = 5248, Allocation = 14680064;
static constexpr uint32_t BGRA = 0x42475241;
static constexpr uint32_t SourcePixels[] = {
    0x80400000, 0xc0006000, 0x40000030, 0x40201000, 0xa0401050, 0x80106040,
};

static uint64_t nowNS() { return clock_gettime_nsec_np(CLOCK_MONOTONIC); }

static void emit(NSDictionary *event) {
    NSData *data = [NSJSONSerialization dataWithJSONObject:event options:0 error:NULL];
    fwrite(data.bytes, 1, data.length, stdout);
    fputc('\n', stdout);
}

static int fail(NSString *stage, NSError *error = nil) {
    emit(@{@"event": @"failure", @"stage": stage,
           @"error": error.localizedDescription ?: (id)NSNull.null});
    return 1;
}

@interface PacingSlot : NSObject {
@public
    IOSurfaceRef surface;
    id<MTLTexture> target;
    MTLRenderPassDescriptor *pass;
    bool busy;
}
@end
@implementation PacingSlot
- (void)dealloc { if (surface) CFRelease(surface); }
@end

struct Sample {
    uint64_t waitBegin, encodeBegin, submitted, commitReturned, callback;
    NSUInteger slot, status, callbackOrder;
    NSInteger errorCode;
    bool hasError;
    double providerStart, providerEnd;
};

struct Run {
    NSCondition *condition = [NSCondition new];
    NSUInteger submitted = 0, pending = 0, peak = 0, callbacks = 0, failed = 0;
    NSError *firstError = nil;
};

static int compareDouble(const void *a, const void *b) {
    const double x = *static_cast<const double *>(a), y = *static_cast<const double *>(b);
    return (x > y) - (x < y);
}

static id distribution(double *values, NSUInteger count) {
    if (!count) return NSNull.null;
    qsort(values, count, sizeof(double), compareDouble);
    // Nearest-rank percentiles, no interpolation of observations.
    return @{@"samples": @(count), @"min": @(values[0]), @"max": @(values[count - 1]),
             @"p50": @(values[(count * 50 + 99) / 100 - 1]),
             @"p95": @(values[(count * 95 + 99) / 100 - 1]),
             @"p99": @(values[(count * 99 + 99) / 100 - 1])};
}

static int render(NSString *libraryPath, NSUInteger frameCount, NSUInteger depth) {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) return fail(@"MTLCreateSystemDefaultDevice");
    NSError *error = nil;
    id<MTLLibrary> library = [device newLibraryWithURL:[NSURL fileURLWithPath:libraryPath] error:&error];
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

    MTLTextureDescriptor *sd = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:3 height:2 mipmapped:NO];
    sd.storageMode = MTLStorageModeShared;
    sd.usage = MTLTextureUsageShaderRead;
    __attribute__((objc_precise_lifetime)) id<MTLTexture> source = [device newTextureWithDescriptor:sd];
    if (!source) return fail(@"source newTextureWithDescriptor");
    [source replaceRegion:MTLRegionMake2D(0, 0, 3, 2) mipmapLevel:0 withBytes:SourcePixels bytesPerRow:12];
    MTLSamplerDescriptor *samplerDescriptor = [MTLSamplerDescriptor new];
    samplerDescriptor.minFilter = samplerDescriptor.magFilter = MTLSamplerMinMagFilterNearest;
    samplerDescriptor.mipFilter = MTLSamplerMipFilterNotMipmapped;
    samplerDescriptor.sAddressMode = samplerDescriptor.tAddressMode = MTLSamplerAddressModeClampToEdge;
    samplerDescriptor.normalizedCoordinates = YES;
    samplerDescriptor.lodMinClamp = samplerDescriptor.lodMaxClamp = 0;
    samplerDescriptor.maxAnisotropy = 1;
    samplerDescriptor.compareFunction = MTLCompareFunctionNever;
    __attribute__((objc_precise_lifetime)) id<MTLSamplerState> sampler =
        [device newSamplerStateWithDescriptor:samplerDescriptor];
    if (!sampler) return fail(@"newSamplerStateWithDescriptor");

    // Each slot owns a distinct RT and surface for the entire run, including completion delivery.
    __attribute__((objc_precise_lifetime)) NSMutableArray<PacingSlot *> *slots =
        [NSMutableArray arrayWithCapacity:depth];
    MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
        width:Width height:Height mipmapped:NO];
    td.storageMode = MTLStorageModeShared;
    td.usage = MTLTextureUsageRenderTarget;
    NSDictionary *properties = @{
        (__bridge NSString *)kIOSurfaceWidth: @(Width), (__bridge NSString *)kIOSurfaceHeight: @(Height),
        (__bridge NSString *)kIOSurfaceBytesPerRow: @(RowBytes), (__bridge NSString *)kIOSurfaceBytesPerElement: @4,
        (__bridge NSString *)kIOSurfacePixelFormat: @(BGRA), (__bridge NSString *)kIOSurfaceAllocSize: @(Allocation)};
    for (NSUInteger i = 0; i < depth; ++i) {
        PacingSlot *slot = [PacingSlot new];
        slot->surface = IOSurfaceCreate((__bridge CFDictionaryRef)properties);
        if (!slot->surface) return fail(@"IOSurfaceCreate");
        if (IOSurfaceGetWidth(slot->surface) != Width || IOSurfaceGetHeight(slot->surface) != Height ||
            IOSurfaceGetBytesPerRow(slot->surface) != RowBytes || IOSurfaceGetAllocSize(slot->surface) != Allocation ||
            IOSurfaceGetPixelFormat(slot->surface) != BGRA || IOSurfaceGetPlaneCount(slot->surface) != 0)
            return fail(@"IOSurface layout");
        slot->target = [device newTextureWithDescriptor:td iosurface:slot->surface plane:0];
        if (!slot->target) return fail(@"newTextureWithDescriptor:iosurface:plane:");
        slot->pass = [MTLRenderPassDescriptor renderPassDescriptor];
        slot->pass.colorAttachments[0].texture = slot->target;
        slot->pass.colorAttachments[0].loadAction = MTLLoadActionClear;
        slot->pass.colorAttachments[0].storeAction = MTLStoreActionStore;
        slot->pass.colorAttachments[0].clearColor = MTLClearColorMake(24./255, 48./255, 72./255, 96./255);
        [slots addObject:slot];
        emit(@{@"event": @"slot", @"slot": @(i), @"surface_id": @(IOSurfaceGetID(slot->surface)),
               @"width": @(Width), @"height": @(Height), @"row_bytes": @(RowBytes), @"allocation_bytes": @(Allocation)});
    }
    __attribute__((objc_precise_lifetime)) id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!queue) return fail(@"newCommandQueue");
    Sample *samples = static_cast<Sample *>(calloc(frameCount, sizeof(Sample)));
    double *metrics = static_cast<double *>(calloc(frameCount * 7, sizeof(double)));
    if (!samples || !metrics) { free(samples); free(metrics); return fail(@"sample allocation"); }
    const double tickMS = 1e-6;
    const NSUInteger warmup = frameCount < 300 ? frameCount / 10 : 30;
    Run run;
    Run *const state = &run;
    emit(@{@"event": @"configuration", @"device": device.name, @"device_class": NSStringFromClass([device class]),
           @"frames_requested": @(frameCount), @"max_in_flight": @(depth), @"warmup_frames": @(warmup),
           @"workload": @"surface-texture: 1290x2796, 3x2 nearest, fractional source-over, Clear/Store",
           @"waitUntilCompleted_calls": @0, @"pixel_readbacks": @0, @"screen_present": @"not-requested",
           @"clock": @"clock_gettime_nsec_np(CLOCK_MONOTONIC)", @"percentiles": @"nearest-rank",
           @"provider_timestamp_fields": @"MTLCommandBuffer.GPUStartTime / GPUEndTime (raw)",
           @"gpu_timestamp_contract": TARGET_OS_SIMULATOR ? @"Apple system Metal simulator-host GPU" :
               @"NativeMetal provider values are host submission/retirement timestamps, not GPU execution"});
    fflush(stdout);
    const uint64_t start = nowNS();
    int result = 0;
    for (NSUInteger i = 0; i < frameCount; ++i) {
        @autoreleasepool {
            Sample *const sample = &samples[i];
            sample->waitBegin = nowNS();
            [run.condition lock];
            while (run.pending == depth && !run.failed) [run.condition wait];
            if (run.failed) { [run.condition unlock]; break; }
            NSUInteger index = 0;
            while (slots[index]->busy) ++index;
            PacingSlot *slot = slots[index];
            slot->busy = true;
            [run.condition unlock];
            sample->slot = index;
            sample->encodeBegin = nowNS();
            id<MTLCommandBuffer> command = [queue commandBuffer];
            id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:slot->pass];
            if (!command || !encoder) { result = fail(@"commandBuffer/renderCommandEncoder"); break; }
            [encoder setRenderPipelineState:pipeline];
            [encoder setViewport:MTLViewport{0, 0, double(Width), double(Height), 0, 1}];
            [encoder setScissorRect:MTLScissorRect{17, 23, Width - 34, Height - 46}];
            [encoder setFragmentTexture:source atIndex:0];
            [encoder setFragmentSamplerState:sampler atIndex:0];
            [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
            [encoder endEncoding];
            [command addCompletedHandler:^(id<MTLCommandBuffer> completed) {
                const uint64_t callback = nowNS();
                const MTLCommandBufferStatus status = completed.status;
                NSError *commandError = completed.error;
                const double providerStart = completed.GPUStartTime, providerEnd = completed.GPUEndTime;
                [state->condition lock];
                sample->callback = callback;
                sample->status = status;
                sample->hasError = commandError != nil;
                sample->errorCode = commandError.code;
                sample->providerStart = providerStart;
                sample->providerEnd = providerEnd;
                sample->callbackOrder = state->callbacks++;
                if (status != MTLCommandBufferStatusCompleted || commandError) {
                    ++state->failed;
                    if (!state->firstError) state->firstError = commandError;
                }
                // Only this real callback returns this specific RT to the free-slot set.
                slot->busy = false;
                --state->pending;
                [state->condition signal];
                [state->condition unlock];
            }];
            [run.condition lock];
            ++run.submitted;
            ++run.pending;
            if (run.pending > run.peak) run.peak = run.pending;
            [run.condition unlock];
            sample->submitted = nowNS();
            [command commit];
            sample->commitReturned = nowNS();
        }
    }
    // Drain once at shutdown; callbacks remain short and never wait or encode new GPU work.
    [run.condition lock];
    while (run.pending) [run.condition wait];
    [run.condition unlock];
    const uint64_t end = nowNS();
    double *latency = metrics, *callbacks = metrics + frameCount, *interval = metrics + 2 * frameCount;
    double *wait = metrics + 3 * frameCount, *encode = metrics + 4 * frameCount;
    double *commit = metrics + 5 * frameCount, *gpu = metrics + 6 * frameCount;
    NSUInteger measured = 0, gpuCount = 0;
    for (NSUInteger i = 0; i < run.submitted; ++i) {
        const Sample &s = samples[i];
        const bool ok = s.status == MTLCommandBufferStatusCompleted && !s.hasError;
        if (ok && i >= warmup) {
            latency[measured] = (s.callback - s.submitted) * tickMS;
            callbacks[measured] = (s.callback - start) * tickMS;
            wait[measured] = (s.encodeBegin - s.waitBegin) * tickMS;
            encode[measured] = (s.submitted - s.encodeBegin) * tickMS;
            commit[measured++] = (s.commitReturned - s.submitted) * tickMS;
            // NativeMetal currently synthesizes these fields on the host. Do not call them GPU time.
            if (TARGET_OS_SIMULATOR && isfinite(s.providerStart) && isfinite(s.providerEnd) &&
                s.providerStart > 0 && s.providerEnd > s.providerStart)
                gpu[gpuCount++] = (s.providerEnd - s.providerStart) * 1000;
        }
        emit(@{@"event": @"frame", @"frame": @(i), @"slot": @(s.slot), @"status": @(s.status),
               @"callback_order": @(s.callbackOrder), @"error_code": s.hasError ? @(s.errorCode) : (id)NSNull.null,
               @"submit_ms": @((s.submitted - start) * tickMS), @"callback_ms": @((s.callback - start) * tickMS),
               @"submit_to_callback_ms": @((s.callback - s.submitted) * tickMS),
               @"provider_start_s": isfinite(s.providerStart) ? @(s.providerStart) : (id)NSNull.null,
               @"provider_end_s": isfinite(s.providerEnd) ? @(s.providerEnd) : (id)NSNull.null});
    }
    // Completion callbacks may execute on different threads: sort observed times, not frame IDs.
    qsort(callbacks, measured, sizeof(double), compareDouble);
    for (NSUInteger i = 1; i < measured; ++i) interval[i - 1] = callbacks[i] - callbacks[i - 1];
    emit(@{@"event": @"summary", @"submitted": @(run.submitted), @"callbacks": @(run.callbacks),
           @"completed": @(run.callbacks - run.failed), @"failed": @(run.failed), @"pending": @(run.pending),
           @"max_observed_in_flight": @(run.peak), @"measured_frames": @(measured),
           @"elapsed_ms": @((end - start) * tickMS), @"submit_to_callback_ms": distribution(latency, measured),
           @"completion_interval_ms": distribution(interval, measured ? measured - 1 : 0),
           @"slot_wait_ms": distribution(wait, measured), @"encode_host_ms": distribution(encode, measured),
           @"commit_call_host_ms": distribution(commit, measured),
           @"gpu_execution_ms": distribution(gpu, gpuCount),
           @"pixel_correctness": @"not-read-back", @"panel_frame_rate": @"not-measured"});
    if (run.failed) result = fail(@"command completion", run.firstError);
    free(samples);
    free(metrics);
    return result || run.submitted != frameCount;
}

int main(int argc, const char *argv[]) {
    @autoreleasepool {
        char *end = nullptr;
        const NSUInteger frames = argc > 2 ? strtoul(argv[2], &end, 10) : 600;
        const bool framesValid = argc <= 2 || (argv[2][0] && end && !*end && argv[2][0] != '-');
        const NSUInteger depth = argc > 3 ? strtoul(argv[3], &end, 10) : 2;
        const bool depthValid = argc <= 3 || (argv[3][0] && end && !*end);
        if (argc < 2 || argc > 4 || !framesValid || !frames || !depthValid || (depth != 2 && depth != 3)) {
            fprintf(stderr, "usage: %s /path/to/ui-texture.metallib [frames=600] [in-flight=2|3]\n", argv[0]);
            return 64;
        }
        const int result = render([NSString stringWithUTF8String:argv[1]], frames, depth);
        emit(@{@"event": @"exit", @"code": @(result)});
        return result;
    }
}
