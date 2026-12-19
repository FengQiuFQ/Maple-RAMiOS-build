// SPDX-License-Identifier: MIT
#import <Foundation/Foundation.h>
#import <Metal/Metal.h>
#import <TargetConditionals.h>
#include <mach/mach_time.h>
#include <algorithm>
#include <cmath>
#include <cstdio>
#include <vector>

#ifndef PROBE_REVISION
#define PROBE_REVISION "unversioned"
#endif

static constexpr NSUInteger Width = 640, Height = 360;
static constexpr unsigned Warmup = 16, Frames = 120, InFlight = 3;
static mach_timebase_info_data_t timebase;
static NSMutableArray<NSDictionary *> *events;

struct Sample {
    uint64_t begin = 0, commit = 0, completion = 0;
};

static double ms(uint64_t ticks) {
    return double(ticks) * timebase.numer / timebase.denom / 1e6;
}

static int failure(NSString *stage, NSString *message, NSError *error = nil,
                   int code = 1) {
    NSMutableDictionary *event = [@{@"event": @"error", @"stage": stage,
                                    @"message": message} mutableCopy];
    if (error) {
        event[@"domain"] = error.domain;
        event[@"code"] = @(error.code);
        event[@"description"] = error.localizedDescription;
        event[@"details"] = error.userInfo.description;
    }
    [events addObject:event];
    return code;
}

static NSDictionary *statistics(std::vector<double> values) {
    if (values.empty()) return @{@"samples": @0};
    std::sort(values.begin(), values.end());
    double sum = 0;
    for (double value : values) sum += value;
    auto percentile = [&](double q) { return values[size_t(std::ceil(q * values.size())) - 1]; };
    return @{@"samples": @(values.size()), @"min_ms": @(values.front()),
             @"mean_ms": @(sum / values.size()), @"p50_ms": @(percentile(.50)),
             @"p95_ms": @(percentile(.95)), @"p99_ms": @(percentile(.99)),
             @"max_ms": @(values.back())};
}

static bool encode(id<MTLCommandBuffer> command, id<MTLRenderPipelineState> pipeline,
                   id<MTLTexture> target, id<MTLBuffer> positions, unsigned frame) {
    MTLRenderPassDescriptor *pass = [MTLRenderPassDescriptor renderPassDescriptor];
    pass.colorAttachments[0].texture = target;
    pass.colorAttachments[0].loadAction = MTLLoadActionClear;
    pass.colorAttachments[0].storeAction = MTLStoreActionStore;
    pass.colorAttachments[0].clearColor = MTLClearColorMake(1, 0, 1, 1);
    id<MTLRenderCommandEncoder> encoder = [command renderCommandEncoderWithDescriptor:pass];
    if (!encoder) return false;
    [encoder setRenderPipelineState:pipeline];
    [encoder setViewport:MTLViewport{0, 0, double(Width), double(Height), 0, 1}];
    [encoder setVertexBuffer:positions offset:0 atIndex:0];
    [encoder setFragmentBytes:&frame length:sizeof(frame) atIndex:0];
    [encoder drawPrimitives:MTLPrimitiveTypeTriangle vertexStart:0 vertexCount:3];
    [encoder endEncoding];
    return true;
}

static int readback(id<MTLDevice> device, id<MTLCommandQueue> queue,
                    id<MTLTexture> target, unsigned frame, NSString *phase) {
    const NSUInteger row = (Width * 4 + 255) & ~NSUInteger(255);
    id<MTLBuffer> pixels = [device newBufferWithLength:row * Height
                                           options:MTLResourceStorageModeShared];
    if (!pixels || !pixels.contents) return failure(@"readback_buffer", @"newBufferWithLength returned nil");
    id<MTLCommandBuffer> command = [queue commandBuffer];
    id<MTLBlitCommandEncoder> blit = [command blitCommandEncoder];
    if (!blit) return failure(@"readback_encoder", @"blitCommandEncoder returned nil");
    [blit copyFromTexture:target sourceSlice:0 sourceLevel:0
             sourceOrigin:MTLOriginMake(0, 0, 0) sourceSize:MTLSizeMake(Width, Height, 1)
                 toBuffer:pixels destinationOffset:0 destinationBytesPerRow:row
 destinationBytesPerImage:row * Height];
    [blit endEncoding];
    __block bool completed = false;
    [command addCompletedHandler:^(id<MTLCommandBuffer>) { completed = true; }];
    [command commit];
    [command waitUntilCompleted];
    if (!completed || command.status != MTLCommandBufferStatusCompleted)
        return failure(@"readback_completion", @"Blit did not complete successfully", command.error);
    const auto *bytes = static_cast<const unsigned char *>(pixels.contents);
    NSUInteger mismatches = 0, firstX = 0, firstY = 0;
    unsigned firstExpected = 0, firstActual = 0;
    for (NSUInteger y = 0; y < Height; ++y) {
        for (NSUInteger x = 0; x < Width; ++x) {
            const unsigned value = ((x >> 4) ^ ((y >> 4) << 1) ^ frame) & 7;
            for (unsigned channel = 0; channel < 4; ++channel) {
                const unsigned expected = channel == 3 ? 255 : ((value >> channel) & 1) * 255;
                const unsigned actual = bytes[y * row + x * 4 + channel];
                if (actual != expected) {
                    if (!mismatches) { firstX = x; firstY = y; firstExpected = expected; firstActual = actual; }
                    ++mismatches;
                }
            }
        }
    }
    NSMutableDictionary *event = [@{@"event": @"pixel_readback", @"phase": phase,
        @"frame_token": @(frame), @"pixels_checked": @(Width * Height),
        @"channel_mismatches": @(mismatches), @"correct": @(!mismatches),
        @"command_buffer_status": @(command.status), @"completion_handler_called": @(completed),
        @"included_in_timing_samples": @NO} mutableCopy];
    if (mismatches) {
        event[@"first_mismatch"] = @{@"x": @(firstX), @"y": @(firstY),
            @"expected_channel_value": @(firstExpected), @"actual_channel_value": @(firstActual)};
    }
    [events addObject:event];
    return mismatches ? failure(@"pixel_validation", @"Actual GPU readback differs from shader pattern") : 0;
}

