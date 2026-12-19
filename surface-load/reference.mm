// SPDX-License-Identifier: MIT
// Apple Metal Simulator reference: same resource setup, two encoders, and pixel expectations.
#include "load-case.h"
#include <stdlib.h>

int main(int argc, char **argv) {
    @autoreleasepool {
        if (argc != 2) return 64;
        id<MTLDevice> device = MTLCreateSystemDefaultDevice();
        if (!device) return loadcase::fail(@"MTLCreateSystemDefaultDevice");
        NSError *error = nil;
        id<MTLLibrary> library = [device newLibraryWithURL:[NSURL fileURLWithPath:[NSString stringWithUTF8String:argv[1]]] error:&error];
        if (!library) return loadcase::fail(@"newLibraryWithURL", error);
        loadcase::Resources resources;
        if (loadcase::prepare(device, library, resources)) return 1;
        MTLTextureDescriptor *td = [MTLTextureDescriptor texture2DDescriptorWithPixelFormat:MTLPixelFormatBGRA8Unorm
            width:loadcase::Width height:loadcase::Height mipmapped:NO];
        td.storageMode = MTLStorageModeShared; td.usage = MTLTextureUsageRenderTarget;
        id<MTLTexture> target = [device newTextureWithDescriptor:td];
        if (!target) return loadcase::fail(@"target texture allocation");
        const size_t row = loadcase::Width * 4;
        uint8_t *pixels = static_cast<uint8_t *>(malloc(row * loadcase::Height));
        if (!pixels) return loadcase::fail(@"readback allocation");
        int result = 0;
        for (unsigned frame = 0; frame < 2 && !result; ++frame) {
            result = loadcase::complete(loadcase::encode(resources, target, frame), frame);
            if (!result) {
                [target getBytes:pixels bytesPerRow:row fromRegion:MTLRegionMake2D(0, 0, loadcase::Width, loadcase::Height) mipmapLevel:0];
                result = loadcase::check(pixels, row, frame);
            }
        }
        free(pixels);
        loadcase::emit(@{ @"event": @"exit", @"code": @(result), @"reference_backend": @"Apple Metal shared offscreen target" });
        return result;
    }
}