static int sampleFrames(id<MTLCommandQueue> queue, id<MTLRenderPipelineState> pipeline,
                        id<MTLTexture> target, id<MTLBuffer> positions,
                        unsigned count, unsigned firstToken, NSString *phase) {
    std::vector<Sample> samples(count);
    NSMutableArray<id<MTLCommandBuffer>> *commands = [NSMutableArray arrayWithCapacity:count];
    dispatch_semaphore_t slots = dispatch_semaphore_create(InFlight);
    dispatch_group_t pending = dispatch_group_create();
    int status = 0;
    for (unsigned index = 0; index < count; ++index) {
        dispatch_semaphore_wait(slots, DISPATCH_TIME_FOREVER);
        Sample *sample = &samples[index];
        sample->begin = mach_absolute_time();
        id<MTLCommandBuffer> command = [queue commandBuffer];
        if (!command || !encode(command, pipeline, target, positions, firstToken + index)) {
            status = failure(@"render_encoder", @"Command buffer or render encoder creation failed");
            break;
        }
        command.label = [NSString stringWithFormat:@"%@-%u", phase, index];
        [commands addObject:command];
        dispatch_group_enter(pending);
        [command addCompletedHandler:^(id<MTLCommandBuffer>) {
            sample->completion = mach_absolute_time();
            dispatch_semaphore_signal(slots);
            dispatch_group_leave(pending);
        }];
        sample->commit = mach_absolute_time();
        [command commit];
    }
    dispatch_group_wait(pending, DISPATCH_TIME_FOREVER);
    std::vector<double> encodeTimes, hostTimes, gpuTimes, callbackIntervals, gpuIntervals;
    for (NSUInteger index = 0; index < commands.count; ++index) {
        id<MTLCommandBuffer> command = commands[index];
        const Sample &sample = samples[index];
        const bool gpuTimestamp = command.GPUStartTime > 0 && command.GPUEndTime > command.GPUStartTime;
        NSMutableDictionary *event = [@{@"event": @"frame", @"phase": phase,
            @"index": @(index), @"frame_token": @(firstToken + index),
            @"cpu_encode_ms": @(ms(sample.commit - sample.begin)),
            @"commit_to_completion_ms": @(ms(sample.completion - sample.commit)),
            @"gpu_ms": gpuTimestamp ? @((command.GPUEndTime - command.GPUStartTime) * 1000) : (id)[NSNull null],
            @"gpu_timestamps_available": @(gpuTimestamp),
            @"completion_handler_called": @(sample.completion != 0),
            @"command_buffer_status": @(command.status)} mutableCopy];
        if (index) {
            const double interval = (double(sample.completion) - double(samples[index - 1].completion)) *
                                    timebase.numer / timebase.denom / 1e6;
            event[@"host_callback_interval_ms"] = @(interval);
            callbackIntervals.push_back(interval);
            id<MTLCommandBuffer> previous = commands[index - 1];
            if (gpuTimestamp && previous.GPUEndTime > 0) {
                const double gpuInterval = (command.GPUEndTime - previous.GPUEndTime) * 1000;
                event[@"gpu_completion_interval_ms"] = @(gpuInterval);
                gpuIntervals.push_back(gpuInterval);
            }
        }
        if (command.status != MTLCommandBufferStatusCompleted || !sample.completion) {
            status = failure(@"render_completion", command.label, command.error);
            event[@"error"] = command.error.description ?: @"completion handler absent";
        }
        [events addObject:event];
        encodeTimes.push_back(ms(sample.commit - sample.begin));
        hostTimes.push_back(ms(sample.completion - sample.commit));
        if (gpuTimestamp) gpuTimes.push_back((command.GPUEndTime - command.GPUStartTime) * 1000);
    }
    if (!status) {
        [events addObject:@{@"event": @"timing_summary", @"phase": phase,
            @"frames": @(count), @"in_flight_limit": @(InFlight),
            @"readback_commands_in_samples": @0,
            @"cpu_encode": statistics(encodeTimes), @"commit_to_completion": statistics(hostTimes),
            @"gpu": statistics(gpuTimes), @"host_callback_interval": statistics(callbackIntervals),
            @"gpu_completion_interval": statistics(gpuIntervals),
            @"offscreen_submit_to_last_completion_ms": @(ms(samples.back().completion - samples.front().commit))}];
    }
    return status;
}

static int run(NSString *libraryPath) {
    id<MTLDevice> device = MTLCreateSystemDefaultDevice();
    if (!device) return failure(@"device", @"MTLCreateSystemDefaultDevice returned nil", nil, 2);
    [events addObject:@{@"event": @"device", @"name": device.name}];
    NSError *error = nil;
    id<MTLLibrary> library = [device newLibraryWithURL:[NSURL fileURLWithPath:libraryPath] error:&error];
    if (!library) return failure(@"library", @"Loading probe.metallib failed", error);
    MTLRenderPipelineDescriptor *descriptor = [MTLRenderPipelineDescriptor new];
    descriptor.vertexFunction = [library newFunctionWithName:@"probe_vertex"];
    descriptor.fragmentFunction = [library newFunctionWithName:@"probe_fragment"];
    descriptor.colorAttachments[0].pixelFormat = MTLPixelFormatRGBA8Unorm;
    id<MTLRenderPipelineState> pipeline = [device newRenderPipelineStateWithDescriptor:descriptor error:&error];
    if (!pipeline) return failure(@"render_pipeline", @"Creating render pipeline failed", error);
    MTLTextureDescriptor *texture = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatRGBA8Unorm
                                                                                  width:Width height:Height mipmapped:NO];
    texture.storageMode = MTLStorageModePrivate;
    texture.usage = MTLTextureUsageRenderTarget;
    id<MTLTexture> target = [device newTextureWithDescriptor:texture];
    const float vertices[3][2] = {{-1, -1}, {3, -1}, {-1, 3}};
    id<MTLBuffer> positions = [device newBufferWithBytes:vertices length:sizeof(vertices)
                                              options:MTLResourceStorageModeShared];
    id<MTLCommandQueue> queue = [device newCommandQueue];
    if (!target || !positions || !queue) return failure(@"resources", @"Creating target, vertex buffer or queue failed");
    id<MTLCommandBuffer> initial = [queue commandBuffer];
    if (!initial || !encode(initial, pipeline, target, positions, 7))
        return failure(@"initial_render", @"Creating initial render failed");
    [initial commit];
    [initial waitUntilCompleted];
    if (initial.status != MTLCommandBufferStatusCompleted)
        return failure(@"initial_render", @"Initial render did not complete", initial.error);
    int status = readback(device, queue, target, 7, @"before_timing");
    if (status) return status;
    status = sampleFrames(queue, pipeline, target, positions, Warmup, 1, @"warmup");
    if (status) return status;
    status = sampleFrames(queue, pipeline, target, positions, Frames, Warmup + 1, @"measured");
    if (status) return status;
    return readback(device, queue, target, Warmup + Frames, @"after_timing");
}

int main(int argc, char **argv) {
    @autoreleasepool {
        mach_timebase_info(&timebase);
        events = [NSMutableArray array];
#if TARGET_OS_SIMULATOR
        NSString *runtime = @"ios-simulator";
#elif TARGET_OS_OSX
        NSString *runtime = @"macos";
#else
        NSString *runtime = @"ios-device";
#endif
        [events addObject:@{@"event": @"session", @"version": @1,
            @"source_revision": @PROBE_REVISION, @"runtime": runtime,
            @"os": NSProcessInfo.processInfo.operatingSystemVersionString,
            @"width": @(Width), @"height": @(Height), @"format": @"RGBA8Unorm",
            @"warmup_frames": @(Warmup), @"measured_frames": @(Frames),
            @"presentation": @"offscreen", @"screen_fps_measured": @NO,
            @"logging": @"buffered_until_sampling_ends",
            @"gpu_timing_source": @"MTLCommandBuffer.GPUStartTime/GPUEndTime",
            @"host_timing_source": @"mach_absolute_time in completion handler"}];
        int status = argc == 2 ? run([NSString stringWithUTF8String:argv[1]]) :
            failure(@"arguments", @"Usage: metal-probe /absolute/path/probe.metallib");
        [events addObject:@{@"event": @"result", @"passed": @(status == 0), @"exit_code": @(status)}];
        for (NSDictionary *event in events) {
            NSData *json = [NSJSONSerialization dataWithJSONObject:event options:NSJSONWritingSortedKeys error:nil];
            std::fwrite(json.bytes, 1, json.length, stdout);
            std::fputc('\n', stdout);
        }
        return status;
    }
}
